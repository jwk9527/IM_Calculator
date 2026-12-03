"""Dataclasses for Method_1_GS_1806 (and future rule results)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import date, datetime
from typing import Any


def _parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _from_dict(cls, payload: dict[str, Any]):
    allowed = {f.name for f in fields(cls)}
    data = {k: v for k, v in (payload or {}).items() if k in allowed}
    for key in ("used_as_of", "requested_as_of"):
        if key in data:
            data[key] = _parse_date(data[key])
    return cls(**data)


@dataclass
class M1NameResult:
    canonical_id: str
    market: str
    exchange_region: str
    trading_currency: str
    residual_side: str | None  # long / short / flat
    net_signed_shares: float
    abs_net_shares: float
    used_as_of: date | None
    close: float | None
    market_value: float | None
    adv60: float | None
    l_days: float | None
    s_lq_days60: float | None
    market_class: str | None
    market_label: str | None
    mdr_rate: float | None
    mdr_amount: float | None
    lr_lt_1: float | None
    lr_lt_5: float | None
    lr_lt_10: float | None
    lr_lt_30: float | None
    lr_gt_30: float | None
    lr_ttl: float | None
    im: float | None
    im_pct_of_mv: float | None
    status: str = "ok"
    error: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if self.used_as_of is not None:
            payload["used_as_of"] = self.used_as_of.isoformat()
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "M1NameResult":
        return _from_dict(cls, payload)


@dataclass
class M1CurrencyTotal:
    trading_currency: str
    n_names: int
    n_ok: int
    n_error: int
    market_value_total: float | None
    mdr_total: float | None
    lr_ttl_total: float | None
    im_total: float | None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "M1CurrencyTotal":
        return _from_dict(cls, payload)


@dataclass
class M1Result:
    method_id: str
    names: list[M1NameResult]
    by_currency: dict[str, M1CurrencyTotal]
    mixed_currency: bool
    currencies: list[str]
    parameters: dict[str, Any]
    cross_currency_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "method_id": self.method_id,
            "names": [x.to_dict() for x in self.names],
            "by_currency": {k: v.to_dict() for k, v in self.by_currency.items()},
            "mixed_currency": self.mixed_currency,
            "currencies": list(self.currencies),
            "parameters": self.parameters,
            "cross_currency_note": self.cross_currency_note,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "M1Result":
        return cls(
            method_id=payload["method_id"],
            names=[M1NameResult.from_dict(x) for x in payload.get("names") or []],
            by_currency={
                k: M1CurrencyTotal.from_dict(v)
                for k, v in (payload.get("by_currency") or {}).items()
            },
            mixed_currency=bool(payload.get("mixed_currency")),
            currencies=list(payload.get("currencies") or []),
            parameters=dict(payload.get("parameters") or {}),
            cross_currency_note=payload.get("cross_currency_note") or "",
        )
