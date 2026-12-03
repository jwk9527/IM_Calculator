from datetime import date
import pandas as pd
import pytest

from get_portfolio.config import MARKET_CAP_YI_TO_UNITS
from get_portfolio.fetch import SizeSnapshot, _size_us
from get_portfolio.sources.us_size import (
    implied_shares,
    market_cap_from_shares,
    parse_nasdaq_summary_shares,
    pick_sec_shares_record,
)
from get_portfolio.tickers import parse_ticker


AS_OF = date(2026, 11, 20)
AAPL_SEC_SHARES = 14_532_182_000
AAPL_CLOSE = 342.56
AAPL_SEC_CAP = AAPL_SEC_SHARES * AAPL_CLOSE

# Compact 10-K/10-Q style series used to pin the as-of selection rule.
SEC_ROWS = [
    {"end": "2026-07-17", "val": 14_594_180_000, "filed": "2026-07-31", "form": "10-Q", "accn": "a"},
    {"end": "2026-10-23", "val": 14_532_182_000, "filed": "2026-11-03", "form": "10-K", "accn": "b"},
    # Look-ahead row: must not be used for as-of 2026-11-20.
    {"end": "2027-01-16", "val": 14_400_000_000, "filed": "2027-01-30", "form": "10-Q", "accn": "c"},
]


def _aapl():
    return parse_ticker("AAPL", "US")


def test_pick_sec_shares_uses_last_filed_on_or_before_as_of():
    point = pick_sec_shares_record(SEC_ROWS, AS_OF, tag="dei:EntityCommonStockSharesOutstanding")
    assert point is not None
    assert point.shares == AAPL_SEC_SHARES
    assert point.end == "2026-10-23"
    assert point.filed == "2026-11-03"
    assert point.form == "10-K"


def test_pick_sec_shares_does_not_look_ahead_to_unfiled_10k():
    # 10-K for 2026-10-23 is filed 2026-11-03, so an earlier as-of must use the prior 10-Q.
    point = pick_sec_shares_record(SEC_ROWS, date(2026, 10, 30), tag="dei:EntityCommonStockSharesOutstanding")
    assert point is not None
    assert point.shares == 14_594_180_000
    assert point.end == "2026-07-17"
    assert point.filed == "2026-07-31"


def test_market_cap_is_shares_times_unadjusted_close():
    cap = market_cap_from_shares(AAPL_SEC_SHARES, AAPL_CLOSE)
    assert cap == pytest.approx(4_978_144_265_920.0)
    assert cap == AAPL_SEC_SHARES * AAPL_CLOSE


def test_baidu_yi_units_and_implied_shares_from_prior_session():
    # Baidu quotes 总市值 in 亿. AAPL 2026-11-17 = 51140.20 亿 USD.
    baidu_yi = 51140.20
    baidu_cap = baidu_yi * MARKET_CAP_YI_TO_UNITS
    assert baidu_cap == pytest.approx(5_114_020_000_000.0)
    close_1117 = 351.91
    shares = implied_shares(baidu_cap, close_1117)
    # Within rounding of two-decimal 亿 vs. the SEC share count.
    assert shares == pytest.approx(AAPL_SEC_SHARES, rel=1e-7, abs=1000)
    asof_cap = market_cap_from_shares(shares, AAPL_CLOSE)
    assert asof_cap == pytest.approx(AAPL_SEC_CAP, rel=1e-7)


def test_nasdaq_summary_parses_market_cap_and_implies_shares():
    payload = {
        "data": {
            "summaryData": {
                "MarketCap": {"label": "Market Cap", "value": "5,100,069,272,900"},
                "PreviousClose": {"label": "Previous Close", "value": "$350.95"},
            }
        }
    }
    cap, prev, shares = parse_nasdaq_summary_shares(payload)
    assert cap == 5_100_069_272_900.0
    assert prev == 350.95
    assert shares == pytest.approx(AAPL_SEC_SHARES)


def test_size_us_labels_sec_shares_times_asof_close(monkeypatch):
    parsed = _aapl()
    history = pd.DataFrame({
        "date": [pd.Timestamp("2026-11-17"), pd.Timestamp("2026-11-20")],
        "close": [351.91, AAPL_CLOSE],
    })
    sec_point = pick_sec_shares_record(SEC_ROWS, AS_OF, tag="dei:EntityCommonStockSharesOutstanding")

    monkeypatch.setattr("get_portfolio.fetch.fetch_sec_shares", lambda *a, **k: sec_point)

    def fail(*_a, **_k):
        raise AssertionError("baidu / nasdaq / yfinance must not run when SEC succeeds")

    monkeypatch.setattr("get_portfolio.fetch._baidu_mkt_cap", fail)
    monkeypatch.setattr("get_portfolio.fetch.fetch_nasdaq_latest_shares", fail)
    monkeypatch.setattr("get_portfolio.fetch._latest_yfinance_size", fail)

    snap = _size_us(parsed, AS_OF, AAPL_CLOSE, history, force=False)
    assert isinstance(snap, SizeSnapshot)
    assert snap.mkt_cap == pytest.approx(AAPL_SEC_CAP)
    assert snap.mkt_cap_currency == "USD"
    assert snap.mkt_cap_as_of == "2026-11-20"
    assert snap.mkt_cap_is_historical is True
    assert snap.mkt_cap_error is None
    assert snap.shares_outstanding == AAPL_SEC_SHARES
    assert snap.shares_outstanding_as_of == "2026-10-23"
    assert "2026-11-20" in snap.mkt_cap_source
    assert "2026-10-23" in snap.mkt_cap_source
    assert "filed 2026-11-03" in snap.mkt_cap_source
    assert "unadjusted close on 2026-11-20" in snap.mkt_cap_source
    assert any("not a daily shares series" in n for n in snap.notes)


