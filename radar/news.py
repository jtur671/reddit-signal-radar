"""Per-ticker news catalyst — the 'why is there chatter' source.

ApeWisdom gives mention counts but no post text, and Reddit's own JSON 403s cloud/CI IPs,
so the summary had nothing real to explain a spike. We pull recent headlines from Google
News' free, no-auth, cloud-friendly RSS search (the same RSS approach the Trump monitor
uses) and let DeepSeek turn them into the one-line reason a ticker is trending.

Pure parsing here; the network fetch never raises and returns [] on any failure.
"""
from __future__ import annotations

import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

from radar.degrade import warn

GNEWS = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
FINNHUB = ("https://finnhub.io/api/v1/company-news?symbol={sym}"
           "&from={start}&to={end}&token={key}")


def build_query(ticker: str, name: str = "") -> str:
    """A focused Google News query for a ticker, disambiguated by company name when we have
    one (so 'ICE'/'MASS'-style words pull the company, not the dictionary word)."""
    parts = [f'"{ticker}"']
    if name and name.lower() not in ticker.lower():
        parts.append(f'"{name}"')
    return urllib.parse.quote("(" + " OR ".join(parts) + ") stock", safe="")


def parse_news(xml_text: str, now: datetime | None = None,
               max_items: int = 6, max_age_days: int = 10) -> list[str]:
    """Extract recent headline titles from a Google News RSS document. Drops items older than
    max_age_days (a stale earnings headline shouldn't 'explain' a meme spike). Never raises."""
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return []
    now = now or datetime.now(timezone.utc)
    out: list[str] = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        pub = item.findtext("pubDate") or ""
        if max_age_days and pub:
            try:
                age = (now - parsedate_to_datetime(pub)).days
                if age > max_age_days:
                    continue
            except Exception:
                pass                                    # unparseable date -> keep, don't guess
        source = (item.findtext("source") or "").strip()
        if source and not title.endswith(source):
            title = f"{title} — {source}"
        out.append(title)
        if len(out) >= max_items:
            break
    return out


def _google_headlines(ticker: str, name: str = "", ua: str = "reddit-signal-radar/0.1",
                      retries: int = 2, sleep_s: float = 1.0, *, crypto=False) -> list[str]:
    """Recent news headlines for a ticker via Google News RSS. Never raises; [] on failure."""
    if crypto and not name:
        return []
    query = (urllib.parse.quote(f'"{name}" cryptocurrency', safe="") if crypto
             else build_query(ticker, name))
    url = GNEWS.format(q=query)
    last = ""
    for attempt in range(retries):
        try:
            r = requests.get(url, headers={"User-Agent": ua}, timeout=15)
            if r.status_code == 200:
                rows = parse_news(r.text)
                if crypto:
                    # For generic names such as Safe Haven, require the ticker too.
                    token = ticker.removesuffix(".X")
                    rows = [title for title in rows if name.casefold() in title.casefold()
                            and (name.casefold() != "safe haven" or
                                 re.search(rf"\b{re.escape(token)}\b", title, re.I))]
                return rows
            last = f"HTTP {r.status_code}"
            if r.status_code in (429, 500, 502, 503):
                time.sleep(sleep_s * (2 ** attempt)); continue
            break
        except requests.RequestException as e:
            last = repr(e)
            time.sleep(sleep_s * (2 ** attempt))
    warn(f"news {ticker}", last)      # no headlines -> no catalyst summary for this ticker
    return []


def parse_finnhub(raw, max_items: int = 6) -> list[str]:
    """Finnhub company-news list -> recent headline titles. Pure, never raises."""
    out: list[str] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("headline") or "").strip()
        if title:
            source = str(item.get("source") or "").strip()
            out.append(f"{title} — {source}" if source else title)
        if len(out) >= max_items:
            break
    return out


def finnhub_headlines(ticker: str, key: str, ua: str = "reddit-signal-radar/0.1",
                      days: int = 5, max_items: int = 6) -> list[str]:
    """Company headlines from Finnhub (60 calls/min free tier — one call per board
    ticker per day is far inside it). Never raises; [] on any failure."""
    end = datetime.now(timezone.utc).date()
    url = FINNHUB.format(sym=ticker, start=(end - timedelta(days=days)).isoformat(),
                         end=end.isoformat(), key=key)
    try:
        r = requests.get(url, headers={"User-Agent": ua}, timeout=15)
        if r.status_code == 200:
            return parse_finnhub(r.json(), max_items=max_items)
        warn(f"finnhub news {ticker}", f"HTTP {r.status_code}")
    except requests.RequestException as e:
        warn(f"finnhub news {ticker}", type(e).__name__)  # exception URLs can contain the API key
    return []


def headlines(ticker: str, name: str = "", ua: str = "reddit-signal-radar/0.1",
              retries: int = 2, sleep_s: float = 1.0, *, crypto=False) -> list[str]:
    """Recent headlines: Finnhub when a key is configured (richer, per-symbol),
    Google News RSS otherwise or as fallback. Same signature as before."""
    key = os.environ.get("FINNHUB_API_KEY", "").strip()
    if crypto:
        return _google_headlines(ticker, name, ua, retries, sleep_s, crypto=True)
    if key:
        got = finnhub_headlines(ticker, key, ua)
        if got:
            return got
    return _google_headlines(ticker, name, ua, retries, sleep_s)
