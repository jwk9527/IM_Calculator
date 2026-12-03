"""Streamlit step-2 page: apply a margin method to an existing step-1 result."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from rule_match.combined_req import (
    SECTION_TITLE,
    CombinedReqResult,
    CurrencyCombinedReq,
    build_combined_req,
)
from rule_match.excel_export import excel_bytes
from rule_match.method_1_gs_1806 import apply_method_1_gs_1806
from rule_match.method_1_gs_1806.config import parameters_used
from rule_match.snapshot import OUTPUTS_DIR, latest_snapshot, list_snapshots, load_snapshot, save_snapshot

# Display labels for the method dropdown. Add new methods here later.
# Values must stay stable; "M1_GS_1806" is the user-facing option for Method_1_GS_1806.
METHOD_OPTIONS = ["M1_GS_1806"]
METHOD_IMPLEMENTATIONS = {
    "M1_GS_1806": apply_method_1_gs_1806,
}


def _fmt_num(value, digits=4) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    return f"{value:,.{digits}f}"


def _fmt_pct(value) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "—"
    return f"{value:.2%}"


def _apply_selected(method_label: str, portfolio):
    fn = METHOD_IMPLEMENTATIONS.get(method_label)
    if fn is None:
        raise ValueError(f"No implementation registered for {method_label!r}.")
    return fn(portfolio)


def _render_combined_req(block: CombinedReqResult) -> None:
    """Visually prominent Combined Requirement section. Title must be visible as-is."""
    st.markdown(
        f"""
<div style="
    margin-top: 0.75rem;
    padding: 1.1rem 1.2rem 0.4rem 1.2rem;
    border: 2px solid #1f4e79;
    border-radius: 8px;
    background: #f3f7fb;
">
  <div style="font-size: 1.65rem; font-weight: 750; color: #1f4e79; letter-spacing: 0.01em;">
    {SECTION_TITLE}
  </div>
  <div style="font-size: 0.95rem; color: #334; margin: 0.35rem 0 0.2rem 0;">
    No FX conversion. Combined_Req is the sum of per-name Default_Margin_Req (IM / DMR)
    in one listing trading currency, compared with that currency’s cumulative market value
    and with each name’s signed_mv.
  </div>
