from datetime import date

import numpy as np
import pandas as pd

from get_portfolio.metrics import (
    annualized_log_vol,
    average_daily_share_volume,
    close_on,
    liquidity_days,
    long_short_totals,
    metrics_for_currency_book,
    ownership_ratio,
    p_ls_weighted_mkt_cap,
    p_ls_weighted_vol,
    p_neutrality,
    signed_market_value,
    used_as_of,
)
from get_portfolio.engine import _aggregate_underlyings, _apply_underlying_ratios
from get_portfolio.models import NameMetrics, UnderlyingMetrics


def _hist(closes, volumes=None, start="2026-01-02"):
    n = len(closes)
    dates = pd.bdate_range(start, periods=n)
    vol = volumes if volumes is not None else np.full(n, 1000.0)
    return pd.DataFrame({"date": dates, "close": closes, "volume": vol})


def test_as_of_rolls_to_previous_trading_day():
    # 2026-11-21 is a Saturday; last Friday is 2026-11-20
    hist = _hist([10, 11, 12], start="2026-11-18")  # Wed Thu Fri
    used = used_as_of(hist, date(2026, 11, 21))
    assert used.date() == date(2026, 11, 20)
    assert close_on(hist, used) == 12


def test_adv_and_vol_ignore_future_bars():
    closes = list(range(1, 80))
    volumes = list(range(100, 179))
    hist = _hist(closes, volumes, start="2026-07-01")
    # Inject a future bar that must be ignored
    future = hist.iloc[[-1]].copy()
    as_of = hist.iloc[-5]["date"].date()
    future["date"] = pd.Timestamp(as_of) + pd.Timedelta(days=10)
    future["volume"] = 999999
    future["close"] = 999
    hist2 = pd.concat([hist, future], ignore_index=True)

    used = used_as_of(hist2, as_of)
    adv20 = average_daily_share_volume(hist2, used, 20)
    expected = float(np.mean(hist.loc[hist["date"] <= pd.Timestamp(as_of), "volume"].iloc[-20:]))
    assert abs(adv20 - expected) < 1e-12

    vol = annualized_log_vol(hist2, used, 20)
    window = hist.loc[hist["date"] <= pd.Timestamp(as_of), "close"].iloc[-21:]
    rets = np.diff(np.log(window.to_numpy(dtype=float)))
    expected_vol = float(np.std(rets, ddof=1) * np.sqrt(252))
    assert abs(vol - expected_vol) < 1e-12


def test_weighted_mkt_cap_formula_and_no_double_count():
    # A: cap 100, signed_MV 10; B: cap 300, signed_MV -20
    value = p_ls_weighted_mkt_cap([10, -20], [100, 300])
    assert abs(value - (0.25 * 10 + 0.75 * (-20))) < 1e-12  # -12.5


def test_weighted_vol_uses_abs_mv():
    # equal |MV| long and short should average the two vols
    value = p_ls_weighted_vol([10, -10], [0.2, 0.4])
    assert abs(value - 0.3) < 1e-12


def test_neutrality_and_totals():
    lmv, smv, gmv, nmv = long_short_totals([100.0, 50.0, -80.0])
    assert (lmv, smv, gmv, nmv) == (150.0, 80.0, 230.0, 70.0)
    assert abs(p_neutrality(lmv, smv) - abs(70 / 230)) < 1e-12


def test_netting_mixed_long_short_same_name():
    common = dict(
        input_ticker="AAPL",
        canonical_id="AAPL.US",
        market="US",
        exchange="US",
        exchange_region="United States",
        trading_currency="USD",
        requested_as_of=date(2026, 11, 20),
        used_as_of=date(2026, 11, 20),
        close=100.0,
        adv20=1000.0,
        adv60=2000.0,
        vol20=0.2,
        vol60=0.25,
        vol_price_adjust="unadjusted",
        shares_outstanding=1_000_000.0,
        shares_outstanding_as_of="2026-11-20",
        shares_outstanding_source="test",
        shares_outstanding_is_historical=True,
        mkt_cap=1_000_000 * 100.0,
        mkt_cap_currency="USD",
        mkt_cap_as_of="2026-11-20",
        mkt_cap_source="test",
        mkt_cap_is_historical=True,
        hist_source="test",
        status="ok",
    )
    lots = [
        NameMetrics(lot_id="L1", side="long", quantity=1000, signed_shares=1000, signed_mv=100_000, **common),
        NameMetrics(lot_id="L2", side="short", quantity=200, signed_shares=-200, signed_mv=-20_000, **common),
    ]
    underlyings = _aggregate_underlyings(lots)
    _apply_underlying_ratios(lots, underlyings)
    assert len(underlyings) == 1
    u = underlyings[0]
    assert u.net_signed_shares == 800
    assert u.abs_net_shares == 800
    assert u.signed_mv == 80_000
    assert abs(u.s_lq_days20 - 800 / 1000) < 1e-12
    assert abs(u.s_lq_days60 - 800 / 2000) < 1e-12
    assert abs(u.s_ownership - 800 / 1_000_000) < 1e-12
    assert lots[0].s_lq_days20 == u.s_lq_days20


