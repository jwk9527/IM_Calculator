"""Orchestrate parse → fetch → per-name metrics → net-by-underlying → per-currency portfolio metrics."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Callable, Iterable

from get_portfolio.config import (
    ADV_WINDOW_LONG,
    ADV_WINDOW_SHORT,
    VOL_WINDOW_LONG,
    VOL_WINDOW_SHORT,
)
from get_portfolio.fetch import FetchError, fetch_history, fetch_size, pick_vol_history
from get_portfolio.metrics import (
    annualized_log_vol,
    average_daily_share_volume,
    close_on,
    liquidity_days,
    metrics_for_currency_book,
    ownership_ratio,
    parameters_used,
    signed_market_value,
    used_as_of,
)
from get_portfolio.models import (
    CurrencyBookMetrics,
    NameMetrics,
    PortfolioResult,
    PositionInput,
    UnderlyingMetrics,
)
from get_portfolio.tickers import ParsedTicker, parse_ticker

CROSS_CURRENCY_NOTE = (
    "A cross-currency portfolio total is not computed because the contract / reporting "
    "currency is not assumed. Market values stay in each listing's trading currency; "
    "P_LS_weighted_mkt_cap, P_LS_weighted_vol, P_neutrality, LMV, SMV, GMV and NMV "
    "are reported per trading currency only."
)

ProgressFn = Callable[[str], None]


def build_portfolio(
    positions: Iterable[PositionInput],
    as_of: date,
    *,
    force_refresh: bool = False,
    progress: ProgressFn | None = None,
) -> PortfolioResult:
    lots = list(positions)
    parsed_by_lot: list[tuple[PositionInput, ParsedTicker | None, str | None]] = []
    for i, lot in enumerate(lots, start=1):
        lot.lot_id = lot.lot_id or f"L{i}"
        try:
            parsed_by_lot.append((lot, parse_ticker(lot.ticker, lot.market), None))
        except Exception as exc:  # noqa: BLE001
            parsed_by_lot.append((lot, None, str(exc)))

    # Fetch once per underlying.
    unique: dict[str, ParsedTicker] = {}
    for lot, parsed, err in parsed_by_lot:
        if parsed is not None:
            unique[parsed.canonical_id] = parsed

    fetched: dict[str, dict] = {}
    for canonical, parsed in unique.items():
        if progress:
            progress(f"Fetching {canonical} …")
        fetched[canonical] = _fetch_one(parsed, as_of, force_refresh=force_refresh)

    lot_rows: list[NameMetrics] = []
    for lot, parsed, err in parsed_by_lot:
        if err or parsed is None:
            lot_rows.append(
                NameMetrics(
                    lot_id=lot.lot_id or lot.ticker,
                    input_ticker=lot.ticker,
                    canonical_id=lot.ticker,
                    market=str(lot.market or ""),
                    exchange="",
                    exchange_region="",
                    trading_currency="",
                    side=lot.side,
                    quantity=lot.quantity,
                    signed_shares=lot.signed_shares,
                    requested_as_of=as_of,
                    status="error",
                    error=err or "Could not parse ticker.",
                )
            )
            continue
        payload = fetched[parsed.canonical_id]
        if payload.get("error"):
            lot_rows.append(
                _error_lot(lot, parsed, as_of, payload["error"], payload.get("notes") or [])
            )
            continue
        lot_rows.append(_lot_from_fetch(lot, parsed, as_of, payload))

    underlyings = _aggregate_underlyings(lot_rows)
    _apply_underlying_ratios(lot_rows, underlyings)

    by_currency: dict[str, CurrencyBookMetrics] = {}
    currencies = sorted(
        {u.trading_currency for u in underlyings if u.trading_currency and u.status == "ok"}
    )
    for ccy in currencies:
        rows = [u for u in underlyings if u.trading_currency == ccy]
        by_currency[ccy] = metrics_for_currency_book(rows, ccy)

    mixed = len(currencies) > 1
    note = CROSS_CURRENCY_NOTE if mixed else (
        "All successful names share one listing trading currency; portfolio metrics "
        "are shown in that currency. No contract currency is assumed and no FX conversion is applied."
        if currencies else
        "No successful names; portfolio metrics are unavailable."
    )

    params = parameters_used()
    params["requested_as_of"] = as_of.isoformat()
    params["listing_currency_only"] = True
    params["cross_currency_aggregation"] = "not computed (contract currency not assumed)"

    return PortfolioResult(
        requested_as_of=as_of,
        lots=lot_rows,
        underlyings=underlyings,
        by_currency=by_currency,
        mixed_currency=mixed,
        currencies=currencies,
        parameters=params,
        cross_currency_note=note,
    )


def _fetch_one(parsed: ParsedTicker, as_of: date, *, force_refresh: bool) -> dict:
    notes: list[str] = []
    try:
        bundle = fetch_history(parsed, as_of, force=force_refresh)
        notes.extend(bundle.notes)
        as_of_used_ts = used_as_of(bundle.close_history, as_of)
        if as_of_used_ts is None:
            raise FetchError(f"No trading days on or before {as_of} for {parsed.canonical_id}.")
        used = as_of_used_ts.date()
        close = close_on(bundle.close_history, used)
        adv20 = adv60 = vol20 = vol60 = None
        adv20_error = adv60_error = None
        metric_errors: list[str] = []
        adv_notes: list[str] = []
        try:
            adv20 = average_daily_share_volume(
                bundle.close_history, used, ADV_WINDOW_SHORT, notes=adv_notes
            )
        except Exception as exc:  # noqa: BLE001
            adv20_error = str(exc)
            metric_errors.append(f"ADV20: {exc}")
        try:
            adv60 = average_daily_share_volume(
                bundle.close_history, used, ADV_WINDOW_LONG, notes=adv_notes
            )
        except Exception as exc:  # noqa: BLE001
            adv60_error = str(exc)
            metric_errors.append(f"ADV60: {exc}")
        notes.extend(adv_notes)

        vol_hist, vol_adjust, vol_notes = pick_vol_history(bundle, used, VOL_WINDOW_LONG)
        notes.extend(vol_notes)
        try:
            vol20 = annualized_log_vol(vol_hist, used, VOL_WINDOW_SHORT)
        except Exception as exc:  # noqa: BLE001
            metric_errors.append(f"vol20: {exc}")
        try:
            vol60 = annualized_log_vol(vol_hist, used, VOL_WINDOW_LONG)
        except Exception as exc:  # noqa: BLE001
            metric_errors.append(f"vol60: {exc}")

        size = fetch_size(
            parsed, used, close, bundle.close_history, force=force_refresh
        )
        notes.extend(size.notes)
        notes.extend(metric_errors)
        return {
            "parsed": parsed,
            "used_as_of": used,
            "close": close,
            "adv20": adv20,
            "adv60": adv60,
            "adv20_error": adv20_error,
            "adv60_error": adv60_error,
            "vol20": vol20,
            "vol60": vol60,
            "vol_price_adjust": vol_adjust,
            "price_source": bundle.close_source,
            "vol_source": bundle.vol_source,
            "size": size,
            "hist_source": bundle.close_source,
            "notes": notes,
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc), "notes": notes}


def _error_lot(
    lot: PositionInput, parsed: ParsedTicker, as_of: date, error: str, notes: list[str]
) -> NameMetrics:
    return NameMetrics(
        lot_id=lot.lot_id or parsed.canonical_id,
        input_ticker=lot.ticker,
        canonical_id=parsed.canonical_id,
        market=parsed.market,
        exchange=parsed.exchange,
        exchange_region=parsed.exchange_region,
        trading_currency=parsed.trading_currency,
        side=lot.side,
        quantity=lot.quantity,
        signed_shares=lot.signed_shares,
        requested_as_of=as_of,
        status="error",
        error=error,
        notes=list(notes),
        hist_source=None,
    )


def _lot_from_fetch(
    lot: PositionInput, parsed: ParsedTicker, as_of: date, payload: dict
) -> NameMetrics:
    close = payload["close"]
    signed_mv = signed_market_value(lot.signed_shares, close)
    size = payload["size"]
    notes = list(payload.get("notes") or [])
    used = payload["used_as_of"]
    if used != as_of:
        notes.append(
            f"{parsed.canonical_id}: requested as-of {as_of} is not a trading day; "
            f"used previous close date {used}."
        )
    return NameMetrics(
        lot_id=lot.lot_id or parsed.canonical_id,
        input_ticker=lot.ticker,
        canonical_id=parsed.canonical_id,
        market=parsed.market,
        exchange=parsed.exchange,
        exchange_region=parsed.exchange_region,
        trading_currency=parsed.trading_currency,
        side=lot.side,
        quantity=lot.quantity,
        signed_shares=lot.signed_shares,
        requested_as_of=as_of,
        used_as_of=used,
        close=close,
        signed_mv=signed_mv,
        adv20=payload.get("adv20"),
        adv60=payload.get("adv60"),
        adv20_error=payload.get("adv20_error"),
        adv60_error=payload.get("adv60_error"),
        vol20=payload.get("vol20"),
        vol60=payload.get("vol60"),
        vol_price_adjust=payload.get("vol_price_adjust"),
        price_source=payload.get("price_source"),
        vol_source=payload.get("vol_source"),
        shares_outstanding=size.shares_outstanding,
        shares_outstanding_as_of=size.shares_outstanding_as_of,
        shares_outstanding_source=size.shares_outstanding_source,
        shares_outstanding_is_historical=size.shares_outstanding_is_historical,
        mkt_cap=size.mkt_cap,
        mkt_cap_currency=size.mkt_cap_currency,
        mkt_cap_as_of=size.mkt_cap_as_of,
        mkt_cap_source=size.mkt_cap_source,
        mkt_cap_is_historical=size.mkt_cap_is_historical,
        mkt_cap_error=size.mkt_cap_error,
        hist_source=payload.get("hist_source"),
        status="ok",
        notes=notes,
    )


def _aggregate_underlyings(lots: list[NameMetrics]) -> list[UnderlyingMetrics]:
    groups: dict[str, list[NameMetrics]] = defaultdict(list)
    for lot in lots:
        if lot.status != "ok":
            # Still surface a failed underlying if all lots fail.
            groups[lot.canonical_id].append(lot)
            continue
        groups[lot.canonical_id].append(lot)

    rows: list[UnderlyingMetrics] = []
    for canonical, group in groups.items():
        ok = [x for x in group if x.status == "ok"]
        if not ok:
            sample = group[0]
            rows.append(
                UnderlyingMetrics(
                    canonical_id=canonical,
                    market=sample.market,
                    exchange=sample.exchange,
                    exchange_region=sample.exchange_region,
                    trading_currency=sample.trading_currency,
                    net_signed_shares=sum(x.signed_shares for x in group),
                    abs_net_shares=abs(sum(x.signed_shares for x in group)),
                    used_as_of=None,
                    close=None,
                    signed_mv=None,
                    adv20=None,
                    adv60=None,
                    adv20_error=None,
                    adv60_error=None,
                    vol20=None,
                    vol60=None,
                    vol_price_adjust=None,
                    price_source=None,
                    vol_source=None,
                    s_lq_days20=None,
                    s_lq_days60=None,
                    s_ownership=None,
                    shares_outstanding=None,
                    shares_outstanding_as_of=None,
                    shares_outstanding_source=None,
                    shares_outstanding_is_historical=None,
                    mkt_cap=None,
                    mkt_cap_currency=None,
                    mkt_cap_as_of=None,
                    mkt_cap_source=None,
                    mkt_cap_is_historical=None,
                    mkt_cap_error=None,
                    lot_count=len(group),
                    notes=[],
                    status="error",
                    error="; ".join(x.error for x in group if x.error),
                )
            )
            continue
        sample = ok[0]
        net = sum(x.signed_shares for x in ok)
        abs_net = abs(net)
        signed_mv = signed_market_value(net, sample.close) if sample.close is not None else None
        notes = []
        if any(x.side == "long" for x in ok) and any(x.side == "short" for x in ok):
            notes.append(
                f"{canonical}: mixed long/short lots; liquidity and ownership use "
                f"|net signed shares| = {abs_net:g} (net qty = {net:g})."
            )
        s_lq20 = liquidity_days(abs_net, sample.adv20)
        s_lq60 = liquidity_days(abs_net, sample.adv60)
        s_own = ownership_ratio(abs_net, sample.shares_outstanding)
        rows.append(
            UnderlyingMetrics(
                canonical_id=canonical,
                market=sample.market,
                exchange=sample.exchange,
                exchange_region=sample.exchange_region,
                trading_currency=sample.trading_currency,
                net_signed_shares=net,
                abs_net_shares=abs_net,
                used_as_of=sample.used_as_of,
                close=sample.close,
                signed_mv=signed_mv,
                adv20=sample.adv20,
                adv60=sample.adv60,
                adv20_error=sample.adv20_error,
                adv60_error=sample.adv60_error,
                vol20=sample.vol20,
                vol60=sample.vol60,
                vol_price_adjust=sample.vol_price_adjust,
                price_source=sample.price_source,
                vol_source=sample.vol_source,
                s_lq_days20=s_lq20,
                s_lq_days60=s_lq60,
                s_ownership=s_own,
                shares_outstanding=sample.shares_outstanding,
                shares_outstanding_as_of=sample.shares_outstanding_as_of,
                shares_outstanding_source=sample.shares_outstanding_source,
                shares_outstanding_is_historical=sample.shares_outstanding_is_historical,
                mkt_cap=sample.mkt_cap,
                mkt_cap_currency=sample.mkt_cap_currency,
                mkt_cap_as_of=sample.mkt_cap_as_of,
                mkt_cap_source=sample.mkt_cap_source,
                mkt_cap_is_historical=sample.mkt_cap_is_historical,
                mkt_cap_error=sample.mkt_cap_error,
                lot_count=len(ok),
                notes=notes,
                status="ok",
            )
        )
    rows.sort(key=lambda r: (r.trading_currency, r.canonical_id))
    return rows


def _apply_underlying_ratios(lots: list[NameMetrics], underlyings: list[UnderlyingMetrics]) -> None:
    by_id = {u.canonical_id: u for u in underlyings}
    for lot in lots:
        u = by_id.get(lot.canonical_id)
        if u is None:
            continue
        lot.net_signed_shares = u.net_signed_shares
        lot.abs_net_shares = u.abs_net_shares
        lot.s_lq_days20 = u.s_lq_days20
        lot.s_lq_days60 = u.s_lq_days60
        lot.s_ownership = u.s_ownership
        if u.notes:
            for note in u.notes:
                if note not in lot.notes:
                    lot.notes.append(note)
