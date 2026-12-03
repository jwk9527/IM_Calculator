"""Command-line entry: fetch + print portfolio metrics without Streamlit."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from get_portfolio.engine import build_portfolio
from get_portfolio.models import PositionInput
from rule_match.excel_export import write_excel
from rule_match.method_1_gs_1806 import apply_method_1_gs_1806
from rule_match.snapshot import save_snapshot


def _parse_as_of(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


def load_book(path: Path) -> list[PositionInput]:
    df = pd.read_csv(path)
    required = {"ticker", "quantity", "side"}
    missing = required - {c.lower() for c in df.columns}
    # allow original case
    cols = {c.lower(): c for c in df.columns}
    if missing:
        raise SystemExit(f"Book CSV must include columns {sorted(required)}; missing {sorted(missing)}")
    rows: list[PositionInput] = []
    for i, rec in df.iterrows():
        market = rec[cols["market"]] if "market" in cols else None
        rows.append(
            PositionInput(
                ticker=str(rec[cols["ticker"]]),
                quantity=rec[cols["quantity"]],
                side=str(rec[cols["side"]]),
                market=None if market is None or (isinstance(market, float) and pd.isna(market)) else str(market),
                lot_id=f"L{i+1}",
            )
        )
    return rows


def _fmt(value, digits=6):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value)


def print_result(result, *, json_mode: bool = False) -> None:
    if json_mode:
        json.dump(result.to_dict(), sys.stdout, ensure_ascii=False, indent=2, default=str)
        sys.stdout.write("\n")
        return

    print(f"Requested as-of: {result.requested_as_of.isoformat()}")
    print(f"Currencies in book: {', '.join(result.currencies) or '(none)'}")
    print(f"Mixed currency: {result.mixed_currency}")
    print(result.cross_currency_note)
    print()

    print("=== Lots ===")
    lot_cols = [
        "lot_id", "input_ticker", "canonical_id", "exchange_region", "trading_currency",
        "side", "quantity", "used_as_of", "close", "signed_mv",
        "price_source", "vol_source", "status", "error",
    ]
    lots = pd.DataFrame([x.to_dict() for x in result.lots])
    if not lots.empty:
        show = lots[[c for c in lot_cols if c in lots.columns]]
        pd.set_option("display.max_columns", 30)
        pd.set_option("display.width", 200)
        pd.set_option("display.max_colwidth", 90)
        print(show.to_string(index=False))
    print()

    print("=== Underlyings (netted lots) ===")
    u_cols = [
        "canonical_id", "exchange_region", "trading_currency", "net_signed_shares",
        "abs_net_shares", "used_as_of", "close", "signed_mv",
        "adv20", "adv60", "adv20_error", "adv60_error", "vol20", "vol60",
        "s_lq_days20", "s_lq_days60", "s_ownership",
        "shares_outstanding", "shares_outstanding_as_of", "shares_outstanding_is_historical",
        "shares_outstanding_source",
        "mkt_cap", "mkt_cap_currency", "mkt_cap_as_of", "mkt_cap_is_historical",
        "mkt_cap_source", "mkt_cap_error",
        "price_source", "vol_source", "status",
    ]
    und = pd.DataFrame([x.to_dict() for x in result.underlyings])
    if not und.empty:
        print(und[[c for c in u_cols if c in und.columns]].to_string(index=False))
    print()

    print("=== Portfolio metrics by trading currency (no FX conversion) ===")
    for ccy, book in result.by_currency.items():
        print(f"\n-- {ccy} --")
        print(f"  n_underlyings          : {book.n_underlyings}")
        print(f"  LMV                    : {_fmt(book.lmv, 8)}")
        print(f"  SMV                    : {_fmt(book.smv, 8)}")
        print(f"  GMV                    : {_fmt(book.gmv, 8)}")
        print(f"  NMV                    : {_fmt(book.nmv, 8)}")
        print(f"  P_LS_weighted_mkt_cap  : {_fmt(book.p_ls_weighted_mkt_cap, 8)}")
        print(f"  P_LS_weighted_vol      : {_fmt(book.p_ls_weighted_vol, 6)}  (headline = 60d)")
        print(f"  P_LS_weighted_vol_20   : {_fmt(book.p_ls_weighted_vol_20, 6)}")
        print(f"  P_LS_weighted_vol_60   : {_fmt(book.p_ls_weighted_vol_60, 6)}")
        print(f"  P_neutrality           : {_fmt(book.p_neutrality, 6)}")
        for note in book.notes:
            print(f"  note: {note}")

    print("\n=== Parameters ===")
    params = result.parameters
    for key in (
        "adv20_window_trading_days",
        "adv60_window_trading_days",
        "vol20_window_trading_days",
        "vol60_window_trading_days",
        "annualization_factor",
        "vol_stdev_ddof",
        "adv_definition",
        "vol_definition",
        "as_of_rule",
        "aggregation_rule",
        "currency_rule",
        "cross_currency_aggregation",
    ):
        if key in params:
            print(f"  {key}: {params[key]}")
    print("  formulas:")
    for name, text in (params.get("formulas") or {}).items():
        print(f"    {name}: {text}")


def print_m1(m1) -> None:
    print("=== Method_1_GS_1806 — per name ===")
    cols = [
        "canonical_id", "market_label", "market_class", "trading_currency",
        "residual_side", "abs_net_shares", "used_as_of", "close", "market_value",
        "adv60", "l_days", "s_lq_days60", "mdr_rate", "mdr_amount",
        "lr_lt_1", "lr_lt_5", "lr_lt_10", "lr_lt_30", "lr_gt_30", "lr_ttl",
        "im", "im_pct_of_mv", "status", "error",
    ]
    df = pd.DataFrame([x.to_dict() for x in m1.names])
    if not df.empty:
        rename = {
            "l_days": "L_days", "s_lq_days60": "S_Lq_Days60",
            "market_value": "Market_Value", "mdr_rate": "MDR_rate",
            "mdr_amount": "MDR_amount", "lr_lt_1": "LR_<1", "lr_lt_5": "LR_<5",
            "lr_lt_10": "LR_<10", "lr_lt_30": "LR_<30", "lr_gt_30": "LR_>30",
            "lr_ttl": "LR_ttl", "im": "Default_Margin_Req",
        }
        show = df[[c for c in cols if c in df.columns]].rename(columns=rename)
        print(show.to_string(index=False))
    print()
    print("=== Method_1_GS_1806 — IM by trading currency (no FX) ===")
    print(m1.cross_currency_note)
    for ccy, tot in m1.by_currency.items():
        print(f"\n-- {ccy} --")
        print(f"  n_names                : {tot.n_names}  (ok={tot.n_ok}, error={tot.n_error})")
        print(f"  Market_Value total     : {_fmt(tot.market_value_total, 8)}")
        print(f"  MDR total              : {_fmt(tot.mdr_total, 8)}")
        print(f"  LR_ttl total           : {_fmt(tot.lr_ttl_total, 8)}")
        print(f"  Default_Margin_Req     : {_fmt(tot.im_total, 8)}")
        for note in tot.notes:
            print(f"  note: {note}")
    print()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fetch equity book data, save a replayable snapshot, and apply Method_1_GS_1806."
    )
    parser.add_argument("--as-of", required=True, help="Valuation date YYYY-MM-DD")
    parser.add_argument("--book", required=True, help="CSV with ticker, market, quantity, side")
    parser.add_argument("--force-refresh", action="store_true", help="Ignore on-disk history cache")
    parser.add_argument("--json", action="store_true", help="Print a JSON payload (step-1 + M1)")
    parser.add_argument(
        "--excel",
        help="Write the Excel workbook (step-1 metrics + M1 breakdown) to this path",
    )
    parser.add_argument(
        "--snapshot-dir",
        help="Directory for the replayable snapshot (JSON + Excel). "
             "Default: data/outputs/<timestamp>_asof_<date>/",
    )
    parser.add_argument(
        "--no-snapshot",
        action="store_true",
        help="Do not write a snapshot folder (Excel is still written if --excel is set)",
    )
    parser.add_argument(
        "--no-m1",
        action="store_true",
        help="Skip Method_1_GS_1806 (step-1 only)",
    )
    args = parser.parse_args(argv)

    as_of = _parse_as_of(args.as_of)
    positions = load_book(Path(args.book))

    def progress(msg: str) -> None:
        if not args.json:
            print(msg, file=sys.stderr)

    result = build_portfolio(
        positions, as_of, force_refresh=args.force_refresh, progress=progress
    )
    m1 = None if args.no_m1 else apply_method_1_gs_1806(result)
    if args.json:
        payload = result.to_dict()
        if m1 is not None:
            payload["method_1_gs_1806"] = m1.to_dict()
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=2, default=str)
        sys.stdout.write("\n")
    else:
        print_result(result, json_mode=False)
        if m1 is not None:
            print_m1(m1)

    snapshot_dir = None
    if not args.no_snapshot:
        snapshot_dir = save_snapshot(result, m1, directory=args.snapshot_dir)
        if not args.json:
            print(f"Snapshot written to {snapshot_dir}")
    if args.excel:
        write_excel(args.excel, result, m1)
        if not args.json:
            print(f"Excel written to {args.excel}")

    n_err = sum(1 for x in result.lots if x.status == "error")
    return 1 if n_err and n_err == len(result.lots) else 0


if __name__ == "__main__":
    raise SystemExit(main())
