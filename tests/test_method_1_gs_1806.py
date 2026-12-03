"""Method_1_GS_1806 tests, including the imported ABC Inc. worked example."""

from datetime import date

import pytest

from get_portfolio.metrics import liquidity_days
from get_portfolio.models import (
    CurrencyBookMetrics,
    NameMetrics,
    PortfolioResult,
    UnderlyingMetrics,
)
from rule_match.method_1_gs_1806.config import CORE_MARKET, NEW_MARKET, MARKET_RULES
from rule_match.method_1_gs_1806.engine import (
    apply_method_1_gs_1806,
    compute_name_im,
    liquidity_layers,
)
from rule_match.models import M1NameResult


def test_abc_inc_core_usa_long_combined_requirement_is_exactly_6367375():
    """Screenshot example: Q=475,000, ADV=11,875, MV=$9,500,000, USA Core long 25%."""
    q = 475_000.0
    adv = 11_875.0
    mv = 9_500_000.0
    close = mv / q  # $20
    result = compute_name_im(
        market="US",
        net_signed_shares=q,  # long residual
        close=close,
        adv60=adv,
        canonical_id="ABC",
        trading_currency="USD",
        exchange_region="United States",
    )
    assert result.status == "ok"
    assert result.error is None
    assert result.market_class == "CoreMarket"
    assert result.residual_side == "long"
    assert result.l_days == pytest.approx(40.0)
    assert result.l_days == liquidity_days(q, adv)
    assert result.market_value == pytest.approx(mv)
    assert result.mdr_rate == 0.25
    assert result.mdr_amount == pytest.approx(2_375_000.0)
    assert result.lr_lt_1 == 0
    assert result.lr_lt_10 == pytest.approx(192_375.0)
    assert result.lr_lt_30 == pytest.approx(1_425_000.0)
    assert result.lr_gt_30 == pytest.approx(2_375_000.0)
    assert result.lr_ttl == pytest.approx(3_992_375.0)
    assert result.im == 6_367_375
    assert result.im == result.mdr_amount + result.lr_ttl
    assert result.im / mv == pytest.approx(0.67, abs=1e-3)  # screenshot labels ~67% of MV (exact 0.67025)
    # New Market band must stay empty on a Core name.
    assert result.lr_lt_5 is None


def test_new_market_layers_use_1_to_5_not_1_to_10():
    q = 475_000.0
    adv = 11_875.0
    mv = 9_500_000.0
    close = mv / q
    # L_days = 40, same size as ABC but A-share / New Market.
    a_share = compute_name_im(
        market="CN",
        net_signed_shares=q,
        close=close,
        adv60=adv,
        canonical_id="CN_NAME",
        trading_currency="CNY",
    )
    assert a_share.market_class == "NewMarket"
    assert a_share.mdr_rate == 0.35
    assert a_share.mdr_amount == pytest.approx(0.35 * mv)
    assert a_share.lr_lt_1 == 0
    # LR_<5 = MV * [6% * sqrt(4) * 4/40] = 9,500,000 * 0.012 = 114,000
    assert a_share.lr_lt_5 == pytest.approx(114_000.0)
    # Mid band starts at 5, not 10: (min(40,30)-min(40,5))/40 * 30% * MV
    assert a_share.lr_lt_30 == pytest.approx(1_781_250.0)
    assert a_share.lr_gt_30 == pytest.approx(2_375_000.0)
    assert a_share.lr_lt_10 is None  # Core-only column
    assert a_share.lr_ttl == pytest.approx(114_000.0 + 1_781_250.0 + 2_375_000.0)

    # L_days = 7 sits in (5, 10): New Market already uses the mid band;
    # Core would still be inside the 1–10 sqrt band only.
    l7 = 7.0
    adv7 = q / l7
    new7 = liquidity_layers(abs_mv=mv, l_days=l7, schedule=NEW_MARKET)
    core7 = liquidity_layers(abs_mv=mv, l_days=l7, schedule=CORE_MARKET)
    assert new7["LR_<5"] == pytest.approx(mv * 0.06 * (4 ** 0.5) * (4 / 7))
    assert new7["LR_<30"] == pytest.approx(mv * 0.30 * (7 - 5) / 7)
    assert new7["LR_>30"] == 0
    assert "LR_<10" not in new7
    assert core7["LR_<10"] == pytest.approx(mv * 0.03 * (6 ** 0.5) * (6 / 7))
    assert core7["LR_<30"] == 0  # 7 < 10, Core mid band has not started
    assert new7["LR_<30"] > 0
    assert new7["LR_ttl"] != core7["LR_ttl"]


def test_short_usa_uses_20_percent_mdr():
    result = compute_name_im(
        market="US",
        net_signed_shares=-10_000.0,
        close=50.0,
        adv60=2_000.0,  # L_days = 5
        trading_currency="USD",
    )
    assert result.residual_side == "short"
    assert result.mdr_rate == 0.20
    assert result.market_value == pytest.approx(500_000.0)
    assert result.mdr_amount == pytest.approx(100_000.0)
    assert MARKET_RULES["US"].short_mdr == 0.20
    assert MARKET_RULES["US"].long_mdr == 0.25


