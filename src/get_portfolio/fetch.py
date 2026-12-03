"""Fetch listing history and issuer size. History goes through the source adapter chain."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable

import pandas as pd

from get_portfolio.cache import get_or_fetch_frame
from get_portfolio.config import (
    CLOSE_ADJUST,
    FETCH_RETRIES,
    FETCH_RETRY_BACKOFF_SECONDS,
    MARKET_CAP_YI_TO_UNITS,
    VOL_ADJUST_PREFERRED,
    VOL_WINDOW_LONG,
)
from get_portfolio.sources.chain import fetch_price_history
from get_portfolio.sources.us_size import (
    UsSizeError,
    close_on_date,
    close_on_or_before,
    fetch_nasdaq_latest_shares,
    fetch_sec_shares,
    implied_shares,
    market_cap_from_shares,
)
from get_portfolio.tickers import ParsedTicker


class FetchError(RuntimeError):
    pass


def _retry(fn: Callable[[], Any], *, label: str) -> Any:
    last: Exception | None = None
    for attempt in range(1, FETCH_RETRIES + 1):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 — want a clear per-name error for any source failure
            last = exc
            if attempt < FETCH_RETRIES:
                time.sleep(FETCH_RETRY_BACKOFF_SECONDS * attempt)
    raise FetchError(f"{label} failed after {FETCH_RETRIES} attempts: {last}") from last


def _normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        raise FetchError("History is empty.")
    work = df.copy()
    rename = {}
    for col in work.columns:
        key = str(col).strip().lower()
        mapping = {
            "date": "date",
            "日期": "date",
            "open": "open",
            "开盘": "open",
            "high": "high",
            "最高": "high",
            "low": "low",
            "最低": "low",
            "close": "close",
            "收盘": "close",
            "volume": "volume",
            "成交量": "volume",
            "amount": "amount",
            "成交额": "amount",
            "outstanding_share": "outstanding_share",
            "turnover": "turnover",
        }
        if key in mapping:
            rename[col] = mapping[key]
    work = work.rename(columns=rename)
    if "date" not in work.columns or "close" not in work.columns:
        raise FetchError(f"History missing date/close columns: {list(df.columns)}")
    work["date"] = pd.to_datetime(work["date"], errors="coerce").dt.normalize()
    work = work.dropna(subset=["date"])
    for col in ("open", "high", "low", "close", "volume", "amount", "outstanding_share"):
        if col in work.columns:
            work[col] = pd.to_numeric(work[col], errors="coerce")
    work = work.sort_values("date").drop_duplicates(subset=["date"], keep="last")
    return work.reset_index(drop=True)


def _lookback_start(as_of: date) -> date:
    days = HISTORY_LOOKBACK_TRADING_DAYS * 2 + HISTORY_CALENDAR_BUFFER_DAYS
    return as_of - timedelta(days=days)


@dataclass
class HistoryBundle:
    close_history: pd.DataFrame
    vol_history: pd.DataFrame
    close_source: str
    vol_source: str
    vol_adjust: str
    notes: list[str] = field(default_factory=list)


def fetch_history(parsed: ParsedTicker, as_of: date, *, force: bool = False) -> HistoryBundle:
    """Unadjusted OHLCV for close/ADV; qfq for vol when the source window is valid.

    History is obtained from the adapter chain (akshare first, then yfinance, then
    stooq for US/HK). The actual vendor used is stored on the bundle and must be shown
    in the UI / CLI. Close and vol series may come from different adjust modes of the
    same vendor, or vol may fall back to the close series; mixed *vendors* for close
    vs vol are avoided by retrying vol on the close vendor only if needed, otherwise
    both labels are shown explicitly.
    """
    close_res = fetch_price_history(
        parsed,
        as_of,
        adjust=CLOSE_ADJUST,
        force=force,
        min_trading_days=VOL_WINDOW_LONG + 1,
    )
    notes: list[str] = list(close_res.notes)
    notes.append(f"{parsed.canonical_id}: close/ADV source = {close_res.source}")
    vol_adjust = VOL_ADJUST_PREFERRED
    try:
        vol_res = fetch_price_history(
            parsed,
            as_of,
            adjust=vol_adjust,
            force=force,
            min_trading_days=VOL_WINDOW_LONG + 1,
        )
        vol_hist = vol_res.frame
        vol_src = vol_res.source
        vol_adjust = vol_res.adjust
        notes.extend(vol_res.notes)
        if "close" in vol_hist.columns and (vol_hist["close"] <= 0).any():
            notes.append(
                f"{parsed.canonical_id}: preferred {vol_adjust} history has non-positive closes; "
                "volatility will use only the valid tail or fall back to unadjusted."
            )
        notes.append(f"{parsed.canonical_id}: vol source = {vol_src}")
        # If close and vol came from different vendors, say so plainly (do not hide it).
        close_vendor = close_res.source.split()[0]
        vol_vendor = vol_src.split()[0]
        if close_vendor != vol_vendor:
            notes.append(
                f"{parsed.canonical_id}: close/ADV vendor ({close_res.source}) differs from "
                f"vol vendor ({vol_src}). Both labels are shown; they are not silently mixed."
            )
    except Exception as exc:  # noqa: BLE001
        vol_hist = close_res.frame
        vol_src = close_res.source
        vol_adjust = close_res.adjust or "unadjusted"
        notes.append(
            f"{parsed.canonical_id}: could not fetch {VOL_ADJUST_PREFERRED} prices ({exc}); "
            f"volatility uses the close/ADV series from {vol_src}."
        )
    return HistoryBundle(
        close_history=close_res.frame,
        vol_history=vol_hist,
        close_source=close_res.source,
        vol_source=vol_src,
        vol_adjust=vol_adjust or "unadjusted",
        notes=notes,
    )


@dataclass
class SizeSnapshot:
    shares_outstanding: float | None
    shares_outstanding_as_of: str | None
    shares_outstanding_source: str | None
    shares_outstanding_is_historical: bool | None
    mkt_cap: float | None
    mkt_cap_currency: str
    mkt_cap_as_of: str | None
    mkt_cap_source: str | None
    mkt_cap_is_historical: bool | None
    mkt_cap_error: str | None = None
    notes: list[str] = field(default_factory=list)


def fetch_size(
    parsed: ParsedTicker,
    as_of: date,
    close: float | None,
    close_history: pd.DataFrame | None,
    *,
    force: bool = False,
) -> SizeSnapshot:
    if parsed.market == "CN":
        return _size_a_share(parsed, as_of, close, close_history, force=force)
    if parsed.market == "HK":
        return _size_from_baidu_or_latest(
            parsed,
            as_of,
            close,
            baidu_fn_name="stock_hk_valuation_baidu",
            latest_fn=_latest_hk_size,
            force=force,
        )
    return _size_us(parsed, as_of, close, close_history, force=force)


def _outstanding_from_a_history(
    history: pd.DataFrame, as_of: date
) -> tuple[float | None, str | None]:
    if history is None or history.empty or "outstanding_share" not in history.columns:
        return None, None
    work = history.copy()
    work["date"] = pd.to_datetime(work["date"]).dt.normalize()
    work = work[work["date"] <= pd.Timestamp(as_of)].dropna(subset=["outstanding_share"])
    work = work[work["outstanding_share"] > 0]
    if work.empty:
        return None, None
    row = work.iloc[-1]
    return float(row["outstanding_share"]), pd.Timestamp(row["date"]).date().isoformat()


def _size_a_share(
    parsed: ParsedTicker,
    as_of: date,
    close: float | None,
    close_history: pd.DataFrame | None,
    *,
    force: bool,
) -> SizeSnapshot:
    notes: list[str] = []
    shares, shares_as_of = _outstanding_from_a_history(close_history, as_of)
    mkt_cap = None
    mkt_cap_as_of = None
    mkt_cap_source = None
    mkt_hist = False
    shares_source = None
    shares_hist = None
    if shares is not None and close is not None:
        mkt_cap = shares * close
        mkt_cap_as_of = shares_as_of
        mkt_cap_source = (
            f"outstanding_share × unadjusted close; outstanding_share from "
            f"akshare.stock_zh_a_hist_sina on {shares_as_of} (point-in-time)"
        )
        mkt_hist = True
        shares_source = f"akshare.stock_zh_a_hist_sina outstanding_share on {shares_as_of} (point-in-time)"
        shares_hist = True
    else:
        notes.append(
            f"{parsed.canonical_id}: sina history had no outstanding_share as of {as_of}; "
            "will try baidu 总市值."
        )
        baidu = _baidu_mkt_cap(parsed, as_of, "stock_zh_valuation_baidu", force=force)
        if baidu is not None:
            value, value_date, source = baidu
            mkt_cap, mkt_cap_as_of, mkt_cap_source, mkt_hist = value, value_date, source, True
            if close and close > 0:
                shares = mkt_cap / close
                shares_as_of = value_date
                shares_source = f"implied as baidu 总市值 ({value_date}) / close"
                shares_hist = True
                notes.append(
                    f"{parsed.canonical_id}: shares outstanding implied from baidu market cap / close."
                )
    return SizeSnapshot(
        shares_outstanding=shares,
        shares_outstanding_as_of=shares_as_of,
        shares_outstanding_source=shares_source,
        shares_outstanding_is_historical=shares_hist,
        mkt_cap=mkt_cap,
        mkt_cap_currency=parsed.trading_currency,
        mkt_cap_as_of=mkt_cap_as_of,
        mkt_cap_source=mkt_cap_source,
        mkt_cap_is_historical=mkt_hist,
        mkt_cap_error=None if mkt_cap is not None else (f"{parsed.canonical_id}: no market cap / shares outstanding available for as-of {as_of}."),
        notes=notes,
    )



def _size_us(
    parsed: ParsedTicker,
    as_of: date,
    close: float | None,
    close_history: pd.DataFrame | None,
    *,
    force: bool,
) -> SizeSnapshot:
    """US market cap: prefer last public SEC shares × unadjusted close on the used as-of."""
    notes: list[str] = []
    errors: list[str] = []
    used = as_of.isoformat()
    currency = parsed.trading_currency

    def _done(
        *,
        shares,
        shares_as_of,
        shares_source,
        shares_hist,
        mkt_cap,
        mkt_cap_as_of,
        mkt_cap_source,
        mkt_hist,
        extra_notes: list[str],
    ) -> SizeSnapshot:
        return SizeSnapshot(
            shares_outstanding=shares,
            shares_outstanding_as_of=shares_as_of,
            shares_outstanding_source=shares_source,
            shares_outstanding_is_historical=shares_hist,
            mkt_cap=mkt_cap,
            mkt_cap_currency=currency,
            mkt_cap_as_of=mkt_cap_as_of,
            mkt_cap_source=mkt_cap_source,
            mkt_cap_is_historical=mkt_hist,
            mkt_cap_error=None,
            notes=notes + extra_notes,
        )

    # 1) SEC 10-K/10-Q shares outstanding (filed on or before as-of) × as-of close.
    try:
        sec = fetch_sec_shares(parsed.symbol, as_of, force=force)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"SEC shares outstanding: {exc}")
        sec = None
    if sec is not None and close and close > 0:
        mkt_cap = market_cap_from_shares(sec.shares, close)
        filed_bit = f", {sec.form} filed {sec.filed}" if sec.filed else ""
        source = (
            f"{sec.tag} (period end {sec.end}{filed_bit}) × unadjusted close on {used}"
        )
        extra = [
            f"{parsed.canonical_id}: US market cap uses last SEC shares outstanding "
            f"available on {used} (period end {sec.end}"
            f"{', filed ' + sec.filed if sec.filed else ''}"
            f"{', ' + sec.form if sec.form else ''}), not a daily shares series. "
            f"Buybacks or issuances between the period end and the as-of close are not reflected."
        ]
        return _done(
            shares=sec.shares,
            shares_as_of=sec.end,
            shares_source=source.split(" × ")[0] + f" (public on or before {used})",
            shares_hist=True,
            mkt_cap=mkt_cap,
            mkt_cap_as_of=used,
            mkt_cap_source=source,
            mkt_hist=True,
            extra_notes=extra,
        )
    if close is None or close <= 0:
        errors.append(f"no unadjusted close on used as-of {used}")

    # 2) Baidu 总市值: exact as-of point, else implied shares from last baidu date × as-of close.
    baidu = _baidu_mkt_cap(parsed, as_of, "stock_us_valuation_baidu", force=force)
    if baidu is None:
        errors.append("akshare.stock_us_valuation_baidu 总市值: no point on or before as-of")
    else:
        baidu_cap, baidu_date, baidu_source = baidu
        if baidu_date == used and baidu_cap and baidu_cap > 0:
            shares = None
            shares_as_of = baidu_date
            shares_source = None
            if close and close > 0:
                shares = implied_shares(baidu_cap, close)
                shares_source = f"implied as baidu 总市值 ({baidu_date}) / unadjusted close on {used}"
            return _done(
                shares=shares,
                shares_as_of=shares_as_of,
                shares_source=shares_source,
                shares_hist=True,
                mkt_cap=baidu_cap,
                mkt_cap_as_of=baidu_date,
                mkt_cap_source=baidu_source,
                mkt_hist=True,
                extra_notes=[
                    f"{parsed.canonical_id}: used baidu 总市值 on the used as-of session {used}."
                ],
            )
        # Sparse baidu series: roll last cap into as-of via shares = cap/close on baidu date.
        baidu_day = date.fromisoformat(baidu_date)
        px = close_on_date(close_history, baidu_day)
        px_date = baidu_date
        if px is None:
            px, px_date = close_on_or_before(close_history, baidu_day)
        if px and close and close > 0 and baidu_cap > 0:
            shares = implied_shares(baidu_cap, px)
            mkt_cap = market_cap_from_shares(shares, close)
            source = (
                f"shares implied from baidu 总市值 on {baidu_date} / unadjusted close on {px_date} "
                f"× unadjusted close on {used} (baidu has no as-of session point; "
                f"shares assumed unchanged since {baidu_date})"
            )
            extra = [
                f"{parsed.canonical_id}: baidu 总市值 has no point on {used}; "
                f"last baidu point is {baidu_date}. Market cap is implied shares × as-of close, "
                f"not the raw baidu 总市值 from {baidu_date}."
            ]
            return _done(
                shares=shares,
                shares_as_of=baidu_date,
                shares_source=(
                    f"implied as baidu 总市值 ({baidu_date}) / unadjusted close on {px_date}"
                ),
                shares_hist=True,
                mkt_cap=mkt_cap,
                mkt_cap_as_of=used,
                mkt_cap_source=source,
                mkt_hist=True,
                extra_notes=extra,
            )
        errors.append(
            f"baidu 总市值 last point is {baidu_date} (not {used}) and close on that date "
            "was not available to imply shares"
        )

    # 3) Nasdaq official latest MarketCap / PreviousClose as shares × as-of close.
    try:
        _, _, nasdaq_shares, nasdaq_src = fetch_nasdaq_latest_shares(parsed.symbol)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"Nasdaq official summary: {exc}")
        nasdaq_shares = None
        nasdaq_src = None
    if nasdaq_shares and close and close > 0:
        mkt_cap = market_cap_from_shares(nasdaq_shares, close)
        latest_label = f"latest available (fetched {date.today().isoformat()})"
        source = (
            f"{nasdaq_src} × unadjusted close on {used} "
            f"(LATEST shares, not historical outstanding as of {used})"
        )
        extra = [
            f"{parsed.canonical_id}: US shares outstanding is the LATEST Nasdaq official figure "
            f"({nasdaq_src}), NOT a point-in-time value for {used}. "
            f"Market cap = those latest shares × unadjusted close on {used}."
        ]
        return _done(
            shares=nasdaq_shares,
            shares_as_of=latest_label,
            shares_source=nasdaq_src,
            shares_hist=False,
            mkt_cap=mkt_cap,
            mkt_cap_as_of=used,
            mkt_cap_source=source,
            mkt_hist=False,
            extra_notes=extra,
        )

    # 4) yfinance latest shares (or cap) × as-of close — last resort.
    try:
        yf_size = _latest_yfinance_size(parsed)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"yfinance size: {exc}")
        yf_size = {}
    yf_shares = yf_size.get("shares")
    if (not yf_shares) and yf_size.get("mkt_cap"):
        # Cannot safely convert a latest cap into as-of cap without a latest close;
        # only use explicit latest shares when present.
        pass
    if yf_shares and close and close > 0:
        shares = float(yf_shares)
        mkt_cap = market_cap_from_shares(shares, close)
        latest_label = yf_size.get("as_of") or f"latest available (fetched {date.today().isoformat()})"
        src = yf_size.get("shares_source") or "yfinance sharesOutstanding (latest snapshot)"
        source = f"{src} × unadjusted close on {used} (LATEST shares, not historical as of {used})"
        extra = [
            f"{parsed.canonical_id}: US shares outstanding is the LATEST yfinance figure, "
            f"NOT a point-in-time value for {used}. Market cap = those shares × unadjusted close on {used}."
        ]
        return _done(
            shares=shares,
            shares_as_of=latest_label,
            shares_source=src,
            shares_hist=False,
            mkt_cap=mkt_cap,
            mkt_cap_as_of=used,
            mkt_cap_source=source,
            mkt_hist=False,
            extra_notes=extra,
        )
    if not yf_size.get("shares") and not yf_size.get("mkt_cap"):
        errors.append("yfinance size: no sharesOutstanding or marketCap")
    elif not yf_shares:
        errors.append("yfinance size: marketCap present but no sharesOutstanding; not used as as-of cap")

    err = (
        f"{parsed.canonical_id}: no US market cap for as-of {used}. Tried: "
        + "; ".join(errors)
    )
    notes.append(err)
    return SizeSnapshot(
        shares_outstanding=None,
        shares_outstanding_as_of=None,
        shares_outstanding_source=None,
        shares_outstanding_is_historical=None,
        mkt_cap=None,
        mkt_cap_currency=currency,
        mkt_cap_as_of=None,
        mkt_cap_source=None,
        mkt_cap_is_historical=None,
        mkt_cap_error=err,
        notes=notes,
    )


def _size_from_baidu_or_latest(
    parsed: ParsedTicker,
    as_of: date,
    close: float | None,
    *,
    baidu_fn_name: str,
    latest_fn: Callable[[ParsedTicker], dict[str, Any]] | None,
    force: bool,
) -> SizeSnapshot:
    notes: list[str] = []
    shares = shares_as_of = shares_source = None
    shares_hist = None
    mkt_cap = mkt_cap_as_of = mkt_cap_source = None
    mkt_hist = None

    baidu = _baidu_mkt_cap(parsed, as_of, baidu_fn_name, force=force)
    if baidu is not None:
        mkt_cap, mkt_cap_as_of, mkt_cap_source = baidu
        mkt_hist = True
        if close and close > 0:
            shares = mkt_cap / close
            shares_as_of = mkt_cap_as_of
            shares_source = f"implied as baidu 总市值 ({mkt_cap_as_of}) / unadjusted close"
            shares_hist = True
            notes.append(
                f"{parsed.canonical_id}: shares outstanding is implied from historical market cap / close, "
                "not a direct shares-outstanding field."
            )
    elif latest_fn is not None:
        try:
            latest = latest_fn(parsed)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{parsed.canonical_id}: latest size fallback failed ({exc}).")
            latest = {}
        if latest.get("mkt_cap"):
            mkt_cap = float(latest["mkt_cap"])
            mkt_cap_as_of = latest.get("as_of") or f"latest available (fetched {date.today().isoformat()})"
            mkt_cap_source = latest.get("mkt_cap_source")
            mkt_hist = False
            notes.append(
                f"{parsed.canonical_id}: market cap is the LATEST available figure "
                f"({mkt_cap_source}), NOT a historical point-in-time value for {as_of}."
            )
        if latest.get("shares"):
            shares = float(latest["shares"])
            shares_as_of = latest.get("as_of") or f"latest available (fetched {date.today().isoformat()})"
            shares_source = latest.get("shares_source")
            shares_hist = False
            notes.append(
                f"{parsed.canonical_id}: shares outstanding is the LATEST available figure "
                f"({shares_source}), NOT a historical point-in-time value for {as_of}."
            )
        if shares is None and mkt_cap and close and close > 0:
            shares = mkt_cap / close
            shares_as_of = mkt_cap_as_of
            shares_source = f"implied as latest market cap / close ({mkt_cap_source})"
            shares_hist = False
    if (mkt_cap is None or shares is None) and parsed.market in {"US", "HK"}:
        try:
            yf_size = _latest_yfinance_size(parsed)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{parsed.canonical_id}: yfinance size fallback failed ({exc}).")
            yf_size = {}
        if mkt_cap is None and yf_size.get("mkt_cap"):
            mkt_cap = float(yf_size["mkt_cap"])
            mkt_cap_as_of = yf_size.get("as_of")
            mkt_cap_source = yf_size.get("mkt_cap_source")
            mkt_hist = False
            notes.append(
                f"{parsed.canonical_id}: market cap is the LATEST yfinance figure, "
                f"NOT a historical point-in-time value for {as_of}."
            )
        if shares is None and yf_size.get("shares"):
            shares = float(yf_size["shares"])
            shares_as_of = yf_size.get("as_of")
            shares_source = yf_size.get("shares_source")
            shares_hist = False
            notes.append(
                f"{parsed.canonical_id}: shares outstanding is the LATEST yfinance figure, "
                f"NOT a historical point-in-time value for {as_of}."
            )
        if shares is None and mkt_cap and close and close > 0:
            shares = mkt_cap / close
            shares_as_of = mkt_cap_as_of
            shares_source = f"implied as latest market cap / close ({mkt_cap_source})"
            shares_hist = False
    if mkt_cap is None and shares is None:
        notes.append(
            f"{parsed.canonical_id}: no market cap / shares outstanding available "
            f"for as-of {as_of}."
        )

    return SizeSnapshot(
        shares_outstanding=shares,
        shares_outstanding_as_of=shares_as_of,
        shares_outstanding_source=shares_source,
        shares_outstanding_is_historical=shares_hist,
        mkt_cap=mkt_cap,
        mkt_cap_currency=parsed.trading_currency,
        mkt_cap_as_of=mkt_cap_as_of,
        mkt_cap_source=mkt_cap_source,
        mkt_cap_is_historical=mkt_hist,
        mkt_cap_error=None if mkt_cap is not None else (f"{parsed.canonical_id}: no market cap / shares outstanding available for as-of {as_of}."),
        notes=notes,
    )


def _baidu_mkt_cap(
    parsed: ParsedTicker,
    as_of: date,
    fn_name: str,
    *,
    force: bool,
) -> tuple[float, str, str] | None:
    cache_key = f"{parsed.market}_{parsed.symbol}_{fn_name}"

    def fetcher() -> pd.DataFrame:
        import akshare as ak

        fn = getattr(ak, fn_name)
        # Prefer a long window so older as-of dates are covered; fall back to 1y.
        last_err = None
        for period in ("全部", "近三年", "近一年"):
            try:
                df = _retry(
                    lambda p=period: fn(symbol=parsed.symbol, indicator="总市值", period=p),
                    label=f"{fn_name} {parsed.canonical_id} period={period}",
                )
                if df is not None and not df.empty:
                    out = df.copy()
                    out.attrs["period"] = period
                    return out
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                continue
        raise FetchError(f"{fn_name} returned no market-cap series ({last_err})")

    try:
        df, meta, _ = get_or_fetch_frame(
            "mktcap",
            cache_key,
            fetcher,
            min_end=as_of,
            force=force,
        )
    except Exception:
        return None

    work = df.copy()
    # Expected columns: date, value (in 亿 of listing currency).
    col_map = {str(c).lower(): c for c in work.columns}
    date_col = col_map.get("date") or col_map.get("日期")
    value_col = col_map.get("value") or col_map.get("market_value") or col_map.get("总市值")
    if date_col is None or value_col is None:
        return None
    work["date"] = pd.to_datetime(work[date_col], errors="coerce").dt.normalize()
    work["value"] = pd.to_numeric(work[value_col], errors="coerce")
    work = work.dropna(subset=["date", "value"])
    work = work[work["date"] <= pd.Timestamp(as_of)]
    work = work[work["value"] > 0]
    if work.empty:
        return None
    row = work.sort_values("date").iloc[-1]
    value_date = pd.Timestamp(row["date"]).date().isoformat()
    mkt_cap = float(row["value"]) * MARKET_CAP_YI_TO_UNITS
    period = (meta or {}).get("period") or ""
    source = (
        f"akshare.{fn_name} 总市值 on {value_date} "
        f"(quoted in 亿; converted × {MARKET_CAP_YI_TO_UNITS:g} to listing-currency units"
        f"{', period=' + period if period else ''})"
    )
    return mkt_cap, value_date, source


def _latest_hk_size(parsed: ParsedTicker) -> dict[str, Any]:
    import akshare as ak

    def _call() -> pd.DataFrame:
        return ak.stock_hk_financial_indicator_em(symbol=parsed.symbol)

    df = _retry(_call, label=f"HK financial indicator {parsed.canonical_id}")
    if df is None or df.empty:
        raise FetchError("Empty HK financial indicator snapshot.")
    row = df.iloc[0]
    out: dict[str, Any] = {
        "as_of": f"latest available (fetched {date.today().isoformat()})",
    }
    if "已发行股本(股)" in df.columns and pd.notna(row["已发行股本(股)"]):
        out["shares"] = float(row["已发行股本(股)"])
        out["shares_source"] = "akshare.stock_hk_financial_indicator_em 已发行股本(股) (latest snapshot)"
    if "总市值(港元)" in df.columns and pd.notna(row["总市值(港元)"]):
        out["mkt_cap"] = float(row["总市值(港元)"])
        out["mkt_cap_source"] = "akshare.stock_hk_financial_indicator_em 总市值(港元) (latest snapshot)"
    return out




def _latest_yfinance_size(parsed: ParsedTicker) -> dict[str, Any]:
    """Latest shares / market cap from yfinance. Must be labeled non-historical."""
    import yfinance as yf

    ticker = yf.Ticker(parsed.yfinance_symbol)
    info = {}
    try:
        info = ticker.fast_info or {}
    except Exception:
        info = {}
    try:
        slow = ticker.info or {}
    except Exception:
        slow = {}

    def _get(*keys):
        for key in keys:
            if isinstance(info, dict) and info.get(key):
                return info.get(key)
            if hasattr(info, key):
                val = getattr(info, key, None)
                if val:
                    return val
            if slow.get(key):
                return slow.get(key)
        return None

    out: dict[str, Any] = {"as_of": f"latest available (fetched {date.today().isoformat()})"}
    shares = _get("shares", "sharesOutstanding")
    cap = _get("market_cap", "marketCap")
    if shares:
        out["shares"] = float(shares)
        out["shares_source"] = f"yfinance {parsed.yfinance_symbol} sharesOutstanding (latest snapshot)"
    if cap:
        out["mkt_cap"] = float(cap)
        out["mkt_cap_source"] = f"yfinance {parsed.yfinance_symbol} marketCap (latest snapshot)"
    return out

def pick_vol_history(bundle: HistoryBundle, as_of_used: date, window: int) -> tuple[pd.DataFrame, str, list[str]]:
    """Use qfq if the required window is all-positive; otherwise unadjusted close history."""
    notes: list[str] = []
    need = window + 1
    vol = bundle.vol_history.copy()
    vol["date"] = pd.to_datetime(vol["date"]).dt.normalize()
    vol = vol[vol["date"] <= pd.Timestamp(as_of_used)].sort_values("date")
    tail = vol.tail(need)
    if len(tail) >= need and (pd.to_numeric(tail["close"], errors="coerce") > 0).all():
        return bundle.vol_history, bundle.vol_adjust or "qfq", notes
    notes.append(
        f"Volatility window on {as_of_used} is not fully valid on the {bundle.vol_adjust} series; "
        "using unadjusted closes for volatility."
    )
    return bundle.close_history, "unadjusted", notes
