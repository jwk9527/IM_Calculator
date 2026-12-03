"""Nasdaq official historical quotes (US listings). No API key required."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import requests

from get_portfolio.sources.base import HistoryError, HistoryResult, ensure_share_volume, lookback_start, normalize_ohlcv
from get_portfolio.tickers import ParsedTicker

NASDAQ_URL = "https://api.nasdaq.com/api/quote/{symbol}/historical"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://www.nasdaq.com/",
}


def _parse_money(value) -> float:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return float("nan")
    text = str(value).replace("$", "").replace(",", "").strip()
    if text in {"", "--", "N/A"}:
        return float("nan")
    return float(text)


class NasdaqHistoryAdapter:
    name = "nasdaq"

    def fetch(self, parsed: ParsedTicker, as_of: date, *, adjust: str) -> HistoryResult:
        if parsed.market != "US":
            raise HistoryError("nasdaq historical quotes are for US listings only.")
        symbol = parsed.yfinance_symbol  # BRK-B style
        start = lookback_start(as_of)
        end = max(as_of, date.today())
        params = {
            "assetclass": "stocks",
            "fromdate": start.isoformat(),
            "todate": end.isoformat(),
            "limit": "9999",
        }
        try:
            r = requests.get(
                NASDAQ_URL.format(symbol=symbol),
                params=params,
                headers=HEADERS,
                timeout=20,
            )
            r.raise_for_status()
            payload = r.json()
        except Exception as exc:  # noqa: BLE001
            raise HistoryError(f"nasdaq historical failed for {symbol}: {exc}") from exc

        data = (payload or {}).get("data") or {}
        rows = (data.get("tradesTable") or {}).get("rows") or []
        if not rows:
            raise HistoryError(
                f"nasdaq returned no historical rows for {symbol} "
                f"({start}..{end}); message={payload.get('status') or payload.get('message')}"
            )

        records = []
        for row in rows:
            records.append(
                {
                    "date": row.get("date"),
                    "open": _parse_money(row.get("open")),
                    "high": _parse_money(row.get("high")),
                    "low": _parse_money(row.get("low")),
                    "close": _parse_money(row.get("close")),
                    "volume": _parse_money(row.get("volume")),
                }
            )
        frame = pd.DataFrame(records)
        frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
        frame = normalize_ohlcv(frame)
        frame, vol_notes = ensure_share_volume(frame, market="US", source=f"nasdaq {symbol}")
        notes = list(vol_notes)
        notes.append(
            "nasdaq historical close is the official close/last; volume is in shares. "
            "This series is not split-adjusted beyond what Nasdaq publishes as official."
        )
        return HistoryResult(
            frame=frame.reset_index(drop=True),
            source=f"nasdaq historical {symbol} (official close, unadjusted as published)",
            adjust="unadjusted",
            notes=notes,
        )
