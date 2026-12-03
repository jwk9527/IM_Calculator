"""Excel workbook with step-1 metrics and Method_1_GS_1806 breakdown."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd

from get_portfolio.models import PortfolioResult
from rule_match.combined_req import SECTION_TITLE, build_combined_req, currency_rows, name_rows
from rule_match.models import M1Result

LOT_COLS = [
    "lot_id", "input_ticker", "canonical_id", "market", "exchange", "exchange_region",
    "trading_currency", "side", "quantity", "signed_shares",
    "requested_as_of", "used_as_of", "close", "signed_mv",
    "adv20", "adv60", "adv20_error", "adv60_error",
    "vol20", "vol60", "s_lq_days20", "s_lq_days60", "s_ownership",
    "price_source", "vol_source", "hist_source", "status", "error",
]

UNDERLYING_COLS = [
    "canonical_id", "market", "exchange", "exchange_region", "trading_currency",
    "lot_count", "net_signed_shares", "abs_net_shares",
    "used_as_of", "close", "signed_mv",
    "adv20", "adv60", "adv20_error", "adv60_error",
    "vol20", "vol60", "vol_price_adjust",
    "s_lq_days20", "s_lq_days60", "s_ownership",
    "shares_outstanding", "shares_outstanding_as_of",
    "shares_outstanding_is_historical", "shares_outstanding_source",
    "mkt_cap", "mkt_cap_currency", "mkt_cap_as_of",
    "mkt_cap_is_historical", "mkt_cap_source", "mkt_cap_error",
    "price_source", "vol_source", "status", "error",
]

M1_NAME_COLS = [
    "canonical_id", "market", "market_label", "market_class", "exchange_region",
    "trading_currency", "residual_side", "net_signed_shares", "abs_net_shares",
    "used_as_of", "close", "market_value", "adv60",
    "l_days", "s_lq_days60",
    "mdr_rate", "mdr_amount",
    "lr_lt_1", "lr_lt_5", "lr_lt_10", "lr_lt_30", "lr_gt_30", "lr_ttl",
    "im", "im_pct_of_mv", "status", "error",
]

M1_NAME_HEADERS = {
    "l_days": "L_days",
    "s_lq_days60": "S_Lq_Days60",
    "market_value": "Market_Value",
    "mdr_rate": "MDR_rate",
    "mdr_amount": "MDR_amount",
    "lr_lt_1": "LR_<1",
    "lr_lt_5": "LR_<5",
    "lr_lt_10": "LR_<10",
    "lr_lt_30": "LR_<30",
    "lr_gt_30": "LR_>30",
    "lr_ttl": "LR_ttl",
    "im": "Default_Margin_Req",
    "im_pct_of_mv": "IM_pct_of_MV",
}


def _frame(rows: list[dict[str, Any]], columns: list[str]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame(columns=columns)
    keep = [c for c in columns if c in df.columns]
    extra = [c for c in df.columns if c not in keep and c != "notes"]
    return df[keep + extra]


def _notes_frame(portfolio: PortfolioResult, m1: M1Result | None) -> pd.DataFrame:
    rows: list[dict[str, str]] = []
    if portfolio.cross_currency_note:
        rows.append({"scope": "portfolio", "id": "", "note": portfolio.cross_currency_note})
    for lot in portfolio.lots:
        for note in lot.notes or []:
            rows.append({"scope": "lot", "id": lot.lot_id, "note": note})
    for u in portfolio.underlyings:
        for note in u.notes or []:
            rows.append({"scope": "underlying", "id": u.canonical_id, "note": note})
        for book in portfolio.by_currency.values():
            pass
    for ccy, book in portfolio.by_currency.items():
        for note in book.notes or []:
            rows.append({"scope": "portfolio_currency", "id": ccy, "note": note})
    if m1 is not None:
        if m1.cross_currency_note:
            rows.append({"scope": "M1", "id": m1.method_id, "note": m1.cross_currency_note})
        for name in m1.names:
            for note in name.notes or []:
                rows.append({"scope": "M1_name", "id": name.canonical_id, "note": note})
            if name.error:
                rows.append({"scope": "M1_name_error", "id": name.canonical_id, "note": name.error})
        for ccy, tot in m1.by_currency.items():
            for note in tot.notes or []:
                rows.append({"scope": "M1_currency", "id": ccy, "note": note})
    return pd.DataFrame(rows, columns=["scope", "id", "note"])


def _parameters_frame(portfolio: PortfolioResult, m1: M1Result | None) -> pd.DataFrame:
    rows = []
    for key, value in (portfolio.parameters or {}).items():
        if key == "formulas":
            for fname, ftext in (value or {}).items():
                rows.append({"section": "step1_formula", "key": fname, "value": ftext})
        else:
            rows.append({"section": "step1", "key": key, "value": value if not isinstance(value, (dict, list)) else str(value)})
    if m1 is not None:
        params = m1.parameters or {}
        for key, value in params.items():
            if key in {"markets", "schedules"}:
                rows.append({"section": "M1", "key": key, "value": str(value)})
            else:
                rows.append({"section": "M1", "key": key, "value": value if not isinstance(value, (dict, list)) else str(value)})
    return pd.DataFrame(rows, columns=["section", "key", "value"])


def _m1_names_frame(m1: M1Result) -> pd.DataFrame:
    df = _frame([x.to_dict() for x in m1.names], M1_NAME_COLS)
    return df.rename(columns=M1_NAME_HEADERS)


def _m1_currency_frame(m1: M1Result) -> pd.DataFrame:
    rows = []
    for ccy, tot in m1.by_currency.items():
        rec = tot.to_dict()
        rec["trading_currency"] = ccy
        rec["notes"] = " | ".join(tot.notes or [])
        rows.append(rec)
    cols = [
        "trading_currency", "n_names", "n_ok", "n_error",
        "market_value_total", "mdr_total", "lr_ttl_total", "im_total", "notes",
    ]
    return _frame(rows, cols).rename(columns={"im_total": "Default_Margin_Req_total", "lr_ttl_total": "LR_ttl_total", "mdr_total": "MDR_total", "market_value_total": "Market_Value_total"})


def _portfolio_currency_frame(portfolio: PortfolioResult) -> pd.DataFrame:
    rows = []
    for ccy, book in portfolio.by_currency.items():
        rec = book.to_dict()
        rec["notes"] = " | ".join(book.notes or [])
        rows.append(rec)
    cols = [
        "trading_currency", "n_underlyings",
        "lmv", "smv", "gmv", "nmv",
        "p_ls_weighted_mkt_cap", "p_ls_weighted_vol",
        "p_ls_weighted_vol_20", "p_ls_weighted_vol_60",
        "p_neutrality", "notes",
    ]
    df = _frame(rows, cols)
    return df.rename(columns={
        "lmv": "LMV", "smv": "SMV", "gmv": "GMV", "nmv": "NMV",
        "p_ls_weighted_mkt_cap": "P_LS_weighted_mkt_cap",
        "p_ls_weighted_vol": "P_LS_weighted_vol",
        "p_ls_weighted_vol_20": "P_LS_weighted_vol_20",
        "p_ls_weighted_vol_60": "P_LS_weighted_vol_60",
        "p_neutrality": "P_neutrality",
    })


def build_sheets(portfolio: PortfolioResult, m1: M1Result | None) -> dict[str, pd.DataFrame]:
    sheets: dict[str, pd.DataFrame] = {
        "lots": _frame([x.to_dict() for x in portfolio.lots], LOT_COLS),
        "underlyings": _frame([x.to_dict() for x in portfolio.underlyings], UNDERLYING_COLS),
        "portfolio_by_currency": _portfolio_currency_frame(portfolio),
        "parameters": _parameters_frame(portfolio, m1),
        "notes": _notes_frame(portfolio, m1),
    }
    if m1 is not None:
        sheets["M1_per_name"] = _m1_names_frame(m1)
        sheets["M1_by_currency"] = _m1_currency_frame(m1)
        sheets["M1_parameters"] = _parameters_frame(portfolio, m1).query("section == 'M1'").reset_index(drop=True)
        combined = build_combined_req(portfolio, m1)
        # Excel sheet names max 31 chars; SECTION_TITLE is 28.
        sheets[SECTION_TITLE] = pd.DataFrame(currency_rows(combined))
        sheets["Combined_Req_per_name"] = pd.DataFrame(name_rows(combined))
    return sheets


def write_excel(
    path: str | Path | BytesIO,
    portfolio: PortfolioResult,
    m1: M1Result | None = None,
) -> Path | BytesIO:
    sheets = build_sheets(portfolio, m1)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)
    return path


def excel_bytes(portfolio: PortfolioResult, m1: M1Result | None = None) -> bytes:
    buf = BytesIO()
    write_excel(buf, portfolio, m1)
    return buf.getvalue()
