"""Replayable snapshot and Excel export for step-1 + Method_1_GS_1806."""

from datetime import date
from pathlib import Path

import pandas as pd

from get_portfolio.models import (
    CurrencyBookMetrics,
    NameMetrics,
    PortfolioResult,
    UnderlyingMetrics,
)
from rule_match.excel_export import build_sheets, write_excel
from rule_match.method_1_gs_1806 import apply_method_1_gs_1806
from rule_match.snapshot import load_snapshot, save_snapshot


def _tiny_portfolio() -> PortfolioResult:
    lot = NameMetrics(
        lot_id="L1",
        input_ticker="AAPL",
        canonical_id="AAPL.US",
        market="US",
        exchange="US",
        exchange_region="United States",
        trading_currency="USD",
        side="long",
        quantity=800,
        signed_shares=800,
        requested_as_of=date(2026, 11, 20),
        used_as_of=date(2026, 11, 20),
        close=10.0,
        signed_mv=8_000.0,
        adv60=200.0,
        s_lq_days60=4.0,
        status="ok",
    )
    und = UnderlyingMetrics(
        canonical_id="AAPL.US",
        market="US",
        exchange="US",
        exchange_region="United States",
        trading_currency="USD",
        net_signed_shares=800.0,
        abs_net_shares=800.0,
        used_as_of=date(2026, 11, 20),
        close=10.0,
        signed_mv=8_000.0,
        adv20=200.0,
        adv60=200.0,
        adv20_error=None,
        adv60_error=None,
        vol20=None,
        vol60=None,
        vol_price_adjust=None,
        price_source="test",
        vol_source="test",
        s_lq_days20=4.0,
        s_lq_days60=4.0,
        s_ownership=None,
        shares_outstanding=None,
        shares_outstanding_as_of=None,
        shares_outstanding_source=None,
        shares_outstanding_is_historical=None,
        mkt_cap=None,
        mkt_cap_currency="USD",
        mkt_cap_as_of=None,
        mkt_cap_source=None,
        mkt_cap_is_historical=None,
        lot_count=1,
        status="ok",
    )
    book = CurrencyBookMetrics(
        trading_currency="USD",
        n_underlyings=1,
        lmv=8_000.0,
        smv=0.0,
        gmv=8_000.0,
        nmv=8_000.0,
        p_ls_weighted_mkt_cap=None,
        p_ls_weighted_vol=None,
        p_ls_weighted_vol_20=None,
        p_ls_weighted_vol_60=None,
        p_neutrality=1.0,
    )
    return PortfolioResult(
        requested_as_of=date(2026, 11, 20),
        lots=[lot],
        underlyings=[und],
        by_currency={"USD": book},
        mixed_currency=False,
        currencies=["USD"],
        parameters={"adv60_window_trading_days": 60},
        cross_currency_note="no FX",
    )


def test_snapshot_round_trip_and_excel_sheets(tmp_path: Path):
    portfolio = _tiny_portfolio()
    m1 = apply_method_1_gs_1806(portfolio)
    run_dir = save_snapshot(portfolio, m1, directory=tmp_path / "run")
    assert (run_dir / "step1_snapshot.json").is_file()
    assert (run_dir / "method_1_gs_1806.json").is_file()
    assert (run_dir / "manifest.json").is_file()
    excel = run_dir / "im_output.xlsx"
    assert excel.is_file()

    loaded, loaded_m1 = load_snapshot(run_dir)
    assert loaded.requested_as_of == date(2026, 11, 20)
    assert loaded.underlyings[0].canonical_id == "AAPL.US"
    assert loaded.underlyings[0].s_lq_days60 == 4.0
    assert loaded_m1 is not None
    assert loaded_m1.names[0].im == m1.names[0].im
    assert loaded_m1.names[0].l_days == loaded.underlyings[0].s_lq_days60

    # Re-applying the rule to the loaded snapshot must not need a refetch
    # and must match the saved M1 numbers.
    replayed = apply_method_1_gs_1806(loaded)
    assert replayed.names[0].im == m1.names[0].im

    sheets = {name: pd.read_excel(excel, sheet_name=name) for name in (
        "lots", "underlyings", "portfolio_by_currency", "parameters", "notes",
        "M1_per_name", "M1_by_currency", "M1_parameters",
        "non-FX-adjusted_Combined_Req", "Combined_Req_per_name",
    )}
    assert "AAPL.US" in set(sheets["underlyings"]["canonical_id"])
    m1_sheet = sheets["M1_per_name"]
    for col in ("MDR_rate", "MDR_amount", "L_days", "LR_<1", "LR_<10", "LR_<30", "LR_>30", "LR_ttl", "Default_Margin_Req"):
        assert col in m1_sheet.columns
    assert float(m1_sheet["L_days"].iloc[0]) == 4.0
    assert "Default_Margin_Req" in sheets["M1_by_currency"].columns or "Default_Margin_Req_total" in sheets["M1_by_currency"].columns
    # Also via write_excel to an explicit path
    other = tmp_path / "explicit.xlsx"
    write_excel(other, portfolio, m1)
    assert other.is_file() and other.stat().st_size > 0
    built = build_sheets(portfolio, m1)
    assert set(built) >= {
        "lots", "underlyings", "portfolio_by_currency",
        "M1_per_name", "M1_by_currency",
        "non-FX-adjusted_Combined_Req", "Combined_Req_per_name",
    }
    assert "Combined_Req" in built["non-FX-adjusted_Combined_Req"].columns
