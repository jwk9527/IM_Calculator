"""On-disk cache for akshare series. Calculations must still slice date <= as-of."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from get_portfolio.config import CACHE_DIR


def cache_dir() -> Path:
    path = Path(CACHE_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe_key(key: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-+" else "_" for ch in key)


def _paths(kind: str, key: str) -> tuple[Path, Path]:
    folder = cache_dir() / kind
    folder.mkdir(parents=True, exist_ok=True)
    stem = _safe_key(key)
    return folder / f"{stem}.csv", folder / f"{stem}.meta.json"


def load_frame(kind: str, key: str) -> tuple[pd.DataFrame | None, dict[str, Any] | None]:
    csv_path, meta_path = _paths(kind, key)
    if not csv_path.exists() or not meta_path.exists():
        return None, None
    try:
        df = pd.read_csv(csv_path)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"]).dt.normalize()
        return df, meta
    except Exception:
        return None, None


def save_frame(kind: str, key: str, df: pd.DataFrame, meta: dict[str, Any] | None = None) -> None:
    csv_path, meta_path = _paths(kind, key)
    out = df.copy()
    if "date" in out.columns:
        out["date"] = pd.to_datetime(out["date"]).dt.strftime("%Y-%m-%d")
    out.to_csv(csv_path, index=False)
    payload = {
        "key": key,
        "kind": kind,
        "saved_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rows": int(len(out)),
        **(meta or {}),
    }
    meta_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def get_or_fetch_frame(
    kind: str,
    key: str,
    fetcher: Callable[[], pd.DataFrame],
    *,
    min_end: date | None = None,
    force: bool = False,
) -> tuple[pd.DataFrame, dict[str, Any], bool]:
    """Return (frame, meta, from_cache).

    A cached series may contain bars after a past as-of date; callers MUST filter
    ``date <= as_of`` so later bars never leak into a historical calculation.
    If ``min_end`` is set and the cache was last fetched before that date, refresh.
    """
    if not force:
        df, meta = load_frame(kind, key)
        if df is not None and meta is not None:
            fetched_through = meta.get("fetched_through")
            if min_end is None or not fetched_through or fetched_through >= min_end.isoformat():
                return df, meta, True
    df = fetcher()
    if df is None or df.empty:
        raise RuntimeError(f"Empty dataset for cache key {key}.")
    work = df.copy()
    if "date" in work.columns:
        work["date"] = pd.to_datetime(work["date"]).dt.normalize()
        fetched_through = work["date"].max().date().isoformat()
    else:
        fetched_through = date.today().isoformat()
    meta = {"fetched_through": fetched_through}
    save_frame(kind, key, work, meta)
    return work, meta, False
