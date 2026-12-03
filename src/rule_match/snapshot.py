"""Save and reload a replayable step-1 (+ rule) snapshot. No market-data refetch."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from get_portfolio.config import PROJECT_ROOT
from get_portfolio.models import PortfolioResult
from rule_match.models import M1Result

USER_TZ = ZoneInfo("Asia/Shanghai")
OUTPUTS_DIR = PROJECT_ROOT / "data" / "outputs"


def _json_default(value: Any):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"Not JSON serializable: {type(value)!r}")


def default_run_dir(as_of: date, *, now: datetime | None = None) -> Path:
    stamp = (now or datetime.now(USER_TZ)).strftime("%Y%m%d_%H%M%S")
    return OUTPUTS_DIR / f"{stamp}_asof_{as_of.isoformat()}"


def _parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def portfolio_from_dict(payload: dict[str, Any]) -> PortfolioResult:
    """Rebuild a step-1 PortfolioResult from a saved JSON object."""
    return PortfolioResult.from_dict(payload)


def save_snapshot(
    portfolio: PortfolioResult,
    m1: M1Result | None = None,
    *,
    directory: str | Path | None = None,
    excel_name: str = "im_output.xlsx",
) -> Path:
    """Write a dated folder with step-1 JSON, optional M1 JSON, a manifest, and Excel.

    Returns the directory path. Excel is written into the same folder.
    """
    run_dir = Path(directory) if directory is not None else default_run_dir(portfolio.requested_as_of)
    run_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(USER_TZ)

    step1_path = run_dir / "step1_snapshot.json"
    step1_path.write_text(
        json.dumps(portfolio.to_dict(), ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )
    m1_path = None
    if m1 is not None:
        m1_path = run_dir / "method_1_gs_1806.json"
        m1_path.write_text(
            json.dumps(m1.to_dict(), ensure_ascii=False, indent=2, default=_json_default),
            encoding="utf-8",
        )

    from rule_match.excel_export import write_excel

    excel_path = run_dir / excel_name
    write_excel(excel_path, portfolio, m1)

    manifest = {
        "saved_at": now.isoformat(),
        "timezone": "Asia/Shanghai",
        "requested_as_of": portfolio.requested_as_of.isoformat(),
        "currencies": list(portfolio.currencies),
        "n_lots": len(portfolio.lots),
        "n_underlyings": len(portfolio.underlyings),
        "step1_snapshot": step1_path.name,
        "method_1_gs_1806": m1_path.name if m1_path else None,
        "excel": excel_path.name,
        "files": sorted(p.name for p in run_dir.iterdir() if p.is_file()),
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return run_dir


def load_snapshot(path: str | Path) -> tuple[PortfolioResult, M1Result | None]:
    """Load a saved run directory (or a step1_snapshot.json file).

    The rule layer should call this (or use the in-memory PortfolioResult)
    instead of scraping the UI or re-fetching prices.
    """
    p = Path(path)
    if p.is_dir():
        step1 = p / "step1_snapshot.json"
        m1_file = p / "method_1_gs_1806.json"
    else:
        step1 = p
        m1_file = p.parent / "method_1_gs_1806.json"
    payload = json.loads(step1.read_text(encoding="utf-8"))
    portfolio = portfolio_from_dict(payload)
    m1 = None
    if m1_file.exists():
        m1 = M1Result.from_dict(json.loads(m1_file.read_text(encoding="utf-8")))
    return portfolio, m1


def list_snapshots(directory: str | Path | None = None) -> list[Path]:
    """Snapshot folders that contain step1_snapshot.json, newest first (mtime)."""
    root = Path(directory) if directory is not None else OUTPUTS_DIR
    if not root.exists():
        return []
    found = [
        p for p in root.iterdir()
        if p.is_dir() and (p / "step1_snapshot.json").is_file()
    ]
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def latest_snapshot(directory: str | Path | None = None) -> Path | None:
    runs = list_snapshots(directory)
    return runs[0] if runs else None

