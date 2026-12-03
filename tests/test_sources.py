from datetime import date

import pandas as pd

from get_portfolio.sources.base import history_is_sufficient, normalize_ohlcv
from get_portfolio.sources.chain import SOURCE_ORDER


def test_us_hk_fall_back_order():
    assert SOURCE_ORDER["US"][0] == "akshare"
    assert "eastmoney" in SOURCE_ORDER["US"]
    assert "nasdaq" in SOURCE_ORDER["US"]
    assert SOURCE_ORDER["US"].index("eastmoney") < SOURCE_ORDER["US"].index("yfinance")
    assert SOURCE_ORDER["HK"][0] == "akshare"
    assert SOURCE_ORDER["HK"][1] == "eastmoney"
    assert "tencent" in SOURCE_ORDER["HK"]
    assert SOURCE_ORDER["CN"][0] == "akshare"
    assert "eastmoney" in SOURCE_ORDER["CN"]
    assert "stooq" not in SOURCE_ORDER["CN"]


def test_history_sufficiency_rejects_short_or_future_only():
    as_of = date(2026, 11, 20)
    short = pd.DataFrame({
        "date": pd.bdate_range("2026-11-10", periods=5),
        "close": [1, 2, 3, 4, 5],
        "volume": [10] * 5,
    })
    ok, reason = history_is_sufficient(short, as_of, min_trading_days=61)
    assert not ok and "only" in reason

    future = pd.DataFrame({
        "date": [pd.Timestamp("2026-11-27")],
        "close": [1.0],
        "volume": [10],
    })
    ok, reason = history_is_sufficient(future, as_of, min_trading_days=1)
    assert not ok and "no bars" in reason


def test_normalize_chinese_columns():
    raw = pd.DataFrame({
        "日期": ["2026-11-20"],
        "收盘": [10.5],
        "成交量": [1000],
    })
    out = normalize_ohlcv(raw)
    assert list(out.columns[:3]) == ["date", "close", "volume"]
    assert float(out.iloc[0]["close"]) == 10.5
