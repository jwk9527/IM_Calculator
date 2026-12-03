"""East Money (eastmoney) daily kline via numbered push2his hosts.

The un-numbered push2his.eastmoney.com host is often rate-limited. Numbered
hosts such as 33.push2his.eastmoney.com typically still return close + volume
for US, HK and A-shares, which is important when Sina / Yahoo fail.
"""

from __future__ import annotations

from datetime import date

import requests

from get_portfolio.sources.base import HistoryError, HistoryResult, ensure_share_volume, normalize_ohlcv
from get_portfolio.tickers import ParsedTicker

EM_HOSTS = (
    "33",
    "63",
    "8",
    "16",
    "17",
    "28",
    "48",
    "79",
    "82",
    "2",
    "4",
    "9",
    "12",
    "18",
    "24",
    "29",
    "32",
    "36",
    "40",
    "47",
    "91",
    "92",
)

KLINE_PATH = "https://{host}.push2his.eastmoney.com/api/qt/stock/kline/get"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://quote.eastmoney.com/",
}

# US East Money market prefixes: 105=NASDAQ, 106=NYSE, 107=AMEX/other.
US_MARKET_PREFIXES = ("105", "106", "107", "153")


def _secid_candidates(parsed: ParsedTicker) -> list[str]:
    if parsed.market == "HK":
        return [f"116.{parsed.symbol}"]
    if parsed.market == "CN":
        if parsed.exchange == "SH" or parsed.symbol.startswith("6"):
            return [f"1.{parsed.symbol}"]
        return [f"0.{parsed.symbol}"]
    # US: try common prefixes and a couple of symbol spellings (BRK.B vs BRK-B).
    symbols = [parsed.symbol, parsed.symbol.replace(".", "-"), parsed.symbol.replace("-", ".")]
    seen: list[str] = []
    for prefix in US_MARKET_PREFIXES:
        for sym in symbols:
            secid = f"{prefix}.{sym}"
            if secid not in seen:
                seen.append(secid)
    return seen


def _period_fqt(adjust: str) -> str:
    adj = (adjust or "").lower()
    if adj in {"qfq", "adj", "adjusted"}:
        return "1"
    if adj in {"hfq"}:
        return "2"
    return "0"


def _parse_klines(payload: dict, start: date | None, end: date | None):
    data = (payload or {}).get("data") or {}
    klines = data.get("klines") or []
    if not klines:
        return None, data.get("name")
    import pandas as pd

    rows = [item.split(",") for item in klines]
    df = pd.DataFrame(rows)
    # 日期,开盘,收盘,最高,最低,成交量,成交额,...
    df = df.iloc[:, :7]
    df.columns = ["date", "open", "close", "high", "low", "volume", "amount"]
    df = normalize_ohlcv(df)
    if start is not None:
        df = df[df["date"] >= pd.Timestamp(start)]
    if end is not None:
        df = df[df["date"] <= pd.Timestamp(end)]
    return df.reset_index(drop=True), data.get("name")


def _get_json(url: str, params: dict) -> dict:
    last = None
    for timeout in (12, 18):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except Exception as exc:  # noqa: BLE001
            last = exc
            continue
    raise HistoryError(str(last))


class EastMoneyHistoryAdapter:
    name = "eastmoney"

    def fetch(self, parsed: ParsedTicker, as_of: date, *, adjust: str) -> HistoryResult:
        import pandas as pd

        params_base = {
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
            "klt": "101",
            "fqt": _period_fqt(adjust),
            "end": "20500000",
            "lmt": "1000000",
        }
        errors: list[str] = []
        for secid in _secid_candidates(parsed):
            for host in EM_HOSTS:
                url = KLINE_PATH.format(host=host)
                try:
                    payload = _get_json(url, {**params_base, "secid": secid})
                    frame, name = _parse_klines(payload, start=None, end=max(as_of, date.today()))
                    if frame is None or frame.empty:
                        errors.append(f"{host}/{secid}: empty klines")
                        continue
                    frame, vol_notes = ensure_share_volume(
                        frame, market=parsed.market, source=f"eastmoney {secid}"
                    )
                    label_adj = "qfq" if _period_fqt(adjust) == "1" else "unadjusted"
                    source = (
                        f"eastmoney {secid} via {host}.push2his.eastmoney.com "
                        f"({label_adj}, {name or parsed.canonical_id})"
                    )
                    return HistoryResult(
                        frame=frame,
                        source=source,
                        adjust=label_adj,
                        notes=vol_notes,
                    )
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{host}/{secid}: {exc}")
                    continue
        raise HistoryError(
            f"eastmoney history failed for {parsed.canonical_id}: " + " | ".join(errors[-8:])
        )
