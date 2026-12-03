"""non-FX-adjusted_Combined_Req: currency GMV/NMV and per-name IM vs signed_mv."""

from datetime import date

import pytest

from get_portfolio.models import PortfolioResult, UnderlyingMetrics
from rule_match.combined_req import SECTION_TITLE, build_combined_req, currency_rows, name_rows
from rule_match.excel_export import build_sheets
from rule_match.method_1_gs_1806 import apply_method_1_gs_1806


def _underlying(
    canonical_id: str,
    market: str,
    currency: str,
    net: float,
    close: float,
    *,
    adv60: float = 1_000_000_000.0,
) -> UnderlyingMetrics:
    signed = net * close
    abs_net = abs(net)
    return UnderlyingMetrics(
        canonical_id=canonical_id,
        market=market,
        exchange=market,
        exchange_region="test",
        trading_currency=currency,
        net_signed_shares=net,
        abs_net_shares=abs_net,
        used_as_of=date(2026, 11, 20),
        close=close,
        signed_mv=signed,
        adv20=adv60,
        adv60=adv60,
        adv20_error=None,
        adv60_error=None,
        vol20=None,
        vol60=None,
        vol_price_adjust=None,
        price_source="test",
        vol_source="test",
        s_lq_days20=abs_net / adv60,
        s_lq_days60=abs_net / adv60,
        s_ownership=None,
        shares_outstanding=None,
        shares_outstanding_as_of=None,
        shares_outstanding_source=None,
        shares_outstanding_is_historical=None,
        mkt_cap=None,
        mkt_cap_currency=currency,
        mkt_cap_as_of=None,
        mkt_cap_source=None,
        mkt_cap_is_historical=None,
        lot_count=1,
        status="ok",
    )


def test_combined_req_long_short_currency_uses_gmv_and_abs_signed_mv():
    # Long + short in the same CNY book: NMV nets, GMV does not.
    maotai = _underlying("600519.SH", "CN", "CNY", net=100.0, close=1_439.0)  # signed_mv = 143,900
    bank = _underlying("000001.SZ", "CN", "CNY", net=-2_000.0, close=12.22)  # signed_mv = -24,440
    apple = _underlying("AAPL.US", "US", "USD", net=800.0, close=10.0)  # signed_mv = 8,000
    book = PortfolioResult(
        requested_as_of=date(2026, 11, 20),
        lots=[],
        underlyings=[maotai, bank, apple],
        by_currency={},
        mixed_currency=True,
        currencies=["CNY", "USD"],
        parameters={},
    )
    m1 = apply_method_1_gs_1806(book)
    block = build_combined_req(book, m1)
    assert block.title == "non-FX-adjusted_Combined_Req"
    assert SECTION_TITLE == "non-FX-adjusted_Combined_Req"

    by = {c.trading_currency: c for c in block.by_currency}
    cny = by["CNY"]
    # LR ≈ 0 because ADV is huge; IM = MDR 35% × |Q| × close.
    expected_maotai_im = 0.35 * 143_900.0
    expected_bank_im = 0.35 * 24_440.0
    assert cny.nmv == pytest.approx(143_900.0 - 24_440.0)  # 119,460
    assert cny.gmv == pytest.approx(143_900.0 + 24_440.0)  # 168,340
    assert cny.combined_req == pytest.approx(expected_maotai_im + expected_bank_im)
    assert cny.combined_req_vs_gmv == pytest.approx(cny.combined_req / cny.gmv)
    assert cny.combined_req_vs_nmv == pytest.approx(cny.combined_req / cny.nmv)

    names = {n.canonical_id: n for n in cny.names}
    assert names["600519.SH"].signed_mv == pytest.approx(143_900.0)
    assert names["600519.SH"].default_margin_req == pytest.approx(expected_maotai_im)
    assert names["600519.SH"].im_vs_abs_signed_mv == pytest.approx(expected_maotai_im / 143_900.0)
    assert names["000001.SZ"].signed_mv == pytest.approx(-24_440.0)
    assert names["000001.SZ"].default_margin_req == pytest.approx(expected_bank_im)
    # Short percentage uses |signed_mv|, so it is not negative.
    assert names["000001.SZ"].im_vs_abs_signed_mv == pytest.approx(expected_bank_im / 24_440.0)
    assert names["000001.SZ"].im_vs_abs_signed_mv > 0

    usd = by["USD"]
    assert usd.nmv == pytest.approx(8_000.0)
    assert usd.gmv == pytest.approx(8_000.0)
    assert usd.combined_req == pytest.approx(0.25 * 8_000.0)

    # Excel exposes the same title as a sheet name, plus per-name rows.
    sheets = build_sheets(book, m1)
    assert SECTION_TITLE in sheets
    assert "Combined_Req_per_name" in sheets
    ccy_sheet = sheets[SECTION_TITLE]
    assert "Combined_Req" in ccy_sheet.columns
    assert "GMV" in ccy_sheet.columns
    assert "NMV" in ccy_sheet.columns
    assert "Combined_Req_vs_GMV" in ccy_sheet.columns
    assert "Combined_Req_vs_NMV" in ccy_sheet.columns
    name_sheet = sheets["Combined_Req_per_name"]
    row = name_sheet.set_index("canonical_id").loc["000001.SZ"]
    assert float(row["signed_mv"]) == pytest.approx(-24_440.0)
    assert float(row["IM_vs_abs_signed_mv"]) == pytest.approx(expected_bank_im / 24_440.0)


def test_combined_req_vs_nmv_is_none_when_nmv_is_zero():
    long = _underlying("AAA.US", "US", "USD", net=100.0, close=10.0)
    short = _underlying("BBB.US", "US", "USD", net=-100.0, close=10.0)
    book = PortfolioResult(
        requested_as_of=date(2026, 11, 20),
        lots=[],
        underlyings=[long, short],
        by_currency={},
        mixed_currency=False,
        currencies=["USD"],
        parameters={},
    )
    m1 = apply_method_1_gs_1806(book)
    block = build_combined_req(book, m1)
    usd = block.by_currency[0]
    assert usd.nmv == pytest.approx(0.0)
    assert usd.gmv == pytest.approx(2_000.0)
    assert usd.combined_req_vs_nmv is None
    assert usd.combined_req_vs_gmv == pytest.approx(usd.combined_req / 2_000.0)
    # Helper row builders used by Excel / UI
    assert currency_rows(block)[0]["Combined_Req_vs_NMV"] is None
    assert {r["canonical_id"] for r in name_rows(block)} == {"AAA.US", "BBB.US"}
