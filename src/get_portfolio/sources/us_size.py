"""US issuer size helpers: SEC shares outstanding and Nasdaq latest cap (no API key)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable

import pandas as pd
import requests

from get_portfolio.cache import get_or_fetch_frame
from get_portfolio.config import SEC_USER_AGENT

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_CONCEPT_URL = (
    "https://data.sec.gov/api/xbrl/companyconcept/CIK{cik}/"
    "{taxonomy}/{tag}.json"
)
NASDAQ_SUMMARY_URL = "https://api.nasdaq.com/api/quote/{symbol}/summary"
NASDAQ_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://www.nasdaq.com/",
}
SEC_HEADERS = {
    "User-Agent": SEC_USER_AGENT,
    "Accept": "application/json",
}
# Prefer the official cover-page shares tag, then the us-gaap outstanding tag.
SEC_SHARE_TAGS = (
    ("dei", "EntityCommonStockSharesOutstanding"),
    ("us-gaap", "CommonStockSharesOutstanding"),
)


class UsSizeError(RuntimeError):
    pass


@dataclass(frozen=True)
class SecSharesPoint:
    shares: float
    end: str
    filed: str | None
    form: str | None
    accn: str | None
    tag: str


def _as_date(value) -> date | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, date) and not isinstance(value, pd.Timestamp):
        return value
    ts = pd.to_datetime(value, errors="coerce")
    if pd.isna(ts):
        return None
    return pd.Timestamp(ts).date()


def parse_money(value) -> float:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return float("nan")
    if isinstance(value, dict):
        value = value.get("value")
    text = str(value).replace("$", "").replace(",", "").strip()
    if text in {"", "--", "N/A", "None"}:
        return float("nan")
    return float(text)


def close_on_date(history: pd.DataFrame | None, day: date) -> float | None:
    """Unadjusted close on *exactly* ``day``, or None if that session is missing."""
    if history is None or history.empty or "close" not in history.columns or "date" not in history.columns:
        return None
    work = history.copy()
    work["date"] = pd.to_datetime(work["date"], errors="coerce").dt.normalize()
    work["close"] = pd.to_numeric(work["close"], errors="coerce")
    row = work[work["date"] == pd.Timestamp(day)]
    if row.empty:
        return None
    val = float(row.iloc[-1]["close"])
    if val <= 0 or pd.isna(val):
        return None
    return val


def close_on_or_before(history: pd.DataFrame | None, day: date) -> tuple[float | None, str | None]:
    if history is None or history.empty or "close" not in history.columns or "date" not in history.columns:
        return None, None
    work = history.copy()
    work["date"] = pd.to_datetime(work["date"], errors="coerce").dt.normalize()
    work["close"] = pd.to_numeric(work["close"], errors="coerce")
    work = work.dropna(subset=["date", "close"])
    work = work[(work["date"] <= pd.Timestamp(day)) & (work["close"] > 0)]
    if work.empty:
        return None, None
    row = work.sort_values("date").iloc[-1]
    return float(row["close"]), pd.Timestamp(row["date"]).date().isoformat()


def implied_shares(mkt_cap: float, close: float) -> float:
    if close is None or close <= 0 or mkt_cap is None or mkt_cap <= 0:
        raise ValueError("market cap and close must be positive to imply shares.")
    return float(mkt_cap) / float(close)


def market_cap_from_shares(shares: float, close: float) -> float:
    if shares is None or shares <= 0 or close is None or close <= 0:
        raise ValueError("shares and close must be positive to compute market cap.")
    return float(shares) * float(close)


def pick_sec_shares_record(rows: Iterable[dict[str, Any]], as_of: date, *, tag: str) -> SecSharesPoint | None:
    """Last shares figure that was *public* on ``as_of`` (filed <= as-of, period end <= as-of)."""
    candidates: list[tuple[date, date, float, dict[str, Any]]] = []
    for raw in rows:
        end = _as_date(raw.get("end") or raw.get("instant") or raw.get("date"))
        try:
            val = float(raw.get("val") if raw.get("val") is not None else raw.get("value") or raw.get("shares"))
        except (TypeError, ValueError):
            continue
        if end is None or val <= 0:
            continue
        if end > as_of:
            continue
        filed = _as_date(raw.get("filed"))
        if filed is not None and filed > as_of:
            # 10-K/10-Q not yet filed as of the valuation date — do not look ahead.
            continue
        candidates.append((filed or date.min, end, val, raw))
    if not candidates:
        return None
    filed_d, end_d, val, raw = max(candidates, key=lambda item: (item[0], item[1], item[2]))
    return SecSharesPoint(
        shares=float(val),
        end=end_d.isoformat(),
        filed=None if filed_d == date.min else filed_d.isoformat(),
        form=(raw.get("form") or None),
        accn=(raw.get("accn") or None),
        tag=tag,
    )


def _sec_get(url: str) -> Any:
    try:
        response = requests.get(url, headers=SEC_HEADERS, timeout=20)
        response.raise_for_status()
        return response.json()
    except Exception as exc:  # noqa: BLE001
        raise UsSizeError(f"SEC request failed for {url}: {exc}") from exc


def _ticker_aliases(symbol: str) -> list[str]:
    text = str(symbol).strip().upper()
    aliases = [text]
    if "." in text:
        aliases.append(text.replace(".", "-"))
    if "-" in text:
        aliases.append(text.replace("-", "."))
    # unique, stable order
    out: list[str] = []
    for item in aliases:
        if item and item not in out:
            out.append(item)
    return out


def lookup_sec_cik(symbol: str, *, force: bool = False) -> str:
    def fetcher() -> pd.DataFrame:
        payload = _sec_get(SEC_TICKERS_URL)
        if not isinstance(payload, dict):
            raise UsSizeError("SEC company_tickers.json was not an object.")
        rows = []
        for rec in payload.values():
            if not isinstance(rec, dict):
                continue
            ticker = str(rec.get("ticker") or "").strip().upper()
            cik = rec.get("cik_str")
            if not ticker or cik is None:
                continue
            rows.append({"ticker": ticker, "cik": int(cik), "title": rec.get("title")})
        if not rows:
            raise UsSizeError("SEC company_tickers.json had no ticker rows.")
        return pd.DataFrame(rows)

    df, _, _ = get_or_fetch_frame("mktcap", "SEC_company_tickers", fetcher, force=force)
    aliases = _ticker_aliases(symbol)
    work = df.copy()
    work["ticker"] = work["ticker"].astype(str).str.strip().str.upper()
    hit = work[work["ticker"].isin(aliases)]
    if hit.empty:
        raise UsSizeError(f"SEC company_tickers has no CIK for {symbol!r} (tried {aliases}).")
    cik = int(hit.iloc[0]["cik"])
    return f"{cik:010d}"


def _concept_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    units = (payload or {}).get("units") or {}
    if not units:
        return []
    for key in ("shares", "pure", "number"):
        if key in units and units[key]:
            return list(units[key])
    # first non-empty unit list
    for values in units.values():
        if values:
            return list(values)
    return []


def fetch_sec_shares(symbol: str, as_of: date, *, force: bool = False) -> SecSharesPoint:
    cik = lookup_sec_cik(symbol, force=force)
    last_err: Exception | None = None
    for taxonomy, tag in SEC_SHARE_TAGS:
        cache_key = f"SEC_shares_{cik}_{taxonomy}_{tag}"

        def fetcher(taxonomy=taxonomy, tag=tag) -> pd.DataFrame:
            url = SEC_CONCEPT_URL.format(cik=cik, taxonomy=taxonomy, tag=tag)
            payload = _sec_get(url)
            rows = _concept_rows(payload)
            if not rows:
                raise UsSizeError(f"SEC concept {taxonomy}:{tag} for CIK{cik} had no unit rows.")
            frame = pd.DataFrame(rows)
            for col in ("end", "val", "filed", "form", "accn", "frame", "fy", "fp"):
                if col not in frame.columns:
                    frame[col] = None
            return frame[["end", "val", "filed", "form", "accn", "frame", "fy", "fp"]]

        try:
            df, _, _ = get_or_fetch_frame("mktcap", cache_key, fetcher, min_end=as_of, force=force)
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            continue
        records = df.to_dict(orient="records")
        point = pick_sec_shares_record(records, as_of, tag=f"{taxonomy}:{tag}")
        if point is not None:
            return point
        last_err = UsSizeError(
            f"SEC {taxonomy}:{tag} (CIK{cik}) has no shares record with "
            f"period end and filing date on or before {as_of}."
        )
    raise UsSizeError(
        f"No SEC shares outstanding on or before {as_of} for {symbol} (CIK{cik}): {last_err}"
    )


def parse_nasdaq_summary_shares(payload: dict[str, Any]) -> tuple[float, float, float]:
    """Return (latest_market_cap, previous_close, implied_shares) from a Nasdaq summary JSON."""
    data = (payload or {}).get("data") or {}
    summary = data.get("summaryData") or {}
    cap = parse_money(summary.get("MarketCap"))
    prev = parse_money(summary.get("PreviousClose"))
    if not (cap > 0 and prev > 0):
        raise UsSizeError(
            "Nasdaq summary is missing a usable MarketCap or PreviousClose "
            f"(MarketCap={summary.get('MarketCap')}, PreviousClose={summary.get('PreviousClose')})."
        )
    return float(cap), float(prev), float(cap) / float(prev)


def fetch_nasdaq_latest_shares(symbol: str) -> tuple[float, float, float, str]:
    """Latest Nasdaq official MarketCap / PreviousClose as implied shares. Not historical."""
    url = NASDAQ_SUMMARY_URL.format(symbol=str(symbol).strip().upper())
    try:
        response = requests.get(url, headers=NASDAQ_HEADERS, params={"assetclass": "stocks"}, timeout=20)
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:  # noqa: BLE001
        raise UsSizeError(f"Nasdaq summary failed for {symbol}: {exc}") from exc
    cap, prev, shares = parse_nasdaq_summary_shares(payload)
    source = (
        f"nasdaq official summary MarketCap ({cap:g}) / PreviousClose ({prev:g}) "
        f"(latest snapshot; implied shares={shares:g})"
    )
    return cap, prev, shares, source
