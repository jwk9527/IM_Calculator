"""Central parameters for portfolio fetch and metrics. Change values here, not at call sites."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = PROJECT_ROOT / "data" / "cache"

ADV_WINDOW_SHORT = 20
ADV_WINDOW_LONG = 60
VOL_WINDOW_SHORT = 20
VOL_WINDOW_LONG = 60
ANNUALIZATION_FACTOR = 252
# Sample standard deviation of log returns (ddof=1). Documented in the README appendix.
VOL_STDEV_DDOF = 1

# Need 60 volume observations plus one prior close for 60 log returns, plus holiday slack.
HISTORY_LOOKBACK_TRADING_DAYS = 90
HISTORY_CALENDAR_BUFFER_DAYS = 180

FETCH_RETRIES = 3
FETCH_RETRY_BACKOFF_SECONDS = 1.5

# Baidu_resources, "Market value 总市值" is quoted in (1e8) of the listing's trading currency.
MARKET_CAP_YI_TO_UNITS = 100_000_000

# SEC company-facts / tickers require a descriptive User-Agent (no API key).
SEC_USER_AGENT = "Calc_IM_beta_v1/0.1 (local equity portfolio research tool)"

# Official close and ADV use unadjusted prices/volumes. Volatility prefers forward-adjusted
# closes when the window is valid (all positive prices); otherwise it falls back to unadjusted.
CLOSE_ADJUST = ""
VOL_ADJUST_PREFERRED = "qfq"

MARKET_UNIVERSE = ("US", "HK", "CN")

# Exchange region and trading currency of the *listing*. This is not a contract/reporting
# currency assumption and is never used to convert position values.
MARKET_META = {
    "US": {
        "exchange_region": "United States",
        "trading_currency": "USD",
        "exchange_name": "US (NYSE/Nasdaq/etc.)",
    },
    "HK": {
        "exchange_region": "Hong Kong",
        "trading_currency": "HKD",
        "exchange_name": "HKEX",
    },
    "CN": {
        "exchange_region": "China",
        "trading_currency": "CNY",
        "exchange_name": "SSE/SZSE",
    },
}

# A-share numeric code → listing venue. 4/8 = BSE, accepted but not a primary target.
A_SHARE_EXCHANGE_BY_FIRST_DIGIT = {
    "0": "SZ",
    "2": "SZ",
    "3": "SZ",
    "6": "SH",
    "9": "SH",
    "4": "BJ",
    "8": "BJ",
}

SINA_A_SHARE_PREFIX = {"SH": "sh", "SZ": "sz", "BJ": "bj"}

# ADV: skip NaN volume days; require at least this many valid observations in the window.
ADV_MIN_VALID_FRACTION = 0.8
ADV_MIN_VALID_DAYS_FLOOR = 10
