"""Shared types and helpers for price-history adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

import pandas as pd

from get_portfolio.config import HISTORY_LOOKBACK_TRADING_DAYS, VOL_WINDOW_LONG
from get_portfolio.tickers import ParsedTicker


class HistoryError(RuntimeError):
    pass


@dataclass
class HistoryResult:
    frame: pd.DataFrame
    source: str  # stable label shown in the UI / CLI, e.g. akshare.stock_us_hist_sina
    adjust: str  # unadjusted / qfq / stooq-default
    notes: list[str] = field(default_factory=list)


class HistoryAdapter(Protocol):
    name: str

    def fetch(
        self,
        parsed: ParsedTicker,
        as_of: date,
        *,
        adjust: str,
    ) -> HistoryResult:
        ...


def normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        raise HistoryError("History is empty.")
    work = df.copy()
    mapping = {
        "date": "date",
        "日期": "date",
        "datetime": "date",
        "open": "open",
        "开盘": "open",
        "high": "high",
        "最高": "high",
        "low": "low",
        "最低": "low",
        "close": "close",
        "收盘": "close",
        "adj close": "adj_close",
        "adjclose": "adj_close",
        "volume": "volume",
        "vol": "volume",
        "volumn": "volume",
        "成交量": "volume",
        "成交量(股)": "volume",
        "成交量（股）": "volume",
        "成交量(手)": "volume",
        "成交量（手）": "volume",
        "amount": "amount",
        "成交额": "amount",
        "outstanding_share": "outstanding_share",
        "turnover": "turnover",
    }
    rename = {}
    for col in work.columns:
        key = str(col).strip().lower()
        if key in mapping:
            rename[col] = mapping[key]
    work = work.rename(columns=rename)
    if "date" not in work.columns or "close" not in work.columns:
        raise HistoryError(f"History missing date/close columns: {list(df.columns)}")
    work["date"] = pd.to_datetime(work["date"], errors="coerce").dt.normalize()
    work = work.dropna(subset=["date"])
    for col in ("open", "high", "low", "close", "adj_close", "volume", "amount", "outstanding_share"):
        if col in work.columns:
            work[col] = pd.to_numeric(work[col], errors="coerce")
    work = work.sort_values("date").drop_duplicates(subset=["date"], keep="last")
    return work.reset_index(drop=True)


def history_is_sufficient(
    frame: pd.DataFrame,
    as_of: date,
    *,
    min_trading_days: int | None = None,
) -> tuple[bool, str]:
    """A series is usable if it has a close on/before as-of and enough lookback bars."""
    need = min_trading_days or (VOL_WINDOW_LONG + 1)
    if frame is None or frame.empty or "date" not in frame.columns:
        return False, "empty history"
    work = frame.copy()
    work["date"] = pd.to_datetime(work["date"], errors="coerce").dt.normalize()
    work = work.dropna(subset=["date"])
    work = work[work["date"] <= pd.Timestamp(as_of)]
    if work.empty:
        return False, f"no bars on or before {as_of}"
    if "close" not in work.columns or pd.isna(work.iloc[-1]["close"]):
        return False, "close missing on used as-of"
    if len(work) < need:
        return False, f"only {len(work)} bars on or before {as_of}, need {need}"
    return True, "ok"


def lookback_start(as_of: date) -> date:
    from datetime import timedelta
    from get_portfolio.config import HISTORY_CALENDAR_BUFFER_DAYS

    days = HISTORY_LOOKBACK_TRADING_DAYS * 2 + HISTORY_CALENDAR_BUFFER_DAYS
    return as_of - timedelta(days=days)


VOLUME_ALIASES = (
    "volume",
    "vol",
    "Volume",
    "VOLUME",
    "share_volume",
    "成交量",
    "成交量(股)",
    "成交量（股）",
    "成交量(手)",
    "成交量（手）",
    "volumn",  # common typo in some feeds
)

AMOUNT_ALIASES = ("amount", "成交额", "Amount", "turnover_amount", "amt")


def find_column(df: pd.DataFrame, aliases: tuple[str, ...]) -> str | None:
    if df is None or df.empty:
        return None
    cols = {str(c).strip(): c for c in df.columns}
    lower = {str(c).strip().lower(): c for c in df.columns}
    for name in aliases:
        if name in cols:
            return cols[name]
        if name.lower() in lower:
            return lower[name.lower()]
    return None


def _typical_price(row) -> float | None:
    parts = []
    for key in ("high", "low", "close", "最高", "最低", "收盘"):
        if key in row and pd.notna(row[key]) and float(row[key]) > 0:
            parts.append(float(row[key]))
    if not parts:
        return None
    return sum(parts) / len(parts)


def ensure_share_volume(
    df: pd.DataFrame,
    *,
    market: str | None = None,
    source: str = "",
) -> tuple[pd.DataFrame, list[str]]:
    """Make sure a ``volume`` column exists and is in *shares*.

    - Accepts common aliases (volume / 成交量 / 成交量(手) / …).
    - If amount and price imply the series is in 手 (lots of 100), multiply by 100.
    - If volume is missing but amount and price exist, infer volume ≈ amount / price
      and label it. Never silently leave volume absent when another field can supply it.
    """
    notes: list[str] = []
    if df is None or df.empty:
        return df, notes
    work = df.copy()
    vol_col = find_column(work, VOLUME_ALIASES)
    amt_col = find_column(work, AMOUNT_ALIASES)
    close_col = find_column(work, ("close", "收盘", "Close"))

    if vol_col is None and amt_col is not None and close_col is not None:
        amt = pd.to_numeric(work[amt_col], errors="coerce")
        price = pd.to_numeric(work[close_col], errors="coerce")
        inferred = amt / price.replace(0, pd.NA)
        work["volume"] = inferred
        vol_col = "volume"
        notes.append(
            f"{source or 'history'}: volume was missing; inferred as amount/close "
            f"(columns {amt_col}/{close_col}). Treat ADV as approximate."
        )
    elif vol_col is None:
        work["volume"] = pd.NA
        notes.append(
            f"{source or 'history'}: no volume column among {list(work.columns)}; "
            "ADV cannot be computed unless amount and close are present."
        )
        return work, notes
    elif vol_col != "volume":
        work["volume"] = pd.to_numeric(work[vol_col], errors="coerce")
        notes.append(f"{source or 'history'}: mapped volume from column {vol_col!r}.")
    else:
        work["volume"] = pd.to_numeric(work["volume"], errors="coerce")

    # Detect 手 (lots of 100) vs shares using amount ≈ volume × price.
    if amt_col is not None and close_col is not None:
        vol = pd.to_numeric(work["volume"], errors="coerce")
        amt = pd.to_numeric(work[amt_col], errors="coerce")
        price = pd.to_numeric(work[close_col], errors="coerce")
        mask = vol.notna() & amt.notna() & price.notna() & (vol > 0) & (price > 0) & (amt > 0)
        if int(mask.sum()) >= 5:
            ratio_shares = (amt[mask] / (vol[mask] * price[mask])).median()
            ratio_lots = (amt[mask] / (vol[mask] * 100.0 * price[mask])).median()
            # If treating the series as shares is badly off but lots-of-100 is near 1, convert.
            if (abs(ratio_lots - 1.0) < 0.35) and (abs(ratio_shares - 1.0) > 0.5):
                work["volume"] = vol * 100.0
                notes.append(
                    f"{source or 'history'}: volume looks like A-share lots (手); "
                    f"converted ×100 to shares (median amount/(vol×price)={ratio_shares:.3g}, "
                    f"amount/(vol×100×price)={ratio_lots:.3g})."
                )
            elif market == "CN" and "eastmoney" in (source or "").lower() and abs(ratio_lots - 1.0) < 0.35:
                # EM A-share 成交量 is documented as 手; convert even if the shares ratio
                # is inconclusive, as long as the lots ratio is close to 1.
                work["volume"] = vol * 100.0
                notes.append(
                    f"{source or 'history'}: East Money A-share 成交量 treated as 手 and converted ×100 to shares."
                )

    # Column names in 成交量(手) without amount still need conversion for EM A-shares.
    if vol_col and "手" in str(vol_col) and (work["volume"] > 0).any():
        # If we didn't already convert, ×100 once.
        already = any("converted ×100" in n or "lots (手)" in n for n in notes)
        if not already:
            work["volume"] = pd.to_numeric(work["volume"], errors="coerce") * 100.0
            notes.append(f"{source or 'history'}: column {vol_col} is in 手; converted ×100 to shares.")

    work["volume_unit"] = "shares"
    return work, notes
