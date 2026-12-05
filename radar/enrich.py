from __future__ import annotations
from datetime import datetime, timezone
import math

import requests

from radar.degrade import warn

def _yf_quote(symbol: str):
    """(price, pct_change) from yfinance's fast_info, or None when Yahoo has no quote.

    fast_info's keys are camelCase (`lastPrice`, `previousClose`); the snake_case
    spellings are not aliases — FastInfo.get() just returns its default for them
    (measured on both 0.2.51 and 1.5.2), so there is no fallback worth keeping.
    A price of 0.0 is a real quote (halted/delisted names), not a miss.
    """
    try:
        import yfinance as yf
        fi = yf.Ticker(symbol).fast_info
        price = fi.get("lastPrice")
        prev = fi.get("previousClose")
        if price is None:
            return None
        chg = ((price - prev) / prev * 100) if prev else None
        return (round(float(price), 2), round(float(chg), 2) if chg is not None else None)
    except Exception as e:
        warn(f"price {symbol}", e)
        return None

def enrich_one(symbol: str):
    q = _yf_quote(symbol)
    return q if q else (None, None)

def _crypto_markets(symbols):
    response = requests.get("https://api.coingecko.com/api/v3/coins/markets",
                            params={"vs_currency": "usd", "symbols": ",".join(symbols),
                                    "include_tokens": "all", "per_page": 250}, timeout=12)
    response.raise_for_status()
    return response.json()


def _price_crypto(signals):
    if not signals:
        return
    symbols = sorted({s.ticker.removesuffix(".X").lower() for s in signals})
    try:
        rows = _crypto_markets(symbols)
    except (requests.RequestException, ValueError) as exc:
        warn("CoinGecko prices", exc)
        return
    if not isinstance(rows, list):
        return
    now = datetime.now(timezone.utc)
    for s in signals:
        symbol = s.ticker.removesuffix(".X").casefold()
        name = s.name.casefold().strip()
        if (symbol, name) == ("ftx", "fintrux network"):
            name = "fintrux"  # verified CoinGecko listing name for the ApeWisdom token
        matches = [r for r in rows if isinstance(r, dict) and
                   str(r.get("symbol")).casefold() == symbol and
                   str(r.get("name")).casefold() == name]
        if len(matches) != 1:
            continue
        row = matches[0]
        try:
            updated = datetime.fromisoformat(row["last_updated"].replace("Z", "+00:00"))
            age = (now - updated).total_seconds()
            price = float(row["current_price"])
            change = row.get("price_change_percentage_24h")
            asset_id = row["id"]
            if asset_id and -300 <= age <= 24 * 3600 and math.isfinite(price) and price > 0:
                s.price = price
                s.price_asset_id = asset_id
                s.price_as_of = row["last_updated"]
                s.pct_change = round(change, 2) if isinstance(change, (int, float)) and math.isfinite(change) else None
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            continue


def enrich(signals):
    """Attach price + pct_change to every signal. Reports the miss rate: a board that
    silently renders every price as an em dash is the failure this line exists to expose."""
    signals = list(signals)   # iterated twice (attach, then miss rate) and returned
    crypto = []
    for s in signals:
        if getattr(s, "is_crypto", False):
            s.price = s.pct_change = None
            crypto.append(s)
        else:
            s.price, s.pct_change = enrich_one(s.ticker)
    _price_crypto(crypto)
    missing = [s.ticker for s in signals if s.price is None]
    if missing:
        warn(f"prices {len(missing)}/{len(signals)} missing", ", ".join(missing))
    return signals
