"""Yahoo Finance history adapter (fallback for US / HK, also usable for A-shares)."""

from __future__ import annotations

from datetime import date, timedelta

from get_portfolio.sources.base import HistoryError, HistoryResult, lookback_start, normalize_ohlcv
from get_portfolio.tickers import ParsedTicker


class YFinanceHistoryAdapter:
    name = "yfinance"

    def fetch(self, parsed: ParsedTicker, as_of: date, *, adjust: str) -> HistoryResult:
        import yfinance as yf

        symbol = parsed.yfinance_symbol
        start = lookback_start(as_of)
        # yfinance end is exclusive; go one day past as-of / today so the as-of bar is included.
        end = max(as_of, date.today()) + timedelta(days=1)
        want_qfq = bool(adjust and adjust.lower() in {"qfq", "adj", "adjusted"})

        try:
            ticker = yf.Ticker(symbol)
            raw = ticker.history(
                start=start.isoformat(),
                end=end.isoformat(),
                interval="1d",
                auto_adjust=want_qfq,
                actions=False,
            )
        except Exception as exc:  # noqa: BLE001
            raise HistoryError(f"yfinance history failed for {symbol}: {exc}") from exc

        if raw is None or raw.empty:
            raise HistoryError(f"yfinance returned no rows for {symbol}.")

        work = raw.reset_index()
        # Column may be Date or Datetime
        if "Date" in work.columns:
            work = work.rename(columns={"Date": "date"})
        elif "Datetime" in work.columns:
            work = work.rename(columns={"Datetime": "date"})
        frame = normalize_ohlcv(work)
        label_adj = "qfq" if want_qfq else "unadjusted"
        source = f"yfinance {symbol} (auto_adjust={str(want_qfq).lower()}, {label_adj})"
        return HistoryResult(frame=frame, source=source, adjust=label_adj)