</div>
""",
        unsafe_allow_html=True,
    )
    st.caption(block.note)

    if not block.by_currency:
        st.warning("No Combined Requirement to show.")
        return

    for book in block.by_currency:
        _render_currency_combined(book)


def _render_currency_combined(book: CurrencyCombinedReq) -> None:
    st.markdown(f"#### {book.trading_currency}")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Combined_Req", _fmt_num(book.combined_req, 4))
    c2.metric("GMV  Σ|signed_mv|", _fmt_num(book.gmv, 4))
    c3.metric("Combined_Req / GMV", _fmt_pct(book.combined_req_vs_gmv))
    c4.metric("NMV  Σ signed_mv", _fmt_num(book.nmv, 4))
    c5.metric("Combined_Req / NMV", _fmt_pct(book.combined_req_vs_nmv))
    for note in book.notes:
        st.caption(note)

    name_rows = []
    for name in book.names:
        name_rows.append(
            {
                "canonical_id": name.canonical_id,
                "residual_side": name.residual_side,
                "signed_mv": name.signed_mv,
                "Default_Margin_Req": name.default_margin_req,
                "IM / |signed_mv|": name.im_vs_abs_signed_mv,
                "status": name.status,
                "error": name.error,
            }
        )
    st.markdown(f"**Names in {book.trading_currency}** — IM vs that name’s signed_mv")
    st.caption("Percentage = Default_Margin_Req / |signed_mv| (shorts stay non-negative). signed_mv keeps its sign.")
    st.dataframe(
        pd.DataFrame(name_rows),
        width="stretch",
        hide_index=True,
        column_config={
            "signed_mv": st.column_config.NumberColumn("signed_mv", format="%.4f"),
            "Default_Margin_Req": st.column_config.NumberColumn("Default_Margin_Req (IM / DMR)", format="%.4f"),
            "IM / |signed_mv|": st.column_config.NumberColumn("IM / |signed_mv|", format="%.2%"),
        },
    )


def _load_step1_from_session_or_prompt():
    """Return (portfolio, source_label). Never fetches market data."""
    result = st.session_state.get("last_result")
    if result is not None:
        snap = st.session_state.get("last_snapshot_dir")
        asof = result.requested_as_of.isoformat()
        label = f"In-session step-1 result (requested as-of {asof}"
        if snap:
            label += f"; snapshot `{snap}`"
        label += "). Rule applied in memory — no market-data refetch."
        return result, label

    st.warning(
        "No step-1 result is in this session yet. "
        "Open the **Portfolio** page, click **Fetch and compute**, then come back here. "
        "This page does not re-fetch market data just to apply a rule."
    )
    runs = list_snapshots()
    if not runs:
        st.info(f"No saved snapshots were found under `{OUTPUTS_DIR}`.")
        return None, None

    latest = latest_snapshot()
    options = [str(p) for p in runs]
    default_ix = 0 if latest is None else options.index(str(latest))
    st.markdown("Or load a previously saved snapshot (step-1 JSON only; the rule is re-applied in memory):")
    chosen = st.selectbox("Saved snapshot", options, index=default_ix)
    if st.button("Load snapshot", type="primary"):
        portfolio, _saved_m1 = load_snapshot(chosen)
        st.session_state["last_result"] = portfolio
        st.session_state["last_snapshot_dir"] = chosen
        # Drop a stale in-session M1 so the chosen method is applied fresh from step-1.
        st.session_state.pop("last_m1", None)
        st.session_state["last_m1_method"] = None
        st.rerun()
    return None, None


def render_methods() -> None:
    st.title("Methods")
    st.caption(
        "Step 2 · apply a margin method to the step-1 book already fetched (or to a saved snapshot). "
        "Market data is not fetched on this page."
    )

    method = st.selectbox(
        "Method",
        METHOD_OPTIONS,
        index=0,
        help="Only M1_GS_1806 is available today. Additional methods can be added to this list later.",
    )

    portfolio, source_label = _load_step1_from_session_or_prompt()
    if portfolio is None:
        return

    st.info(source_label)

    if method != "M1_GS_1806":
        st.error(f"{method} is listed but not implemented yet.")
        return

    # Apply from the in-memory / loaded step-1 result. Do not refetch.
    cached_method = st.session_state.get("last_m1_method")
    m1 = st.session_state.get("last_m1")
    if m1 is None or cached_method != method:
        m1 = _apply_selected(method, portfolio)
        st.session_state["last_m1"] = m1
        st.session_state["last_m1_method"] = method

    st.subheader("M1_GS_1806 results")
    st.caption(
        "Per-name IM = Default_Margin_Req = MDR × Market_Value + LiquidityReq. "
        "Market_Value is |net shares| × used-as-of unadjusted close in the listing currency. "
        "Lots of the same name are netted first; the MDR rate follows the residual side. "
        "L_days uses step-1 ADV60 and equals S_Lq_Days60. No FX conversion."
    )

    asof = portfolio.requested_as_of.isoformat()
    xlsx = excel_bytes(portfolio, m1)
    st.download_button(
        "Download Excel (step-1 metrics + M1 breakdown + Combined_Req)",
        data=xlsx,
        file_name=f"IM_output_asof_{asof}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
    )
    if st.button("Save snapshot with this M1 run"):
        run_dir = save_snapshot(portfolio, m1)
        st.session_state["last_snapshot_dir"] = str(run_dir)
        st.success(f"Snapshot written to `{run_dir}`.")

    name_cols = [
        "canonical_id", "market_label", "market_class", "trading_currency",
        "residual_side", "abs_net_shares", "used_as_of", "close", "market_value",
        "adv60", "l_days", "s_lq_days60", "mdr_rate", "mdr_amount",
        "lr_lt_1", "lr_lt_5", "lr_lt_10", "lr_lt_30", "lr_gt_30", "lr_ttl",
        "im", "im_pct_of_mv", "status", "error",
    ]
    names = pd.DataFrame([x.to_dict() for x in m1.names])
    if not names.empty:
        rename = {
            "l_days": "L_days", "s_lq_days60": "S_Lq_Days60",
            "market_value": "Market_Value", "mdr_rate": "MDR_rate",
            "mdr_amount": "MDR_amount",
            "lr_lt_1": "LR_<1", "lr_lt_5": "LR_<5", "lr_lt_10": "LR_<10",
            "lr_lt_30": "LR_<30", "lr_gt_30": "LR_>30", "lr_ttl": "LR_ttl",
            "im": "Default_Margin_Req", "im_pct_of_mv": "IM_pct_of_MV",
        }
        st.dataframe(
            names[[c for c in name_cols if c in names.columns]].rename(columns=rename),
            width="stretch",
            hide_index=True,
        )

    st.subheader("M1 IM totals by trading currency")
    st.caption(m1.cross_currency_note)
    ccy_rows = []
    for ccy, tot in m1.by_currency.items():
        ccy_rows.append(
            {
                "trading_currency": ccy,
                "n_names": tot.n_names,
                "n_ok": tot.n_ok,
                "n_error": tot.n_error,
                "Market_Value_total": tot.market_value_total,
                "MDR_total": tot.mdr_total,
                "LR_ttl_total": tot.lr_ttl_total,
                "Default_Margin_Req": tot.im_total,
                "notes": " | ".join(tot.notes or []),
            }
        )
    if ccy_rows:
        st.dataframe(pd.DataFrame(ccy_rows), width="stretch", hide_index=True)

    err_names = [x for x in m1.names if x.status == "error"]
    if err_names:
        st.warning("Some names have no IM (for example missing ADV60). See the error column.")
        st.table(pd.DataFrame([{"canonical_id": x.canonical_id, "error": x.error} for x in err_names]))

    # Directly below the currency IM totals, as requested.
    combined = build_combined_req(portfolio, m1)
    _render_combined_req(combined)

    with st.expander("M1_GS_1806 parameters used", expanded=False):
        params = parameters_used()
        st.markdown(
            f"""
- **Method:** {params['method_title']} (dropdown label: M1_GS_1806)
- **Rule file:** `{params['rule_spec']}`
- **IM:** {params['im_definition']}
- **L_days:** {params['l_days_adv_convention']}
- **Netting:** {params['netting_rule']}
- **Currency:** {params['currency_rule']}
- **USA:** CoreMarket, long MDR 25%, short MDR 20%
- **HK:** CoreMarket, long MDR 30%, short MDR 30%
- **A-share:** NewMarket, long MDR 35%, short MDR 35%
"""
        )
        st.caption("Edit rates and layer coefficients in src/rule_match/method_1_gs_1806/config.py.")
        st.json({"markets": params["markets"], "schedules": params["schedules"]})

    m1_notes = []
    for row in m1.names:
        m1_notes.extend(row.notes or [])
    for tot in m1.by_currency.values():
        m1_notes.extend(tot.notes or [])
    if m1_notes:
        with st.expander("M1 notes"):
            for note in dict.fromkeys(m1_notes):
                st.write(f"- {note}")


def render() -> None:
    render_methods()


def main() -> None:
    render_methods()


if __name__ == "__main__":
    main()
