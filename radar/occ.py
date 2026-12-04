"""Latest OCC daily options volume and open interest when Cboe denies chain access."""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime

import requests

BASE = "https://marketdata.theocc.com"


class DailyOptions:
    def __init__(self, run_day: str, timeout: float):
        self.run_day = date.fromisoformat(run_day)
        self.report_date = self.run_day
        self.timeout = timeout

    def _report(self, path, params):
        response = requests.get(f"{BASE}/{path}", params=params, timeout=self.timeout,
                                headers={"User-Agent": "reddit-signal-radar/1.0 (https://github.com/jtur671/reddit-signal-radar)"})
        response.raise_for_status()
        return response.text.strip()

    def _volume(self, ticker):
        params = dict(format="csv", volumeQueryType="O", symbolType="U", symbol=ticker,
                      reportType="D", reportDate=self.report_date.strftime("%Y%m%d"))
        body = self._report("volume-query", params)
        latest = re.fullmatch(r"Report date cannot be greater than (\d{2}/\d{2}/\d{4})", body)
        if latest:
            last_date = datetime.strptime(latest[1], "%m/%d/%Y").date()
            if not 0 < (self.run_day - last_date).days <= 4:
                raise ValueError("OCC report outside the latest trading window")
            self.report_date = last_date
            params["reportDate"] = last_date.strftime("%Y%m%d")
            body = self._report("volume-query", params)
        if body == "No record(s) found":
            return None
        rows = csv.DictReader(io.StringIO(body))
        sides = {"C": 0, "P": 0}
        expected_date = self.report_date.strftime("%m/%d/%Y")
        for row in rows:
            if row["underlying"] != ticker or row["actdate"] != expected_date:
                raise ValueError("unexpected OCC volume record")
            quantity = int(row["quantity"])
            if quantity < 0:
                raise ValueError("negative OCC volume")
            sides[row["porc"]] += quantity
        # OCC breaks out all clearing-account sides. Each matched contract has two.
        if not any(sides.values()) or any(n % 2 for n in sides.values()):
            raise ValueError("incomplete OCC volume")
        return sides["C"] // 2, sides["P"] // 2

    def stats(self, ticker):
        if not re.fullmatch(r"[A-Z0-9.\-]{1,6}", ticker):
            return "missing"
        try:
            volume = self._volume(ticker)
            if volume is None:
                return "missing"
            body = self._report("series-search", {"symbolType": "U", "symbol": ticker})
            lines = body.splitlines()
            if not lines or lines[0] != f"Series Search Results for {ticker}":
                return None
            header = next(i for i, line in enumerate(lines) if line.startswith("ProductSymbol\t"))
            rows = lines[header + 1:]
            if not rows:
                return None
            total_oi = 0
            for line in rows:
                # Product, expiry, strike and contract sides precede call/put OI and the
                # position limit. The report pads some columns with additional tabs.
                cols = [part.strip() for part in line.split("\t") if part.strip()]
                if len(cols) != 10 or not all(x.isdigit() for x in cols[-3:-1]):
                    return None
                total_oi += int(cols[-3]) + int(cols[-2])
            calls, puts = volume
            return dict(pc_ratio=puts / calls if calls else None, call_vol=calls, put_vol=puts,
                        total_vol=calls + puts, total_oi=total_oi, source="occ",
                        volume_date=self.report_date.isoformat())
        except (requests.RequestException, ValueError, TypeError, KeyError, StopIteration, csv.Error):
            return None
