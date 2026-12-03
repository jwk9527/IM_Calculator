"""non-FX-adjusted_Combined_Req: per-currency and per-name IM vs market value.

No FX conversion. Combined Requirement is the sum of per-name Default_Margin_Req
in one listing trading currency. Currency market value is shown both as NMV
(sum of signed_mv) and GMV (sum of abs(signed_mv)), because a long-short book
in one currency is misleading if only the net is used.

Name-level percentage uses IM / abs(signed_mv) so shorts are not negative %.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from get_portfolio.models import PortfolioResult, UnderlyingMetrics
from rule_match.models import M1NameResult, M1Result

SECTION_TITLE = "non-FX-adjusted_Combined_Req"


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None:
        return None
    if denominator == 0:
        return None
    return float(numerator) / float(denominator)


@dataclass
class NameCombinedReq:
    trading_currency: str
    canonical_id: str
    residual_side: str | None
    signed_mv: float | None
    abs_signed_mv: float | None
    default_margin_req: float | None
    im_vs_abs_signed_mv: float | None
    status: str
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CurrencyCombinedReq:
    trading_currency: str
    combined_req: float | None
    nmv: float | None
    gmv: float | None
    combined_req_vs_gmv: float | None
    combined_req_vs_nmv: float | None
    n_names: int
    n_ok: int
    names: list[NameCombinedReq] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["names"] = [n.to_dict() for n in self.names]
        return payload


@dataclass
class CombinedReqResult:
    title: str
    by_currency: list[CurrencyCombinedReq]
    mixed_currency: bool
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "by_currency": [c.to_dict() for c in self.by_currency],
            "mixed_currency": self.mixed_currency,
            "note": self.note,
        }


def _signed_mv_map(portfolio: PortfolioResult) -> dict[str, UnderlyingMetrics]:
    return {u.canonical_id: u for u in portfolio.underlyings}


def _name_row(m1_name: M1NameResult, underlying: UnderlyingMetrics | None) -> NameCombinedReq:
    signed_mv = underlying.signed_mv if underlying is not None else None
    abs_mv = None if signed_mv is None else abs(signed_mv)
    im = m1_name.im if m1_name.status == "ok" else None
    return NameCombinedReq(
        trading_currency=m1_name.trading_currency,
        canonical_id=m1_name.canonical_id,
        residual_side=m1_name.residual_side,
        signed_mv=signed_mv,
        abs_signed_mv=abs_mv,
        default_margin_req=im,
        im_vs_abs_signed_mv=_ratio(im, abs_mv),
        status=m1_name.status,
        error=m1_name.error,
    )


def build_combined_req(portfolio: PortfolioResult, m1: M1Result) -> CombinedReqResult:
    """Build the non-FX-adjusted Combined Requirement comparison from step-1 + M1."""
    by_id = _signed_mv_map(portfolio)
    grouped: dict[str, list[M1NameResult]] = {}
    for name in m1.names:
        grouped.setdefault(name.trading_currency or "", []).append(name)

    books: list[CurrencyCombinedReq] = []
    for ccy in sorted(grouped):
        rows = [_name_row(n, by_id.get(n.canonical_id)) for n in grouped[ccy]]
        rows.sort(key=lambda r: r.canonical_id)
        ok = [r for r in rows if r.status == "ok" and r.default_margin_req is not None]
        combined = float(sum(r.default_margin_req for r in ok)) if ok else None
        # Currency MV uses every underlying in this currency (long-short net vs gross).
        nmv_vals = [r.signed_mv for r in rows if r.signed_mv is not None]
        gmv_vals = [r.abs_signed_mv for r in rows if r.abs_signed_mv is not None]
        nmv = float(sum(nmv_vals)) if nmv_vals else None
        gmv = float(sum(gmv_vals)) if gmv_vals else None
        notes: list[str] = []
        missing = [r.canonical_id for r in rows if r.signed_mv is None]
        if missing:
            notes.append(f"{ccy}: no signed_mv for {', '.join(missing)}.")
        excluded = [r.canonical_id for r in rows if r.status != "ok" or r.default_margin_req is None]
        if excluded:
            notes.append(
                f"{ccy}: Combined_Req excludes {', '.join(excluded)} (no IM)."
            )
        books.append(
            CurrencyCombinedReq(
                trading_currency=ccy,
                combined_req=combined,
                nmv=nmv,
                gmv=gmv,
                combined_req_vs_gmv=_ratio(combined, gmv),
                combined_req_vs_nmv=_ratio(combined, nmv),
                n_names=len(rows),
                n_ok=len(ok),
                names=rows,
                notes=notes,
            )
        )
    currencies = [c.trading_currency for c in books if c.trading_currency]
    return CombinedReqResult(
        title=SECTION_TITLE,
        by_currency=books,
        mixed_currency=len(currencies) > 1,
        note=(
            "No FX conversion. Combined_Req is the sum of per-name Default_Margin_Req "
            "in one listing trading currency. GMV = Σ|signed_mv|; NMV = Σ signed_mv. "
            "Primary coverage is Combined_Req / GMV. Combined_Req / NMV is also shown "
            "(signed; omitted if NMV is 0). Per-name percentage is IM / |signed_mv|."
        ),
    )


def currency_rows(result: CombinedReqResult) -> list[dict[str, Any]]:
    rows = []
    for book in result.by_currency:
        rows.append(
            {
                "trading_currency": book.trading_currency,
                "Combined_Req": book.combined_req,
                "GMV": book.gmv,
                "Combined_Req_vs_GMV": book.combined_req_vs_gmv,
                "NMV": book.nmv,
                "Combined_Req_vs_NMV": book.combined_req_vs_nmv,
                "n_names": book.n_names,
                "n_ok": book.n_ok,
                "notes": " | ".join(book.notes),
            }
        )
    return rows


def name_rows(result: CombinedReqResult) -> list[dict[str, Any]]:
    rows = []
    for book in result.by_currency:
        for name in book.names:
            rows.append(
                {
                    "trading_currency": name.trading_currency,
                    "canonical_id": name.canonical_id,
                    "residual_side": name.residual_side,
                    "signed_mv": name.signed_mv,
                    "Default_Margin_Req": name.default_margin_req,
                    "IM_vs_abs_signed_mv": name.im_vs_abs_signed_mv,
                    "status": name.status,
                    "error": name.error,
                }
            )
    return rows
