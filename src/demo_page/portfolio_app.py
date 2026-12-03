"""Streamlit step-1 page: fetch market data and inspect the book."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import sys

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from get_portfolio.engine import build_portfolio
from get_portfolio.models import PositionInput
from rule_match.method_1_gs_1806 import apply_method_1_gs_1806
from rule_match.snapshot import save_snapshot


SAMPLE_ROWS = [
    {"ticker": "AAPL", "market": "US", "quantity": 1000, "side": "long"},
    {"ticker": "AAPL", "market": "US", "quantity": 200, "side": "short"},
    {"ticker": "00700.HK", "market": "HK", "quantity": 500, "side": "short"},
    {"ticker": "600519.SH", "market": "CN", "quantity": 100, "side": "long"},
    {"ticker": "000001.SZ", "market": "CN", "quantity": 2000, "side": "short"},
]

LOT_DISPLAY_COLS = [
    "lot_id", "input_ticker", "canonical_id", "exchange", "exchange_region",
    "trading_currency", "side", "quantity", "signed_shares",
    "requested_as_of", "used_as_of", "close", "signed_mv",
    "adv20", "adv60", "s_lq_days20", "s_lq_days60",
    "adv20_error", "adv60_error",
    "price_source", "vol_source", "status", "error",
]

UNDERLYING_DISPLAY_COLS = [
    "canonical_id", "exchange", "exchange_region", "trading_currency",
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


def _default_as_of() -> date:
    # A recent historical date, not today, so the run is clearly as-of rather than live.
    return date.today() - timedelta(days=10)


def _rows_to_positions(df: pd.DataFrame) -> list[PositionInput]:
    positions: list[PositionInput] = []
    errors: list[str] = []
    for i, rec in df.iterrows():
        ticker = rec.get("ticker")
        if ticker is None or str(ticker).strip() == "" or str(ticker).lower() == "nan":
            continue
        try:
            positions.append(
                PositionInput(
                    ticker=str(ticker),
                    quantity=rec.get("quantity", 0),
                    side=str(rec.get("side", "long")),
                    market=None if pd.isna(rec.get("market")) or str(rec.get("market")).strip() == "" else str(rec.get("market")),
                    lot_id=f"L{i+1}",
                )
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Row {i+1} ({ticker}): {exc}")
    if errors and not positions:
        raise ValueError("; ".join(errors))
    return positions


def render() -> None:
    st.title("Portfolio viewer")
    st.caption(
        "Step 1 · fetch market data and inspect the book. "
        "After a successful fetch, open the **Methods** page to apply M1_GS_1806. "
        "Market values stay in the listing trading currency; no FX conversion."
    )

    with st.sidebar:
        st.header("Valuation")
        as_of = st.date_input("As-of date", value=_default_as_of())
        force = st.checkbox("Force refresh (ignore history cache)", value=False)
        st.markdown(
            "Tickers: `AAPL` or `AAPL.US`; `00700.HK` / `0700.HK` / `700.HK`; "
            "`000001.SZ` / `600519.SH` / `000001.SS`."
        )
        st.markdown(
            "Market values stay in the **listing trading currency**. "
            "No contract currency is assumed and no FX conversion is applied."
        )

    st.subheader("Positions")
    if "book_df" not in st.session_state:
        st.session_state.book_df = pd.DataFrame(SAMPLE_ROWS)

    edited = st.data_editor(
        st.session_state.book_df,
        num_rows="dynamic",
        width="stretch",
        column_config={
            "ticker": st.column_config.TextColumn("Ticker", required=True),
            "market": st.column_config.SelectboxColumn(
                "Market", options=["US", "HK", "CN"], required=False,
                help="US / HK / CN (A-share). Leave blank if the ticker suffix already identifies the market.",
            ),
            "quantity": st.column_config.NumberColumn("Q (shares)", min_value=0, step=1, required=True),
            "side": st.column_config.SelectboxColumn("Side", options=["long", "short"], required=True),
        },
        key="book_editor",
    )
    st.session_state.book_df = edited

    col_a, col_b = st.columns([1, 3])
    with col_a:
        run = st.button("Fetch and compute", type="primary")
    with col_b:
        st.caption("One failed ticker does not stop the rest of the book.")

    if run:
        try:
            positions = _rows_to_positions(edited)
        except Exception as exc:  # noqa: BLE001
            st.error(str(exc))
            return
        if not positions:
            st.warning("Add at least one ticker.")
            return

        progress = st.progress(0.0, text="Starting…")
        status = st.empty()
        n = max(1, len({p.ticker for p in positions}))
        seen = {"i": 0}

        def on_progress(msg: str) -> None:
            seen["i"] += 1
            progress.progress(min(1.0, seen["i"] / n), text=msg)
            status.write(msg)

        with st.spinner("Fetching from akshare (then yfinance / stooq if needed)…"):
            result = build_portfolio(
                positions, as_of, force_refresh=force, progress=on_progress
            )
        progress.progress(1.0, text="Done")
        m1 = apply_method_1_gs_1806(result)
        run_dir = save_snapshot(result, m1)
        st.session_state["last_result"] = result
        st.session_state["last_m1"] = m1
        st.session_state["last_snapshot_dir"] = str(run_dir)

    result = st.session_state.get("last_result")
    if result is None:
        st.info("Enter the book, pick an as-of date, then click Fetch and compute.")
        return

    st.divider()
    st.subheader("Book status")
    n_ok = sum(1 for x in result.lots if x.status == "ok")
    n_err = sum(1 for x in result.lots if x.status == "error")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Lots ok", n_ok)
    c2.metric("Lots failed", n_err)
    c3.metric("Trading currencies", len(result.currencies) or 0)
    c4.metric("Requested as-of", result.requested_as_of.isoformat())
    if result.mixed_currency:
        st.warning(result.cross_currency_note)
    else:
        st.info(result.cross_currency_note)

    err_lots = [x for x in result.lots if x.status == "error"]
    if err_lots:
        st.error("Some names failed. The rest of the book is still shown.")
        st.table(pd.DataFrame([{"lot": x.lot_id, "ticker": x.input_ticker, "error": x.error} for x in err_lots]))

    st.subheader("Lots")
    lots = pd.DataFrame([x.to_dict() for x in result.lots])
    if not lots.empty:
        st.dataframe(
            lots[[c for c in LOT_DISPLAY_COLS if c in lots.columns]],
            width="stretch",
            hide_index=True,
        )

    st.subheader("Underlyings (lots netted before liquidity / ownership)")
    und = pd.DataFrame([x.to_dict() for x in result.underlyings])
    if not und.empty:
        st.dataframe(
            und[[c for c in UNDERLYING_DISPLAY_COLS if c in und.columns]],
            width="stretch",
            hide_index=True,
        )
        with st.expander("Shares outstanding and market-cap source labels"):
            src_cols = [
                "canonical_id", "trading_currency",
                "shares_outstanding", "shares_outstanding_as_of",
                "shares_outstanding_is_historical", "shares_outstanding_source",
                "mkt_cap", "mkt_cap_currency", "mkt_cap_as_of",
                "mkt_cap_is_historical", "mkt_cap_source",
                "price_source", "vol_source",
            ]
            st.dataframe(und[[c for c in src_cols if c in und.columns]], width="stretch", hide_index=True)

    st.subheader("Portfolio metrics by trading currency")
    st.caption("No cross-currency total is computed. Contract / reporting currency is not assumed.")
    books = []
    for ccy, book in result.by_currency.items():
        books.append(
            {
                "trading_currency": ccy,
                "n_underlyings": book.n_underlyings,
                "LMV": book.lmv,
                "SMV": book.smv,
                "GMV": book.gmv,
                "NMV": book.nmv,
                "P_LS_weighted_mkt_cap": book.p_ls_weighted_mkt_cap,
                "P_LS_weighted_vol (60d headline)": book.p_ls_weighted_vol,
                "P_LS_weighted_vol_20": book.p_ls_weighted_vol_20,
                "P_LS_weighted_vol_60": book.p_ls_weighted_vol_60,
                "P_neutrality": book.p_neutrality,
                "notes": " | ".join(book.notes),
            }
        )
    if books:
        st.dataframe(pd.DataFrame(books), width="stretch", hide_index=True)

    notes = []
    for row in result.lots + result.underlyings:
        notes.extend(row.notes or [])
    if notes:
        with st.expander("Notes and data-source caveats"):
            for note in dict.fromkeys(notes):
                st.write(f"- {note}")

    with st.expander("Parameters and formulas used", expanded=True):
        params = result.parameters
        st.markdown(
            f"""
- **ADV windows:** {params.get('adv20_window_trading_days')} / {params.get('adv60_window_trading_days')} trading days
- **Vol windows:** {params.get('vol20_window_trading_days')} / {params.get('vol60_window_trading_days')} trading days
- **Annualization:** √{params.get('annualization_factor')}, sample stdev ddof={params.get('vol_stdev_ddof')}
- **ADV definition:** {params.get('adv_definition')}
- **Vol definition:** {params.get('vol_definition')}
- **As-of rule:** {params.get('as_of_rule')}
- **Aggregation:** {params.get('aggregation_rule')}
- **Currency:** {params.get('currency_rule')}
"""
        )
        for name, text in (params.get("formulas") or {}).items():
            st.markdown(f"- **{name}:** {text}")

    snap = st.session_state.get("last_snapshot_dir")
    if snap:
        st.success(
            f"Step-1 result is ready (and a snapshot was saved to `{snap}`). "
            "Open the **Methods** page to apply M1_GS_1806 and download Excel."
        )
    else:
        st.info("Open the **Methods** page to apply M1_GS_1806 to this step-1 result.")



def main() -> None:
    render()


if __name__ == "__main__":
    main()
