"""Parse common US / HK / A-share ticker spellings into a canonical listing id."""

from __future__ import annotations

import re
from dataclasses import dataclass

from get_portfolio.config import (
    A_SHARE_EXCHANGE_BY_FIRST_DIGIT,
    MARKET_META,
    MARKET_UNIVERSE,
)

_SUFFIX_TO_MARKET = {
    "US": "US",
    "NASDAQ": "US",
    "NYSE": "US",
    "AMEX": "US",
    "HK": "HK",
    "HKG": "HK",
    "HKEX": "HK",
    "SH": "CN",
    "SS": "CN",  # Yahoo Finance Shanghai
    "SHA": "CN",
    "SZ": "CN",
    "SHE": "CN",
    "SZSE": "CN",
    "BJ": "CN",
    "BSE": "CN",
}

# Trailing venue suffix, e.g. 00700.HK, 600519.SH, AAPL.US, 000001.SS
_SUFFIX_RE = re.compile(
    r"^(?P<body>.+?)\.(?P<suffix>US|NASDAQ|NYSE|AMEX|HK|HKG|HKEX|SH|SS|SHA|SZ|SHE|SZSE|BJ|BSE)$",
    re.IGNORECASE,
)
_DIGITS_RE = re.compile(r"^(\d{1,6})$")


@dataclass(frozen=True)
class ParsedTicker:
    raw: str
    market: str  # US / HK / CN
    symbol: str  # AAPL, 00700, 600519
    exchange: str  # US / HKEX / SH / SZ / BJ
    exchange_region: str
    trading_currency: str
    canonical_id: str  # AAPL.US, 00700.HK, 600519.SH
    sina_symbol: str

    @property
    def underlying_key(self) -> str:
        return self.canonical_id

    @property
    def yfinance_symbol(self) -> str:
        """Yahoo Finance spelling: AAPL, BRK-B, 0700.HK, 600519.SS, 000001.SZ."""
        if self.market == "US":
            return self.symbol.replace(".", "-")
        if self.market == "HK":
            return f"{int(self.symbol):04d}.HK"
        suffix = {"SH": "SS", "SZ": "SZ", "BJ": "BJ"}[self.exchange]
        return f"{self.symbol}.{suffix}"

    @property
    def stooq_symbol(self) -> str:
        """Stooq daily CSV spelling: aapl.us, 0700.hk, 600519.ss."""
        if self.market == "US":
            return f"{self.symbol.replace('.', '-').lower()}.us"
        if self.market == "HK":
            return f"{int(self.symbol):04d}.hk"
        suffix = {"SH": "ss", "SZ": "sz", "BJ": "bj"}[self.exchange]
        return f"{self.symbol}.{suffix}"


def parse_ticker(raw: str, market_hint: str | None = None) -> ParsedTicker:
    """Accept AAPL, AAPL.US, 00700.HK / 0700.HK / 700.HK, 000001.SZ, 600000.SH, 000001.SS."""
    if raw is None or not str(raw).strip():
        raise ValueError("Ticker is empty.")
    text = str(raw).strip().upper().replace(" ", "")
    text = text.replace("/", ".")
    hint = _normalize_market_hint(market_hint)

    suffix_market = None
    exchange_from_suffix = None
    body = text
    match = _SUFFIX_RE.match(text)
    if match:
        body = match.group("body")
        suffix = match.group("suffix").upper()
        suffix_market = _SUFFIX_TO_MARKET[suffix]
        exchange_from_suffix = _exchange_from_suffix(suffix)
        if hint and hint != suffix_market:
            raise ValueError(
                f"Ticker {raw!r} suffix implies market {suffix_market}, "
                f"but market={hint} was selected."
            )

    market = suffix_market or hint or _infer_market(body)
    if market not in MARKET_UNIVERSE:
        raise ValueError(f"Unsupported market {market!r} for ticker {raw!r}.")

    if market == "HK":
        symbol = _normalize_hk(body)
        exchange = "HKEX"
        canonical = f"{symbol}.HK"
        sina_symbol = symbol
    elif market == "CN":
        symbol, exchange = _normalize_a_share(body, exchange_from_suffix)
        canonical = f"{symbol}.{exchange}"
        prefix = {"SH": "sh", "SZ": "sz", "BJ": "bj"}[exchange]
        sina_symbol = f"{prefix}{symbol}"
    else:
        symbol = _normalize_us(body)
        exchange = "US"
        canonical = f"{symbol}.US"
        sina_symbol = symbol

    meta = MARKET_META[market]
    return ParsedTicker(
        raw=str(raw).strip(),
        market=market,
        symbol=symbol,
        exchange=exchange,
        exchange_region=meta["exchange_region"],
        trading_currency=meta["trading_currency"],
        canonical_id=canonical,
        sina_symbol=sina_symbol,
    )


def _normalize_market_hint(hint: str | None) -> str | None:
    if hint is None or str(hint).strip() == "":
        return None
    key = str(hint).strip().upper()
    aliases = {
        "US": "US",
        "USA": "US",
        "UNITED STATES": "US",
        "HK": "HK",
        "HKG": "HK",
        "HONG KONG": "HK",
        "CN": "CN",
        "CH": "CN",
        "A": "CN",
        "A-SHARE": "CN",
        "ASHARE": "CN",
        "CNY": "CN",
        "CHINA": "CN",
    }
    if key not in aliases:
        raise ValueError(f"Unknown market hint {hint!r}. Use US, HK, or CN (A-share).")
    return aliases[key]


def _infer_market(body: str) -> str:
    digits = body
    if _DIGITS_RE.match(digits):
        if len(digits) == 6:
            return "CN"
        return "HK"
    return "US"


def _normalize_hk(body: str) -> str:
    digits = body.replace(".HK", "")
    if not _DIGITS_RE.match(digits) or len(digits) > 5:
        raise ValueError(
            f"HK ticker {body!r} should be 1–5 digits, e.g. 00700.HK, 0700.HK, or 700.HK."
        )
    return digits.zfill(5)


def _normalize_a_share(body: str, exchange_from_suffix: str | None) -> tuple[str, str]:
    digits = re.sub(r"\D", "", body)
    if not re.fullmatch(r"\d{6}", digits):
        raise ValueError(
            f"A-share ticker {body!r} should be 6 digits, e.g. 000001.SZ or 600519.SH."
        )
    if exchange_from_suffix in {"SH", "SZ", "BJ"}:
        exchange = exchange_from_suffix
    else:
        exchange = A_SHARE_EXCHANGE_BY_FIRST_DIGIT.get(digits[0])
        if exchange is None:
            raise ValueError(f"Cannot infer SSE/SZSE/BSE venue from A-share code {digits}.")
    return digits, exchange


def _normalize_us(body: str) -> str:
    symbol = body.replace("-", ".")  # BRK-B -> BRK.B (Sina often accepts BRK.B or BRK-B)
    if not re.fullmatch(r"[A-Z0-9]+(?:[.\-][A-Z0-9]+)?", symbol):
        raise ValueError(f"Unsupported US ticker spelling {body!r}.")
    return symbol


def _exchange_from_suffix(suffix: str) -> str | None:
    suffix = suffix.upper()
    if suffix in {"SH", "SS", "SHA"}:
        return "SH"
    if suffix in {"SZ", "SHE", "SZSE"}:
        return "SZ"
    if suffix in {"BJ", "BSE"}:
        return "BJ"
    if suffix in {"HK", "HKG", "HKEX"}:
        return "HKEX"
    if suffix in {"US", "NASDAQ", "NYSE", "AMEX"}:
        return "US"
    return None
