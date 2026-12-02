"""Write site-ready JSON to public/v1/analytics/."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

import os

PUBLIC = Path(os.getenv("GMM_DATA_DIR", "data")) / "public" / "v1"
OUT = PUBLIC / "analytics"
# Durable analytics state. Lives in the data snapshot so it survives across scheduled runs.
STATE = Path(os.getenv("GMM_DATA_DIR", "data")) / "state" / "analytics"


def _clean(o):
    if isinstance(o, pd.DataFrame):
        return _clean(o.to_dict(orient="records"))
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if o is pd.NaT or o is pd.NA:
        return None
    if isinstance(o, (pd.Timestamp,)):
        return o.date().isoformat() if o == o.normalize() else o.isoformat()
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating, float)):
        # NaN and +-inf (growth from a zero base) are not valid JSON; the site's parser rejects them.
        return round(float(o), 4) if math.isfinite(o) else None
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return o


def write(name: str, obj) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_clean(obj), indent=1, allow_nan=False))
    return path


def write_csv(name: str, df: pd.DataFrame) -> Path:
    """A plain CSV next to the JSON, for people who want to pull a table into their own model."""
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{name}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, date_format="%Y-%m-%d", float_format="%.6g")
    return path