def test_size_us_baidu_fallback_implies_shares_when_asof_point_missing(monkeypatch):
    parsed = _aapl()
    history = pd.DataFrame({
        "date": [pd.Timestamp("2026-11-17"), pd.Timestamp("2026-11-20")],
        "close": [351.91, AAPL_CLOSE],
    })
    baidu_cap = 51140.20 * MARKET_CAP_YI_TO_UNITS
    baidu_source = (
        "akshare.stock_us_valuation_baidu 总市值 on 2026-11-17 "
        f"(quoted in 亿; converted × {MARKET_CAP_YI_TO_UNITS:g} to listing-currency units)"
    )

    monkeypatch.setattr(
        "get_portfolio.fetch.fetch_sec_shares",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("SEC unavailable")),
    )
    monkeypatch.setattr(
        "get_portfolio.fetch._baidu_mkt_cap",
        lambda *a, **k: (baidu_cap, "2026-11-17", baidu_source),
    )
    monkeypatch.setattr(
        "get_portfolio.fetch.fetch_nasdaq_latest_shares",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("nasdaq should not run")),
    )

    snap = _size_us(parsed, AS_OF, AAPL_CLOSE, history, force=False)
    expected_shares = implied_shares(baidu_cap, 351.91)
    assert snap.mkt_cap == pytest.approx(expected_shares * AAPL_CLOSE)
    assert snap.mkt_cap_as_of == "2026-11-20"
    assert snap.mkt_cap_is_historical is True
    assert snap.mkt_cap_error is None
    assert "no as-of session point" in snap.mkt_cap_source
    assert "2026-11-17" in snap.mkt_cap_source
    assert "unadjusted close on 2026-11-20" in snap.mkt_cap_source
    assert snap.shares_outstanding_as_of == "2026-11-17"


def test_size_us_nasdaq_latest_shares_are_labeled_not_historical(monkeypatch):
    parsed = _aapl()
    monkeypatch.setattr(
        "get_portfolio.fetch.fetch_sec_shares",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("SEC down")),
    )
    monkeypatch.setattr("get_portfolio.fetch._baidu_mkt_cap", lambda *a, **k: None)
    monkeypatch.setattr(
        "get_portfolio.fetch.fetch_nasdaq_latest_shares",
        lambda *a, **k: (5_100_069_272_900.0, 350.95, float(AAPL_SEC_SHARES), "nasdaq official summary"),
    )

    snap = _size_us(parsed, AS_OF, AAPL_CLOSE, None, force=False)
    assert snap.mkt_cap == pytest.approx(AAPL_SEC_CAP)
    assert snap.mkt_cap_as_of == "2026-11-20"
    assert snap.mkt_cap_is_historical is False
    assert snap.shares_outstanding_is_historical is False
    assert snap.mkt_cap_error is None
    assert "LATEST shares" in snap.mkt_cap_source
    assert "not historical" in snap.mkt_cap_source.lower() or "LATEST" in snap.mkt_cap_source


def test_size_us_sets_mkt_cap_error_when_all_sources_fail(monkeypatch):
    parsed = _aapl()
    monkeypatch.setattr(
        "get_portfolio.fetch.fetch_sec_shares",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("SEC 403")),
    )
    monkeypatch.setattr("get_portfolio.fetch._baidu_mkt_cap", lambda *a, **k: None)
    monkeypatch.setattr(
        "get_portfolio.fetch.fetch_nasdaq_latest_shares",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("Nasdaq timeout")),
    )
    monkeypatch.setattr(
        "get_portfolio.fetch._latest_yfinance_size",
        lambda *a, **k: {},
    )

    snap = _size_us(parsed, AS_OF, AAPL_CLOSE, None, force=False)
    assert snap.mkt_cap is None
    assert snap.mkt_cap_error is not None
    assert "AAPL.US" in snap.mkt_cap_error
    assert "SEC 403" in snap.mkt_cap_error
    assert "Nasdaq timeout" in snap.mkt_cap_error
    assert "baidu" in snap.mkt_cap_error.lower()
