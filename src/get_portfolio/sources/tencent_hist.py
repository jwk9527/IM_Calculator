"""Tencent Finance (gtimg) daily history. Reliable for HK; A-shares go through akshare TX."""

from __future__ import annotations

from datetime import date

import pandas as pd
import requests

from get_portfolio.sources.base import HistoryError, HistoryResult, ensure_share_volume, normalize_ohlcv
from get_portfolio.tickers import ParsedTicker

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://gu.qq.com/",
}

# HK: hkfqkline with the qfq flag is the endpoint that actually returns a full daily series
# (the unadjusted flag often comes back empty). Closes are labeled accordingly.
HK_URL = "https://web.ifzq.gtimg.cn/appstock/app/hkfqkline/get"


class TencentHistoryAdapter:
    name = "tencent"

    def fetch(self, parsed: ParsedTicker, as_of: date, *, adjust: str) -> HistoryResult:
        if parsed.market == "HK":
            return self._fetch_hk(parsed, as_of, adjust=adjust)
        if parsed.market == "CN":
            return self._fetch_a_via_akshare_tx(parsed, as_of, adjust=adjust)
        raise HistoryError(
            "tencent daily history is not used for US names in this build "
            "(usfqkline does not return a usable multi-year series)."
        )

    def _fetch_hk(self, parsed: ParsedTicker, as_of: date, *, adjust: str) -> HistoryResult:
        symbol = f"hk{parsed.symbol}"
        # Request enough bars for 60d vol plus slack. The last param must be 'qfq' or the API returns nothing.
        param = f"{symbol},day,,,800,qfq"
        try:
            r = requests.get(HK_URL, params={"param": param}, headers=HEADERS, timeout=20)
            r.raise_for_status()
            payload = r.json()
        except Exception as exc:  # noqa: BLE001
            raise HistoryError(f"tencent hkfqkline failed for {symbol}: {exc}") from exc

        data = ((payload or {}).get("data") or {}).get(symbol) or {}
        series = data.get("qfqday") or data.get("day") or data.get("hfqday") or []
        if not series:
            raise HistoryError(f"tencent hkfqkline returned no bars for {symbol}.")

        rows = []
        for item in series:
            # date, open, close, high, low, volume, ...
            if not item or len(item) < 6:
                continue
            rows.append(
                {
                    "date": item[0],
                    "open": item[1],
                    "close": item[2],
                    "high": item[3],
                    "low": item[4],
                    "volume": item[5],
                }
            )
        frame = normalize_ohlcv(pd.DataFrame(rows))
        frame = frame[frame["date"] <= pd.Timestamp(max(as_of, date.today()))]
        frame, vol_notes = ensure_share_volume(frame, market="HK", source=f"tencent {symbol}")
        notes = list(vol_notes)
        notes.append(
            f"tencent {symbol}: series requested with qfq flag (unadjusted flag is empty on this API); "
            "label shown as tencent-qfq."
        )
        return HistoryResult(
            frame=frame.reset_index(drop=True),
            source=f"tencent hkfqkline {symbol} (qfq)",
            adjust="qfq",
            notes=notes,
        )

    def _fetch_a_via_akshare_tx(self, parsed: ParsedTicker, as_of: date, *, adjust: str) -> HistoryResult:
        import akshare as ak

        adj = adjust or ""
        from get_portfolio.sources.base import lookback_start

        start = lookback_start(as_of)
        end = max(as_of, date.today())
        try:
            df = ak.stock_zh_a_hist_tx(
                symbol=parsed.sina_symbol,
                start_date=start.strftime("%Y%m%d"),
                end_date=end.strftime("%Y%m%d"),
                adjust=adj,
            )
        except Exception as exc:  # noqa: BLE001
            raise HistoryError(f"tencent/akshare TX A-share history failed: {exc}") from exc
        frame = normalize_ohlcv(df)
        frame, vol_notes = ensure_share_volume(frame, market="CN", source="akshare.stock_zh_a_hist_tx")
        label = "qfq" if adj == "qfq" else "unadjusted"
        return HistoryResult(
            frame=frame,
            source=f"akshare.stock_zh_a_hist_tx ({label})",
            adjust=label,
            notes=vol_notes,
        )