def test_hk_mdr_30_30_and_a_share_mdr_35_35():
    hk_long = compute_name_im(market="HK", net_signed_shares=100, close=10, adv60=50, trading_currency="HKD")
    hk_short = compute_name_im(market="HK", net_signed_shares=-100, close=10, adv60=50, trading_currency="HKD")
    assert hk_long.market_class == "CoreMarket"
    assert hk_long.mdr_rate == 0.30 and hk_short.mdr_rate == 0.30
    assert hk_long.mdr_amount == hk_short.mdr_amount == pytest.approx(300.0)

    cn_long = compute_name_im(market="CN", net_signed_shares=100, close=10, adv60=50, trading_currency="CNY")
    cn_short = compute_name_im(market="CN", net_signed_shares=-100, close=10, adv60=50, trading_currency="CNY")
    assert cn_long.market_class == "NewMarket"
    assert cn_long.mdr_rate == 0.35 and cn_short.mdr_rate == 0.35
    assert cn_long.mdr_amount == cn_short.mdr_amount == pytest.approx(350.0)


def _underlying(**kwargs) -> UnderlyingMetrics:
    base = dict(
        canonical_id="AAPL.US",
        market="US",
        exchange="US (NYSE/Nasdaq/etc.)",
        exchange_region="United States",
        trading_currency="USD",
        net_signed_shares=800.0,
        abs_net_shares=800.0,
        used_as_of=date(2026, 11, 20),
        close=10.0,
        signed_mv=8_000.0,
        adv20=100.0,
        adv60=200.0,
        adv20_error=None,
        adv60_error=None,
        vol20=0.2,
        vol60=0.2,
        vol_price_adjust="qfq",
        price_source="test",
        vol_source="test",
        s_lq_days20=8.0,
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
        lot_count=2,
        status="ok",
    )
    base.update(kwargs)
    return UnderlyingMetrics(**base)


def test_netting_long_plus_short_uses_residual_side_and_net_qty():
    # 1000 long + 200 short → residual long 800; MDR 25%; L_days = 800/200 = 4.
    u = _underlying()
    book = PortfolioResult(
        requested_as_of=date(2026, 11, 20),
        lots=[],
        underlyings=[u],
        by_currency={},
        mixed_currency=False,
        currencies=["USD"],
        parameters={},
    )
    m1 = apply_method_1_gs_1806(book)
    row = m1.names[0]
    assert row.residual_side == "long"
    assert row.abs_net_shares == 800
    assert row.market_value == pytest.approx(8_000.0)
    assert row.mdr_rate == 0.25
    assert row.l_days == pytest.approx(4.0)
    assert row.l_days == pytest.approx(u.s_lq_days60)
    assert row.im is not None and row.im > 0

    # Residual short: MDR flips to 20%.
    short_book = PortfolioResult(
        requested_as_of=date(2026, 11, 20),
        lots=[],
        underlyings=[_underlying(net_signed_shares=-800.0, signed_mv=-8_000.0, s_lq_days60=4.0)],
        by_currency={},
        mixed_currency=False,
        currencies=["USD"],
        parameters={},
    )
    short_row = apply_method_1_gs_1806(short_book).names[0]
    assert short_row.residual_side == "short"
    assert short_row.mdr_rate == 0.20
    assert short_row.mdr_amount == pytest.approx(0.20 * 8_000.0)


def test_l_days_uses_provided_adv60_and_matches_s_lq_days60():
    q, adv = 800.0, 200.0
    expected = liquidity_days(q, adv)
    result = compute_name_im(
        market="US",
        net_signed_shares=q,
        close=10.0,
        adv60=adv,
        s_lq_days60=expected,
        trading_currency="USD",
    )
    assert result.l_days == expected
    assert result.s_lq_days60 == expected
    assert result.l_days != q / 60.0  # must not invent a 60-day zero-fill ADV


def test_missing_adv60_sets_visible_error_and_leaves_lr_im_empty():
    result = compute_name_im(
        market="US",
        net_signed_shares=1_000.0,
        close=10.0,
        adv60=None,
        s_lq_days60=None,
        adv60_error="too few valid volume days in the ADV60 window",
        canonical_id="AAPL.US",
        trading_currency="USD",
    )
    assert result.status == "error"
    assert result.im is None
    assert result.lr_ttl is None
    assert result.lr_lt_1 is None
    assert result.error is not None
    assert "AAPL.US" in result.error
    assert "too few valid volume days" in result.error
    assert "not silently set to 0" in result.error
    # MDR inputs that were available are still shown for diagnosis.
    assert result.market_value == pytest.approx(10_000.0)
    assert result.mdr_rate == 0.25
