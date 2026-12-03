from get_portfolio.tickers import parse_ticker


def test_us_forms():
    a = parse_ticker("AAPL")
    b = parse_ticker("AAPL.US")
    assert a.canonical_id == b.canonical_id == "AAPL.US"
    assert a.exchange_region == "United States"
    assert a.trading_currency == "USD"
    assert a.yfinance_symbol == "AAPL"
    assert a.stooq_symbol == "aapl.us"


def test_hk_padding():
    ids = {parse_ticker(x).canonical_id for x in ("00700.HK", "0700.HK", "700.HK", "700")}
    assert ids == {"00700.HK"}
    p = parse_ticker("700.HK")
    assert p.exchange_region == "Hong Kong"
    assert p.trading_currency == "HKD"
    assert p.yfinance_symbol == "0700.HK"
    assert p.stooq_symbol == "0700.hk"
    assert p.sina_symbol == "00700"


def test_a_share_venues():
    sh = parse_ticker("600519.SH")
    ss = parse_ticker("600519.SS")
    assert sh.canonical_id == ss.canonical_id == "600519.SH"
    assert sh.exchange_region == "China" and sh.trading_currency == "CNY"
    assert sh.sina_symbol == "sh600519"
    sz = parse_ticker("000001.SZ")
    assert sz.canonical_id == "000001.SZ"
    assert sz.sina_symbol == "sz000001"
    inferred = parse_ticker("600519", "CN")
    assert inferred.canonical_id == "600519.SH"


def test_market_hint_conflict():
    try:
        parse_ticker("AAPL.US", "HK")
    except ValueError as exc:
        assert "suffix implies" in str(exc)
    else:
        raise AssertionError("expected conflict")
