"""Shared fakes for the live sidecar tests (no network)."""

import json
import urllib.error
import urllib.request
from datetime import datetime

import pandas as pd


class FakeTicker:
    calls: list[str] = []
    fail = False

    def __init__(self, sym):
        self.sym = sym
        FakeTicker.calls.append(sym)
        if sym == "ZZZZ":
            self.fast_info = {"lastPrice": None, "previousClose": None}
            self.info = {}
            return
        self.fast_info = {
            "lastPrice": 110.0, "previousClose": 100.0, "dayLow": 99.0, "dayHigh": 111.0,
            "yearLow": 80.0, "yearHigh": 120.0, "lastVolume": 1000, "marketCap": 5e9,
            "threeMonthAverageVolume": 900, "currency": "USD",
        }
        self.info = {
            "marketCap": 5e9, "trailingPE": 20.0, "forwardPE": float("nan"), "pegRatio": 1.5,
            "dividendYield": 0.31, "beta": 1.1, "shortPercentOfFloat": 0.0103,
            "exDividendDate": 1794441600, "longName": "Fake Inc", "city": "Palo Alto",
            "state": "CA", "country": "US", "fullTimeEmployees": 100, "website": "https://x",
            "longBusinessSummary": "Makes things.", "sector": "Tech", "industry": "Things",
            "companyOfficers": [{"name": "A B", "title": "CEO", "age": 50, "totalPay": 1}],
        }
        self.calendar = {"Earnings Date": [datetime(2027, 1, 28).date()]}
        self.earnings_estimate = pd.DataFrame(
            {"avg": [1.0, 2.0], "low": [0.9, 1.8], "high": [1.1, 2.2]},
            index=pd.Index(["0q", "+1q"], name="period"),
        )
        self.revenue_estimate = self.earnings_estimate.copy()
        self.recommendations = pd.DataFrame(
            {"strongBuy": [5], "buy": [10], "hold": [3], "sell": [1], "strongSell": [0]},
            index=pd.Index(["0m"], name="x"),
        )
        self.analyst_price_targets = {"current": 110.0, "mean": 130.0, "high": 150.0, "low": 90.0}

    def get_earnings_dates(self, limit=12):
        idx = pd.DatetimeIndex(
            pd.date_range("2024-01-01", periods=12, freq="91D", tz="America/New_York")[::-1]
        )
        eps = [float("nan")] + [1.0 + i * 0.1 for i in range(11)]  # newest is upcoming
        return pd.DataFrame(
            {"EPS Estimate": [1.0] * 12, "Reported EPS": eps, "Surprise(%)": [5.0] * 12},
            index=idx,
        )

    def history(self, period, interval, timeout=None):
        if FakeTicker.fail:
            raise RuntimeError("boom")
        idx = pd.date_range("2026-12-01", periods=3, freq="D", tz="America/New_York")
        return pd.DataFrame(
            {"Open": [1, 2, 3.0], "High": [2, 3, 4.0], "Low": [0.5, 1, 2.0],
             "Close": [1.5, 2.5, float("nan")], "Volume": [10, 20, 30]},
            index=idx,
        )


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())
