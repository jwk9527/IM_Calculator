"""Dataclasses for portfolio inputs and fetch/metric results."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict, fields
from datetime import date, datetime
from typing import Any, TypeVar


T = TypeVar("T")


def _parse_date_value(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _dataclass_from_dict(cls: type[T], payload: dict[str, Any]) -> T:
    allowed = {f.name for f in fields(cls)}
    data = {k: v for k, v in (payload or {}).items() if k in allowed}
    for key, val in list(data.items()):
        if key.endswith("as_of") or key in {"requested_as_of", "used_as_of"}:
            # ISO date strings; leave non-date source labels (mkt_cap_as_of may be a date or a 'latest…' string)
            if key in {"requested_as_of", "used_as_of"}:
                data[key] = _parse_date_value(val)
    return cls(**data)



@dataclass
class PositionInput:
    ticker: str
    quantity: float
    side: str  # long / short
    market: str | None = None
    lot_id: str | None = None

    def __post_init__(self) -> None:
        self.ticker = str(self.ticker).strip()
        self.side = str(self.side).strip().lower()
        if self.side in {"l", "long", "buy", "b"}:
            self.side = "long"
        elif self.side in {"s", "short", "sell"}:
            self.side = "short"
        else:
            raise ValueError(f"Side must be long or short, got {self.side!r}.")
        qty = float(self.quantity)
        if qty < 0:
            raise ValueError("Quantity Q must be >= 0 (use side for long/short).")
        self.quantity = qty
        if self.market is not None and str(self.market).strip() == "":
            self.market = None

    @property
    def signed_shares(self) -> float:
        sign = 1.0 if self.side == "long" else -1.0
        return sign * self.quantity


@dataclass
class NameMetrics:
    """One row per *lot* after fetch; liquidity/ownership also copied from the underlying net."""

    lot_id: str
    input_ticker: str
    canonical_id: str
    market: str
    exchange: str
    exchange_region: str
    trading_currency: str
    side: str
    quantity: float
    signed_shares: float
    requested_as_of: date
    used_as_of: date | None = None
    close: float | None = None
    signed_mv: float | None = None
    adv20: float | None = None
    adv60: float | None = None
    adv20_error: str | None = None
    adv60_error: str | None = None
    vol20: float | None = None
    vol60: float | None = None
    vol_price_adjust: str | None = None
    price_source: str | None = None
    vol_source: str | None = None
    s_lq_days20: float | None = None
    s_lq_days60: float | None = None
    s_ownership: float | None = None
    net_signed_shares: float | None = None
    abs_net_shares: float | None = None
    shares_outstanding: float | None = None
    shares_outstanding_as_of: str | None = None
    shares_outstanding_source: str | None = None
    shares_outstanding_is_historical: bool | None = None
    mkt_cap: float | None = None
    mkt_cap_currency: str | None = None
    mkt_cap_as_of: str | None = None
    mkt_cap_source: str | None = None
    mkt_cap_is_historical: bool | None = None
    mkt_cap_error: str | None = None
    hist_source: str | None = None
    status: str = "ok"  # ok / error
    error: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "NameMetrics":
        return _dataclass_from_dict(cls, payload)


@dataclass
class UnderlyingMetrics:
    """Holdings aggregated by listing (canonical_id) before liquidity/ownership ratios."""

    canonical_id: str
    market: str
    exchange: str
    exchange_region: str
    trading_currency: str
    net_signed_shares: float
    abs_net_shares: float
    used_as_of: date | None
    close: float | None
    signed_mv: float | None
    adv20: float | None
    adv60: float | None
    adv20_error: str | None
    adv60_error: str | None
    vol20: float | None
    vol60: float | None
    vol_price_adjust: str | None
    price_source: str | None
    vol_source: str | None
    s_lq_days20: float | None
    s_lq_days60: float | None
    s_ownership: float | None
    shares_outstanding: float | None
    shares_outstanding_as_of: str | None
    shares_outstanding_source: str | None
    shares_outstanding_is_historical: bool | None
    mkt_cap: float | None
    mkt_cap_currency: str | None
    mkt_cap_as_of: str | None
    mkt_cap_source: str | None
    mkt_cap_is_historical: bool | None
    lot_count: int
    mkt_cap_error: str | None = None
    notes: list[str] = field(default_factory=list)
    status: str = "ok"
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UnderlyingMetrics":
        return _dataclass_from_dict(cls, payload)


@dataclass
class CurrencyBookMetrics:
    """Portfolio totals in a *single* listing trading currency. No FX conversion is applied."""

    trading_currency: str
    n_underlyings: int
    lmv: float | None
    smv: float | None
    gmv: float | None
    nmv: float | None
    p_ls_weighted_mkt_cap: float | None
    p_ls_weighted_vol: float | None  # headline = 60d
    p_ls_weighted_vol_20: float | None
    p_ls_weighted_vol_60: float | None
    p_neutrality: float | None
    excluded_from_weighted_mkt_cap: list[str] = field(default_factory=list)
    excluded_from_weighted_vol: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CurrencyBookMetrics":
        return _dataclass_from_dict(cls, payload)


@dataclass
class PortfolioResult:
    requested_as_of: date
    lots: list[NameMetrics]
    underlyings: list[UnderlyingMetrics]
    by_currency: dict[str, CurrencyBookMetrics]
    mixed_currency: bool
    currencies: list[str]
    parameters: dict[str, Any]
    cross_currency_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_as_of": self.requested_as_of.isoformat(),
            "lots": [x.to_dict() for x in self.lots],
            "underlyings": [x.to_dict() for x in self.underlyings],
            "by_currency": {k: v.to_dict() for k, v in self.by_currency.items()},
            "mixed_currency": self.mixed_currency,
            "currencies": list(self.currencies),
            "parameters": self.parameters,
            "cross_currency_note": self.cross_currency_note,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "PortfolioResult":
        return cls(
            requested_as_of=_parse_date_value(payload["requested_as_of"]) or date.min,
            lots=[NameMetrics.from_dict(x) for x in payload.get("lots") or []],
            underlyings=[UnderlyingMetrics.from_dict(x) for x in payload.get("underlyings") or []],
            by_currency={
                k: CurrencyBookMetrics.from_dict(v)
                for k, v in (payload.get("by_currency") or {}).items()
            },
            mixed_currency=bool(payload.get("mixed_currency")),
            currencies=list(payload.get("currencies") or []),
            parameters=dict(payload.get("parameters") or {}),
            cross_currency_note=payload.get("cross_currency_note") or "",
        )

