"""Pure metric calculations. No I/O. No FX conversion."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable

import numpy as np
import pandas as pd

from get_portfolio.config import (
    ADV_MIN_VALID_DAYS_FLOOR,
    ADV_MIN_VALID_FRACTION,
    ADV_WINDOW_LONG,
    ADV_WINDOW_SHORT,
    ANNUALIZATION_FACTOR,
    VOL_STDEV_DDOF,
    VOL_WINDOW_LONG,
    VOL_WINDOW_SHORT,
)
from get_portfolio.sources.base import ensure_share_volume
from get_portfolio.models import CurrencyBookMetrics, UnderlyingMetrics


def _as_ts(d: date | datetime | pd.Timestamp) -> pd.Timestamp:
    return pd.Timestamp(d).normalize()


def used_as_of(history: pd.DataFrame, requested: date) -> pd.Timestamp | None:
    """Last trading day on or before the requested as-of date (no future bars)."""
    if history is None or history.empty or "date" not in history.columns:
        return None
    dates = pd.to_datetime(history["date"]).dt.normalize()
    eligible = dates[dates <= _as_ts(requested)]
    if eligible.empty:
        return None
    return eligible.max()


def slice_through(history: pd.DataFrame, as_of_used: date | pd.Timestamp) -> pd.DataFrame:
    work = history.copy()
    work["date"] = pd.to_datetime(work["date"]).dt.normalize()
    work = work[work["date"] <= _as_ts(as_of_used)].sort_values("date")
    work = work.drop_duplicates(subset=["date"], keep="last")
    return work.reset_index(drop=True)


def close_on(history: pd.DataFrame, as_of_used: date | pd.Timestamp) -> float:
    work = slice_through(history, as_of_used)
    if work.empty:
        raise ValueError("No bars on or before the as-of date.")
    value = work.iloc[-1]["close"]
    if pd.isna(value):
        raise ValueError("Close is missing on the used as-of date.")
    return float(value)


def _min_valid_days(window: int) -> int:
    return max(ADV_MIN_VALID_DAYS_FLOOR, int(np.ceil(ADV_MIN_VALID_FRACTION * window)))


def average_daily_share_volume(
    history: pd.DataFrame,
    as_of_used: date | pd.Timestamp,
    window: int,
    *,
    notes: list[str] | None = None,
) -> float:
    """Mean *share* volume over ``window`` trading days ending on used as-of (inclusive).

    Volume is resolved from common aliases (volume / 成交量 / 成交量(手) / …) and converted
    to shares when the series is in 手. Days with missing volume are skipped; at least
    max(10, ceil(0.8 * window)) valid days are required. If volume is absent but amount
    and close exist, volume is inferred as amount/close and labeled. A concrete error is
    raised when ADV still cannot be computed — callers should surface that error, not
    silently store None.
    """
    if window <= 0:
        raise ValueError("ADV window must be positive.")
    work = slice_through(history, as_of_used)
    work, vol_notes = ensure_share_volume(work, source="ADV")
    if notes is not None:
        notes.extend(vol_notes)
    if "volume" not in work.columns:
        raise ValueError(
            f"ADV cannot be computed: no volume (or 成交量) column in history "
            f"(columns={list(work.columns)})."
        )
    if len(work) < window:
        # Still try if we have enough *valid* volume days, but we need the last `window`
        # calendar-trading bars as the candidate window; short series fail clearly.
        raise ValueError(
            f"Need {window} trading days ending on {pd.Timestamp(as_of_used).date()} "
            f"to form the ADV window, but only {len(work)} bars are available."
        )
    vol = pd.to_numeric(work["volume"].iloc[-window:], errors="coerce")
    valid = vol.dropna()
    valid = valid[valid >= 0]
    need = _min_valid_days(window)
    skipped = int(len(vol) - len(valid))
    if len(valid) < need:
        raise ValueError(
            f"ADV{window} needs at least {need} valid share-volume days in the last {window} "
            f"sessions ending {pd.Timestamp(as_of_used).date()}, but only {len(valid)} are "
            f"usable ({skipped} missing/NaN). Volume column present: yes."
        )
    if skipped and notes is not None:
        notes.append(
            f"ADV{window}: skipped {skipped} session(s) with missing volume; "
            f"mean of {len(valid)} valid days."
        )
    return float(valid.mean())


def annualized_log_vol(
    history: pd.DataFrame,
    as_of_used: date | pd.Timestamp,
    window: int,
    *,
    annualization_factor: int = ANNUALIZATION_FACTOR,
    ddof: int = VOL_STDEV_DDOF,
) -> float:
    """Stdev of the last ``window`` log returns, times sqrt(annualization_factor).

    Requires ``window + 1`` closes ending on the used as-of date (the extra close
    is the start price of the first return). No future bars are used.
    """
    if window <= 1:
        raise ValueError("Volatility window must be greater than 1.")
    work = slice_through(history, as_of_used)
    need = window + 1
    if len(work) < need:
        raise ValueError(
            f"Need {need} closes ({window} log returns) ending on "
            f"{pd.Timestamp(as_of_used).date()}, but only {len(work)} bars are available."
        )
    closes = pd.to_numeric(work["close"].iloc[-need:], errors="coerce").astype(float)
    if closes.isna().any() or (closes <= 0).any():
        raise ValueError("Close prices in the vol window must be positive and complete.")
    log_rets = np.diff(np.log(closes.to_numpy()))
    if len(log_rets) != window:
        raise ValueError("Internal error: log-return window length mismatch.")
    stdev = float(np.std(log_rets, ddof=ddof))
    return stdev * float(np.sqrt(annualization_factor))


def liquidity_days(abs_net_shares: float, adv: float | None) -> float | None:
    if adv is None or adv <= 0 or abs_net_shares is None:
        return None
    return float(abs(abs_net_shares) / adv)


def ownership_ratio(abs_net_shares: float, shares_outstanding: float | None) -> float | None:
    if shares_outstanding is None or shares_outstanding <= 0 or abs_net_shares is None:
        return None
    return float(abs(abs_net_shares) / shares_outstanding)


def signed_market_value(signed_shares: float, close: float) -> float:
    return float(signed_shares) * float(close)


def p_ls_weighted_mkt_cap(
    signed_mvs: Iterable[float],
    mkt_caps: Iterable[float],
) -> float:
    """Σ((MktCap_i / Σ MktCap_j) × signed_MV_i). Caller must already aggregate by issuer."""
    mv = np.asarray(list(signed_mvs), dtype=float)
    cap = np.asarray(list(mkt_caps), dtype=float)
    if mv.size == 0 or cap.size == 0 or mv.size != cap.size:
        raise ValueError("signed_MV and MktCap must be non-empty and aligned.")
    if np.any(~np.isfinite(cap)) or np.any(cap <= 0):
        raise ValueError("Market caps used as weights must be positive and finite.")
    if np.any(~np.isfinite(mv)):
        raise ValueError("signed_MV contains non-finite values.")
    weights = cap / cap.sum()
    return float(np.dot(weights, mv))


def p_ls_weighted_vol(
    signed_mvs: Iterable[float],
    vols: Iterable[float],
) -> float:
    """Contract-MV absolute-value weighted average of individual annualized vols."""
    mv = np.asarray(list(signed_mvs), dtype=float)
    vol = np.asarray(list(vols), dtype=float)
    if mv.size == 0 or vol.size == 0 or mv.size != vol.size:
        raise ValueError("signed_MV and vol must be non-empty and aligned.")
    if np.any(~np.isfinite(vol)) or np.any(vol < 0):
        raise ValueError("Volatilities must be finite and non-negative.")
    weights = np.abs(mv)
    denom = float(weights.sum())
    if denom <= 0:
        raise ValueError("Sum of |signed_MV| is zero; cannot compute P_LS_weighted_vol.")
    return float(np.dot(weights, vol) / denom)


def p_neutrality(lmv: float, smv: float) -> float:
    """|(L − S) / (L + S)| = |NMV| / GMV, with S = absolute short market value (>= 0)."""
    if lmv < -1e-12 or smv < -1e-12:
        raise ValueError("LMV and SMV must be non-negative (SMV is abs short MV).")
    lmv = max(0.0, float(lmv))
    smv = max(0.0, float(smv))
    gmv = lmv + smv
    if gmv <= 0:
        raise ValueError("GMV is zero; P_neutrality is undefined.")
    return abs(lmv - smv) / gmv


def long_short_totals(signed_mvs: Iterable[float]) -> tuple[float, float, float, float]:
    """Return LMV, SMV (>=0), GMV, NMV in one currency."""
    lmv = 0.0
    smv = 0.0
    for value in signed_mvs:
        if value is None or not np.isfinite(value):
            continue
        if value >= 0:
            lmv += float(value)
        else:
            smv += -float(value)
    gmv = lmv + smv
    nmv = lmv - smv
    return lmv, smv, gmv, nmv


@dataclass
class FormulaText:
    s_lq_days20: str
    s_lq_days60: str
    s_ownership: str
    p_ls_weighted_mkt_cap: str
    p_ls_weighted_vol: str
    p_neutrality: str


FORMULAS = FormulaText(
    s_lq_days20="S_Lq_Days20 = |sum of signed shares of the underlying| / ADV20",
    s_lq_days60="S_Lq_Days60 = |sum of signed shares of the underlying| / ADV60",
    s_ownership="S_Ownership = |sum of signed shares of the underlying| / shares outstanding",
    p_ls_weighted_mkt_cap=(
        "P_LS_weighted_mkt_cap = Σ_i ((MktCap_i / Σ_j MktCap_j) × signed_MV_i), "
        "after aggregating lots by underlying so an issuer's market cap is not "
        "double-counted in the denominator. Computed only within one trading currency."
    ),
    p_ls_weighted_vol=(
        "P_LS_weighted_vol = Σ(|signed_MV_i| × vol_i) / Σ|signed_MV_i|; "
        "headline uses 60-day annualized vol; 20-day is also reported. "
        "Computed only within one trading currency."
    ),
    p_neutrality=(
        "P_neutrality = |(L − S) / (L + S)| = |NMV| / GMV, where L is the sum of long "
        "market values and S is the absolute short market value, in one trading currency."
    ),
)


def parameters_used() -> dict:
    return {
        "adv20_window_trading_days": ADV_WINDOW_SHORT,
        "adv60_window_trading_days": ADV_WINDOW_LONG,
        "vol20_window_trading_days": VOL_WINDOW_SHORT,
        "vol60_window_trading_days": VOL_WINDOW_LONG,
        "annualization_factor": ANNUALIZATION_FACTOR,
        "vol_stdev_ddof": VOL_STDEV_DDOF,
        "adv_definition": (
            "Average daily *share* volume over N trading days ending on or before "
            "the used as-of close (no future data). NaN volume days are skipped; "
            f"at least max({ADV_MIN_VALID_DAYS_FLOOR}, ceil({ADV_MIN_VALID_FRACTION}*N)) "
            "valid days are required. A-share 手 (lots) are converted ×100 to shares. "
            "If volume is missing, amount/close may be used as an inferred approximation."
        ),
        "vol_definition": (
            f"Sample stdev (ddof={VOL_STDEV_DDOF}) of the last N log returns "
            f"times sqrt({ANNUALIZATION_FACTOR})."
        ),
        "as_of_rule": (
            "If the requested as-of date is not a trading day for that listing, "
            "the previous trading day is used and displayed."
        ),
        "aggregation_rule": (
            "Lots of the same listing are netted (signed shares) before "
            "S_Lq_Days*, S_Ownership, and portfolio weights."
        ),
        "currency_rule": (
            "Market values stay in the listing's trading currency. No contract or "
            "reporting currency is assumed, and no FX conversion is applied to "
            "portfolio totals."
        ),
        "formulas": {
            "S_Lq_Days20": FORMULAS.s_lq_days20,
            "S_Lq_Days60": FORMULAS.s_lq_days60,
            "S_Ownership": FORMULAS.s_ownership,
            "P_LS_weighted_mkt_cap": FORMULAS.p_ls_weighted_mkt_cap,
            "P_LS_weighted_vol": FORMULAS.p_ls_weighted_vol,
            "P_neutrality": FORMULAS.p_neutrality,
        },
    }


def metrics_for_currency_book(rows: list[UnderlyingMetrics], currency: str) -> CurrencyBookMetrics:
    """Build LMV/SMV/GMV/NMV and the three P_* metrics for one trading currency."""
    ok = [
        r
        for r in rows
        if r.status == "ok"
        and r.trading_currency == currency
        and r.signed_mv is not None
        and np.isfinite(r.signed_mv)
    ]
    notes: list[str] = []
    if not ok:
        return CurrencyBookMetrics(
            trading_currency=currency,
            n_underlyings=0,
            lmv=None,
            smv=None,
            gmv=None,
            nmv=None,
            p_ls_weighted_mkt_cap=None,
            p_ls_weighted_vol=None,
            p_ls_weighted_vol_20=None,
            p_ls_weighted_vol_60=None,
            p_neutrality=None,
            notes=["No successful underlyings in this currency."],
        )

    lmv, smv, gmv, nmv = long_short_totals(r.signed_mv for r in ok)
    try:
        neut = p_neutrality(lmv, smv)
    except ValueError as exc:
        neut = None
        notes.append(str(exc))

    cap_rows = [
        r
        for r in ok
        if r.mkt_cap is not None and np.isfinite(r.mkt_cap) and r.mkt_cap > 0
    ]
    excluded_cap = [r.canonical_id for r in ok if r not in cap_rows]
    weighted_cap = None
    if cap_rows:
        weighted_cap = p_ls_weighted_mkt_cap(
            [r.signed_mv for r in cap_rows],
            [r.mkt_cap for r in cap_rows],
        )
        if excluded_cap:
            notes.append(
                "P_LS_weighted_mkt_cap excludes names with missing/non-positive "
                f"market cap: {', '.join(excluded_cap)}."
            )
    else:
        notes.append("P_LS_weighted_mkt_cap is unavailable (no market caps in this currency).")

    def _wvol(attr: str) -> tuple[float | None, list[str]]:
        use = [
            r
            for r in ok
            if getattr(r, attr) is not None and np.isfinite(getattr(r, attr))
        ]
        missing = [r.canonical_id for r in ok if r not in use]
        if not use:
            return None, missing
        try:
            return p_ls_weighted_vol(
                [r.signed_mv for r in use],
                [getattr(r, attr) for r in use],
            ), missing
        except ValueError:
            return None, missing

    vol20, miss20 = _wvol("vol20")
    vol60, miss60 = _wvol("vol60")
    excluded_vol = sorted(set(miss60) | set(miss20))
    if miss60:
        notes.append(
            "P_LS_weighted_vol (60d) excludes names with missing vol: " + ", ".join(miss60) + "."
        )
    if miss20:
        notes.append(
            "P_LS_weighted_vol (20d) excludes names with missing vol: " + ", ".join(miss20) + "."
        )

    return CurrencyBookMetrics(
        trading_currency=currency,
        n_underlyings=len(ok),
        lmv=lmv,
        smv=smv,
        gmv=gmv,
        nmv=nmv,
        p_ls_weighted_mkt_cap=weighted_cap,
        p_ls_weighted_vol=vol60,
        p_ls_weighted_vol_20=vol20,
        p_ls_weighted_vol_60=vol60,
        p_neutrality=neut,
        excluded_from_weighted_mkt_cap=excluded_cap,
        excluded_from_weighted_vol=excluded_vol,
        notes=notes,
    )