def test_portfolio_metrics_are_per_currency_only():
    def row(cid, ccy, region, signed_mv, cap, vol):
        return UnderlyingMetrics(
            canonical_id=cid,
            market="US" if ccy == "USD" else ("HK" if ccy == "HKD" else "CN"),
            exchange="US",
            exchange_region=region,
            trading_currency=ccy,
            net_signed_shares=1,
            abs_net_shares=1,
            used_as_of=date(2026, 11, 20),
            close=1,
            signed_mv=signed_mv,
            adv20=1,
            adv60=1,
            adv20_error=None,
            adv60_error=None,
            vol20=vol,
            vol60=vol,
            vol_price_adjust="unadjusted",
            price_source="test",
            vol_source="test",
            s_lq_days20=1,
            s_lq_days60=1,
            s_ownership=0,
            shares_outstanding=1,
            shares_outstanding_as_of="2026-11-20",
            shares_outstanding_source="test",
            shares_outstanding_is_historical=True,
            mkt_cap=cap,
            mkt_cap_currency=ccy,
            mkt_cap_as_of="2026-11-20",
            mkt_cap_source="test",
            mkt_cap_is_historical=True,
            lot_count=1,
            status="ok",
        )

    usd = [row("AAPL.US", "USD", "United States", 100, 400, 0.2),
           row("MSFT.US", "USD", "United States", -50, 600, 0.4)]
    hkd = [row("00700.HK", "HKD", "Hong Kong", -200, 1000, 0.3)]
    usd_book = metrics_for_currency_book(usd, "USD")
    hkd_book = metrics_for_currency_book(hkd, "HKD")
    # USD: weights 0.4 / 0.6, P = 0.4*100 + 0.6*(-50) = 10
    assert abs(usd_book.p_ls_weighted_mkt_cap - 10) < 1e-12
    # abs-MV weights 100 and 50 -> vol = (100*0.2 + 50*0.4)/150 = 0.2666...
    assert abs(usd_book.p_ls_weighted_vol - (20 + 20) / 150) < 1e-12
    assert abs(usd_book.p_neutrality - abs(50 / 150)) < 1e-12
    assert usd_book.lmv == 100 and usd_book.smv == 50
    # HKD book is independent; we never add USD+HKD
    assert hkd_book.smv == 200 and hkd_book.lmv == 0
    assert hkd_book.p_ls_weighted_mkt_cap == -200
    assert hkd_book.p_neutrality == 1.0


def test_liquidity_and_ownership_helpers():
    assert liquidity_days(800, 400) == 2
    assert ownership_ratio(50, 200) == 0.25
    assert signed_market_value(-10, 3.5) == -35
    assert liquidity_days(10, 0) is None


def test_adv_maps_chinese_volume_and_converts_lots():
    from get_portfolio.metrics import average_daily_share_volume, liquidity_days

    # 20 days of A-share-style 手 volume; amount ≈ volume×100×close so lots are detected.
    n = 25
    dates = pd.bdate_range("2026-10-01", periods=n)
    close = np.full(n, 10.0)
    lots = np.full(n, 50.0)  # 50 手 = 5_000 shares
    amount = lots * 100.0 * close
    hist = pd.DataFrame({"date": dates, "收盘": close, "成交量": lots, "成交额": amount})
    as_of = dates[-1].date()
    adv = average_daily_share_volume(hist, as_of, 20)
    assert abs(adv - 5000.0) < 1e-8
    assert abs(liquidity_days(10_000, adv) - 2.0) < 1e-12


def test_adv_skips_nan_volume_and_errors_when_too_few_valid():
    from get_portfolio.metrics import average_daily_share_volume

    n = 25
    dates = pd.bdate_range("2026-10-01", periods=n)
    vol = np.full(n, 1000.0)
    vol[-5:] = np.nan  # 5 missing in a 20-day window still leaves 15 valid (>= 16? 0.8*20=16)
    # 15 valid < 16 required -> error
    hist = pd.DataFrame({"date": dates, "close": 10.0, "volume": vol})
    as_of = dates[-1].date()
    try:
        average_daily_share_volume(hist, as_of, 20)
        raise AssertionError("expected ADV to fail with too few valid days")
    except ValueError as exc:
        assert "valid share-volume days" in str(exc)

    vol2 = np.full(n, 1000.0)
    vol2[-2:] = np.nan  # 18 valid >= 16
    hist2 = pd.DataFrame({"date": dates, "close": 10.0, "volume": vol2})
    notes: list[str] = []
    adv = average_daily_share_volume(hist2, as_of, 20, notes=notes)
    assert abs(adv - 1000.0) < 1e-12
    assert any("skipped 2" in n for n in notes)


def test_adv_infers_volume_from_amount_over_close():
    from get_portfolio.metrics import average_daily_share_volume

    n = 25
    dates = pd.bdate_range("2026-10-01", periods=n)
    close = np.full(n, 8.0)
    amount = np.full(n, 8000.0)  # implies 1000 shares
    hist = pd.DataFrame({"date": dates, "close": close, "成交额": amount})
    adv = average_daily_share_volume(hist, dates[-1].date(), 20)
    assert abs(adv - 1000.0) < 1e-8


def test_ldays_is_abs_net_shares_over_adv():
    from get_portfolio.metrics import liquidity_days

    assert abs(liquidity_days(800, 400) - 2) < 1e-12
    assert liquidity_days(10, 0) is None
    assert liquidity_days(10, None) is None
