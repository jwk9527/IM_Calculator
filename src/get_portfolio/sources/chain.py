"""Try sources in order, cache each vendor separately, and record the one that was used."""

from __future__ import annotations

from datetime import date

from get_portfolio.cache import get_or_fetch_frame, save_frame
from get_portfolio.sources.akshare_hist import AkshareHistoryAdapter
from get_portfolio.sources.base import (
    HistoryError,
    HistoryResult,
    ensure_share_volume,
    history_is_sufficient,
    normalize_ohlcv,
)
from get_portfolio.sources.eastmoney_hist import EastMoneyHistoryAdapter
from get_portfolio.sources.nasdaq_hist import NasdaqHistoryAdapter
from get_portfolio.sources.stooq_hist import StooqHistoryAdapter
from get_portfolio.sources.tencent_hist import TencentHistoryAdapter
from get_portfolio.sources.yfinance_hist import YFinanceHistoryAdapter
from get_portfolio.tickers import ParsedTicker

# AkShare first (especially A-shares). US/HK then yfinance, then stooq.
# AkShare first. Then sources that work when Sina/Yahoo fail (East Money numbered
# hosts, Nasdaq official US quotes, Tencent HK kline, then Stooq / yfinance).
SOURCE_ORDER = {
    "CN": ["akshare", "eastmoney", "yfinance"],
    "US": ["akshare", "eastmoney", "nasdaq", "stooq", "yfinance"],
    "HK": ["akshare", "eastmoney", "tencent", "stooq", "yfinance"],
}

ADAPTERS = {
    "akshare": AkshareHistoryAdapter,
    "eastmoney": EastMoneyHistoryAdapter,
    "nasdaq": NasdaqHistoryAdapter,
    "tencent": TencentHistoryAdapter,
    "yfinance": YFinanceHistoryAdapter,
    "stooq": StooqHistoryAdapter,
}


def _result_from_frame(frame, meta, extra_notes=None) -> HistoryResult:
    source = (meta or {}).get("source") or frame.attrs.get("source") or "unknown"
    adjust_used = (meta or {}).get("adjust") or frame.attrs.get("adjust") or "unadjusted"
    notes: list[str] = []
    raw_notes = (meta or {}).get("source_notes") or frame.attrs.get("source_notes")
    if raw_notes:
        notes.extend([n for n in str(raw_notes).split(" | ") if n])
    if extra_notes:
        notes.extend(extra_notes)
    frame2 = normalize_ohlcv(frame)
    # Re-run volume normalization on cached frames (older caches may lack a volume column).
    market = (meta or {}).get("market")
    frame2, vol_notes = ensure_share_volume(frame2, market=market, source=str(source))
    notes = list(notes) + [n for n in vol_notes if n not in notes]
    return HistoryResult(
        frame=frame2,
        source=str(source),
        adjust=str(adjust_used),
        notes=notes,
    )


def _persist(cache_key: str, result: HistoryResult, *, market: str | None = None) -> None:
    frame = normalize_ohlcv(result.frame)
    fetched_through = frame["date"].max().date().isoformat()
    save_frame(
        "hist",
        cache_key,
        frame,
        {
            "fetched_through": fetched_through,
            "source": result.source,
            "adjust": result.adjust,
            "source_notes": " | ".join(result.notes),
            "market": market,
        },
    )


def _live_fetch(name: str, parsed: ParsedTicker, as_of: date, adjust: str) -> HistoryResult:
    adapter = ADAPTERS[name]()
    result = adapter.fetch(parsed, as_of, adjust=adjust)
    result.frame = normalize_ohlcv(result.frame)
    result.frame, vol_notes = ensure_share_volume(
        result.frame, market=parsed.market, source=result.source
    )
    result.notes = list(result.notes) + [n for n in vol_notes if n not in result.notes]
    return result


def fetch_price_history(
    parsed: ParsedTicker,
    as_of: date,
    *,
    adjust: str,
    force: bool = False,
    min_trading_days: int | None = None,
) -> HistoryResult:
    """Return a sufficient history series, trying adapters in SOURCE_ORDER.

    Each vendor is cached under its own key so sources are never mixed in one file.
    Insufficient cached or live series (empty, no as-of bar, too short) cause a fallback.
    The returned ``source`` string is what the UI and CLI must display.
    """
    adj_key = adjust or "raw"
    order = SOURCE_ORDER.get(parsed.market, ["akshare", "eastmoney", "nasdaq", "tencent", "stooq", "yfinance"])
    errors: list[str] = []

    for name in order:
        cache_key = f"{name}_{parsed.market}_{parsed.symbol}_{adj_key}"
        try:
            if not force:
                # Load cache only (do not fetch yet) by a no-op if present.
                from get_portfolio.cache import load_frame

                cached, meta = load_frame("hist", cache_key)
                if cached is not None:
                    ok, reason = history_is_sufficient(
                        cached, as_of, min_trading_days=min_trading_days
                    )
                    fetched_through = (meta or {}).get("fetched_through")
                    stale = bool(
                        fetched_through and fetched_through < as_of.isoformat()
                    )
                    if ok and not stale:
                        result = _result_from_frame(
                            cached,
                            meta,
                            extra_notes=[
                                f"history served from {name} cache "
                                f"(fetched_through={fetched_through})"
                            ],
                        )
                        return result
                    if not ok:
                        errors.append(f"{name} cache insufficient: {reason}")
                    elif stale:
                        errors.append(
                            f"{name} cache fetched_through={fetched_through} is before as-of {as_of}"
                        )

            result = _live_fetch(name, parsed, as_of, adjust)
            ok, reason = history_is_sufficient(
                result.frame, as_of, min_trading_days=min_trading_days
            )
            if ok:
                _persist(cache_key, result, market=parsed.market)
                return result
            errors.append(f"{name} live insufficient: {reason}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
            continue

    raise HistoryError(
        f"No sufficient history for {parsed.canonical_id} as-of {as_of}. "
        + " | ".join(errors)
    )


__all__ = ["fetch_price_history", "history_is_sufficient", "SOURCE_ORDER"]
