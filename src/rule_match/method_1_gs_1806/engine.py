"""Apply Method_1_GS_1806 to a step-1 PortfolioResult (in memory or loaded snapshot)."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

from get_portfolio.metrics import liquidity_days
from get_portfolio.models import PortfolioResult, UnderlyingMetrics
from rule_match.method_1_gs_1806.config import (
    CURRENCY_RULE,
    IM_DEFINITION,
    MARKET_RULES,
    METHOD_ID,
    SCHEDULES,
    LiquiditySchedule,
    MarketRule,
    parameters_used,
)
from rule_match.models import M1CurrencyTotal, M1NameResult, M1Result

CROSS_CURRENCY_NOTE = (
    "Method_1_GS_1806 does not convert currencies. Each name's IM is in its "
    "listing trading currency; same-currency contributions may be summed. "
    "A cross-currency portfolio IM is not computed."
)


def _layer_sqrt(abs_mv: float, l_days: float, rate: float, cap: float) -> float:
    """Abs(MV) × [rate × √max(min(L, cap)−1, 0) × (min(cap, L)−1) / L]."""
    width = min(l_days, cap) - 1.0
    # The M1 formula uses (min(cap, L)-1) even when L<1; that factor is then
    # multiplied by sqrt(max(...,0)) = 0. Use max(width, 0) so the product is
    # +0.0 rather than IEEE signed zero when L<1.
    pos = max(width, 0.0)
    return abs_mv * (rate * math.sqrt(pos) * pos / l_days)


def _layer_band(abs_mv: float, l_days: float, rate: float, lo: float, hi: float | None) -> float:
    """Abs(MV) × [rate × (min(L, hi) − min(L, lo)) / L]; hi=None uses L itself."""
    upper = l_days if hi is None else min(l_days, hi)
    span = upper - min(l_days, lo)
    return abs_mv * (rate * span / l_days)


def liquidity_layers(
    *,
    abs_mv: float,
    l_days: float,
    schedule: LiquiditySchedule,
) -> dict[str, float]:
    """Return named LR layers and LR_ttl. ``l_days`` must be > 0; caller handles 0/missing."""
    if l_days <= 0:
        # Flat or zero-day book: no liquidity add-on; avoid division by L.
        out = {
            schedule.lr_lt_1_name: 0.0,
            schedule.sqrt_layer.name: 0.0,
            schedule.mid_layer.name: 0.0,
            schedule.tail_layer.name: 0.0,
            schedule.total_name: 0.0,
        }
        return out
    lr_lt_1 = 0.0
    lr_sqrt = _layer_sqrt(abs_mv, l_days, schedule.sqrt_layer.rate, schedule.sqrt_layer.cap_days)
    lr_mid = _layer_band(
        abs_mv, l_days, schedule.mid_layer.rate, schedule.mid_layer.lo_days, schedule.mid_layer.hi_days
    )
    lr_tail = _layer_band(
        abs_mv, l_days, schedule.tail_layer.rate, schedule.tail_layer.lo_days, schedule.tail_layer.hi_days
    )
    return {
        schedule.lr_lt_1_name: lr_lt_1,
        schedule.sqrt_layer.name: lr_sqrt,
        schedule.mid_layer.name: lr_mid,
        schedule.tail_layer.name: lr_tail,
        schedule.total_name: lr_lt_1 + lr_sqrt + lr_mid + lr_tail,
    }


def residual_side(net_signed_shares: float) -> str:
    if net_signed_shares > 0:
        return "long"
    if net_signed_shares < 0:
        return "short"
    return "flat"


def mdr_rate_for(rule: MarketRule, side: str) -> float | None:
    if side == "long":
        return rule.long_mdr
    if side == "short":
        return rule.short_mdr
    return None


def compute_name_im(
    *,
    market: str,
    net_signed_shares: float,
    close: float | None,
    adv60: float | None,
    s_lq_days60: float | None = None,
    adv60_error: str | None = None,
    canonical_id: str = "",
    exchange_region: str = "",
    trading_currency: str = "",
    used_as_of=None,
) -> M1NameResult:
    """Compute one residual name's Default_Margin_Req from already-fetched inputs.

    This is the function the ABC Inc. unit test (and other rule tests) should call.
    It does not fetch market data.
    """
    notes: list[str] = []
    abs_q = abs(float(net_signed_shares))
    side = residual_side(net_signed_shares)
    rule = MARKET_RULES.get(market)
    empty = dict(
        canonical_id=canonical_id,
        market=market,
        exchange_region=exchange_region,
        trading_currency=trading_currency,
        residual_side=side,
        net_signed_shares=float(net_signed_shares),
        abs_net_shares=abs_q,
        used_as_of=used_as_of,
        close=close,
        market_value=None,
        adv60=adv60,
        l_days=None,
        s_lq_days60=s_lq_days60,
        market_class=rule.market_class if rule else None,
        market_label=rule.label if rule else None,
        mdr_rate=None,
        mdr_amount=None,
        lr_lt_1=None,
        lr_lt_5=None,
        lr_lt_10=None,
        lr_lt_30=None,
        lr_gt_30=None,
        lr_ttl=None,
        im=None,
        im_pct_of_mv=None,
    )

    if rule is None:
        err = (
            f"{canonical_id or market}: Method_1_GS_1806 has no MDR / market-class "
            f"mapping for market {market!r} (expected US, HK, or CN)."
        )
        return M1NameResult(**empty, status="error", error=err, notes=notes)

    if side == "flat":
        notes.append(f"{canonical_id or market}: residual quantity is 0 after netting; IM = 0.")
        return M1NameResult(
            **{
                **empty,
                "market_value": 0.0,
                "l_days": 0.0,
                "mdr_rate": None,
                "mdr_amount": 0.0,
                "lr_lt_1": 0.0,
                "lr_lt_5": 0.0 if rule.market_class == "NewMarket" else None,
                "lr_lt_10": 0.0 if rule.market_class == "CoreMarket" else None,
                "lr_lt_30": 0.0,
                "lr_gt_30": 0.0,
                "lr_ttl": 0.0,
                "im": 0.0,
                "im_pct_of_mv": None,
            },
            status="ok",
            error=None,
            notes=notes,
        )

    if close is None or not (close > 0):
        err = (
            f"{canonical_id or market}: no used-as-of unadjusted close, so Market_Value "
            "and IM cannot be computed."
        )
        return M1NameResult(**empty, status="error", error=err, notes=notes)

    market_value = abs_q * float(close)
    rate = mdr_rate_for(rule, side)
    mdr_amount = rate * market_value
    schedule = SCHEDULES[rule.market_class]

    # L_days: prefer the step-1 S_Lq_Days60 already computed from ADV60.
    l_days = s_lq_days60
    if l_days is None:
        l_days = liquidity_days(abs_q, adv60)
    if l_days is None:
        reason = adv60_error or "ADV60 is missing or not positive"
        err = (
            f"{canonical_id or market}: cannot compute L_days / LiquidityReq because {reason}. "
            "LR and IM are left empty (not silently set to 0)."
        )
        return M1NameResult(
            **{
                **empty,
                "market_value": market_value,
                "mdr_rate": rate,
                "mdr_amount": mdr_amount,
                "s_lq_days60": s_lq_days60,
            },
            status="error",
            error=err,
            notes=notes,
        )

    layers = liquidity_layers(abs_mv=market_value, l_days=float(l_days), schedule=schedule)
    lr_ttl = layers[schedule.total_name]
    im = mdr_amount + lr_ttl
    pct = (im / market_value) if market_value else None

    is_core = rule.market_class == "CoreMarket"
    return M1NameResult(
        canonical_id=canonical_id,
        market=market,
        exchange_region=exchange_region,
        trading_currency=trading_currency,
        residual_side=side,
        net_signed_shares=float(net_signed_shares),
        abs_net_shares=abs_q,
        used_as_of=used_as_of,
        close=float(close),
        market_value=market_value,
        adv60=adv60,
        l_days=float(l_days),
        s_lq_days60=s_lq_days60 if s_lq_days60 is not None else float(l_days),
        market_class=rule.market_class,
        market_label=rule.label,
        mdr_rate=rate,
        mdr_amount=mdr_amount,
        lr_lt_1=layers.get("LR_<1"),
        lr_lt_5=layers.get("LR_<5") if not is_core else None,
        lr_lt_10=layers.get("LR_<10") if is_core else None,
        lr_lt_30=layers.get("LR_<30"),
        lr_gt_30=layers.get("LR_>30"),
        lr_ttl=lr_ttl,
        im=im,
        im_pct_of_mv=pct,
        status="ok",
        error=None,
        notes=notes,
    )


def _from_underlying(u: UnderlyingMetrics) -> M1NameResult:
    if u.status != "ok":
        return M1NameResult(
            canonical_id=u.canonical_id,
            market=u.market,
            exchange_region=u.exchange_region,
            trading_currency=u.trading_currency,
            residual_side=residual_side(u.net_signed_shares),
            net_signed_shares=u.net_signed_shares,
            abs_net_shares=u.abs_net_shares,
            used_as_of=u.used_as_of,
            close=u.close,
            market_value=None,
            adv60=u.adv60,
            l_days=None,
            s_lq_days60=u.s_lq_days60,
            market_class=MARKET_RULES[u.market].market_class if u.market in MARKET_RULES else None,
            market_label=MARKET_RULES[u.market].label if u.market in MARKET_RULES else None,
            mdr_rate=None,
            mdr_amount=None,
            lr_lt_1=None,
            lr_lt_5=None,
            lr_lt_10=None,
            lr_lt_30=None,
            lr_gt_30=None,
            lr_ttl=None,
            im=None,
            im_pct_of_mv=None,
            status="error",
            error=u.error or f"{u.canonical_id}: step-1 fetch failed; IM not computed.",
            notes=list(u.notes or []),
        )
    return compute_name_im(
        market=u.market,
        net_signed_shares=u.net_signed_shares,
        close=u.close,
        adv60=u.adv60,
        s_lq_days60=u.s_lq_days60,
        adv60_error=u.adv60_error,
        canonical_id=u.canonical_id,
        exchange_region=u.exchange_region,
        trading_currency=u.trading_currency,
        used_as_of=u.used_as_of,
    )


def _currency_totals(names: list[M1NameResult]) -> dict[str, M1CurrencyTotal]:
    by: dict[str, list[M1NameResult]] = {}
    for row in names:
        by.setdefault(row.trading_currency or "", []).append(row)
    out: dict[str, M1CurrencyTotal] = {}
    for ccy, rows in by.items():
        ok = [x for x in rows if x.status == "ok" and x.im is not None]
        err = [x for x in rows if x.status == "error"]
        notes: list[str] = []
        if err:
            notes.append(
                f"{ccy or '(no currency)'}: {len(err)} name(s) excluded from IM total "
                f"({', '.join(x.canonical_id for x in err)})."
            )
        def _sum(attr: str) -> float | None:
            vals = [getattr(x, attr) for x in ok if getattr(x, attr) is not None]
            return float(sum(vals)) if ok else (0.0 if not rows else None)

        out[ccy] = M1CurrencyTotal(
            trading_currency=ccy,
            n_names=len(rows),
            n_ok=len(ok),
            n_error=len(err),
            market_value_total=_sum("market_value") if ok else None,
            mdr_total=_sum("mdr_amount") if ok else None,
            lr_ttl_total=_sum("lr_ttl") if ok else None,
            im_total=_sum("im") if ok else None,
            notes=notes,
        )
    return dict(sorted(out.items(), key=lambda kv: kv[0]))


def apply_method_1_gs_1806(portfolio: PortfolioResult) -> M1Result:
    """Consume a step-1 PortfolioResult; do not re-fetch market data."""
    names = [_from_underlying(u) for u in portfolio.underlyings]
    names.sort(key=lambda r: (r.trading_currency, r.canonical_id))
    by_ccy = _currency_totals(names)
    currencies = [c for c in by_ccy if c]
    return M1Result(
        method_id=METHOD_ID,
        names=names,
        by_currency=by_ccy,
        mixed_currency=len(currencies) > 1,
        currencies=currencies,
        parameters=parameters_used(),
        cross_currency_note=CROSS_CURRENCY_NOTE,
    )


# Re-export for tests that tweak a result.
replace_name = replace
