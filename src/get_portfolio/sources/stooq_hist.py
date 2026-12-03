"""Stooq daily CSV adapter (second fallback for US / HK). No extra package required."""

from __future__ import annotations

from datetime import date
from io import StringIO

import pandas as pd

from get_portfolio.sources.base import HistoryError, HistoryResult, lookback_start, normalize_ohlcv
from get_portfolio.tickers import ParsedTicker

STOOQ_URL = "https://stooq.com/q/d/l/?s={symbol}&d1={d1}&d2={d2}&i=d"


class StooqHistoryAdapter:
    name = "stooq"

    def fetch(self, parsed: ParsedTicker, as_of: date, *, adjust: str) -> HistoryResult:
        import requests

        symbol = parsed.stooq_symbol
        start = lookback_start(as_of)
        end = max(as_of, date.today())
        paths = [
            STOOQ_URL.format(symbol=symbol, d1=start.strftime("%Y%m%d"), d2=end.strftime("%Y%m%d")),
        ]
        # HTTPS often fails with SSL EOF from some networks; HTTP is a documented Stooq fallback.
        paths.append(paths[0].replace("https://", "http://", 1))
        resp = None
        errors = []
        for url in paths:
            try:
                resp = requests.get(url, timeout=30, headers={"User-Agent": "Calc_IM_beta_v1/0.1"})
                if resp.status_code == 200 and resp.text.strip():
                    break
                errors.append(f"{url} -> HTTP {resp.status_code} empty={not resp.text.strip()}")
                resp = None
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{url} -> {exc}")
                resp = None
        if resp is None:
            raise HistoryError(f"stooq request failed for {symbol}: " + " | ".join(errors))

        text = resp.text.strip()
        if not text or text.lower().startswith("<!") or "not found" in text.lower():
            raise HistoryError(f"stooq returned no CSV for {symbol}.")
        # Stooq sends a one-line 'No data' when the symbol is missing.
        if "date" not in text.lower().splitlines()[0]:
            raise HistoryError(f"stooq did not return a daily CSV header for {symbol}: {text[:120]!r}")

        try:
            raw = pd.read_csv(StringIO(text))
        except Exception as exc:  # noqa: BLE001
            raise HistoryError(f"stooq CSV parse failed for {symbol}: {exc}") from exc

        frame = normalize_ohlcv(raw)
        notes = [
            f"stooq prices for {symbol} are typically split-adjusted; this is not guaranteed "
            "to match an exchange official unadjusted close."
        ]
        source = f"stooq {symbol} (daily CSV; typically split-adjusted)"
        return HistoryResult(
            frame=frame,
            source=source,
            adjust="stooq-default",
            notes=notes,
        )
