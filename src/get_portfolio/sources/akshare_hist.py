"""AkShare history adapter (first choice, typically strongest for A-shares)."""

from __future__ import annotations

from datetime import date

from get_portfolio.config import FETCH_RETRIES, FETCH_RETRY_BACKOFF_SECONDS
from get_portfolio.sources.base import HistoryError, HistoryResult, lookback_start, normalize_ohlcv
from get_portfolio.tickers import ParsedTicker


def _retry(fn, *, label: str):
    import time

    last = None
    for attempt in range(1, FETCH_RETRIES + 1):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < FETCH_RETRIES:
                time.sleep(FETCH_RETRY_BACKOFF_SECONDS * attempt)
    raise HistoryError(f"{label} failed after {FETCH_RETRIES} attempts: {last}") from last


class AkshareHistoryAdapter:
    name = "akshare"

    def fetch(self, parsed: ParsedTicker, as_of: date, *, adjust: str) -> HistoryResult:
        import akshare as ak

        start = lookback_start(as_of)
        end = max(as_of, date.today())
        adj = adjust or ""

        def _sina():
            if parsed.market == "CN":
                df = ak.stock_zh_a_hist_sina(
                    symbol=parsed.sina_symbol,
                    period="daily",
                    start_date=start.strftime("%Y%m%d"),
                    end_date=end.strftime("%Y%m%d"),
                    adjust=adj,
                )
                source = "akshare.stock_zh_a_hist_sina"
            elif parsed.market == "HK":
                df = ak.stock_hk_hist_sina(
                    symbol=parsed.sina_symbol,
                    period="daily",
                    adjust=adj,
                )
                source = "akshare.stock_hk_hist_sina"
            else:
                df = ak.stock_us_hist_sina(
                    symbol=parsed.sina_symbol,
                    period="daily",
                    adjust=adj,
                )
                source = "akshare.stock_us_hist_sina"
            out = normalize_ohlcv(df)
            out.attrs["source"] = source
            return out, source

        def _tx():
            df = ak.stock_zh_a_hist_tx(
                symbol=parsed.sina_symbol,
                start_date=start.strftime("%Y%m%d"),
                end_date=end.strftime("%Y%m%d"),
                adjust=adj,
            )
            out = normalize_ohlcv(df)
            out.attrs["source"] = "akshare.stock_zh_a_hist_tx"
            return out, "akshare.stock_zh_a_hist_tx"

        try:
            frame, source = _retry(
                _sina,
                label=f"akshare sina {parsed.canonical_id} adjust={adj or 'unadjusted'}",
            )
        except Exception as primary:
            if parsed.market != "CN":
                raise HistoryError(str(primary)) from primary
            try:
                frame, source = _retry(
                    _tx,
                    label=f"akshare tencent {parsed.canonical_id} adjust={adj or 'unadjusted'}",
                )
            except Exception as secondary:
                raise HistoryError(
                    f"akshare A-share history failed (sina: {primary}; tencent: {secondary})"
                ) from secondary

        label_adj = "unadjusted" if not adj else adj
        return HistoryResult(
            frame=frame,
            source=f"{source} ({label_adj})",
            adjust=label_adj,
        )
