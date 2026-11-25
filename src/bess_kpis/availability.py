"""Whether each unit was there when the system needed it."""

from __future__ import annotations

import numpy as np
import pandas as pd


def _runs(flag: np.ndarray) -> np.ndarray:
    """Lengths of each run of consecutive True values."""
    padded = np.concatenate([[False], flag, [False]]).astype(int)
    edges = np.diff(padded)
    return np.flatnonzero(edges == -1) - np.flatnonzero(edges == 1)


def unit_availability(
    unit_ac_kw: pd.DataFrame,
    grid_kw,
    *,
    idle_kw: float = 1.0,
    running_kw: float = 1500.0,
    dropout_s: float = 60.0,
    dt_s: float = 1.0,
) -> pd.DataFrame:
    """Time-based availability of each unit while the system was running.

    A unit has dropped out when it delivers less than ``idle_kw`` for at least
    ``dropout_s`` while the grid meter shows more than ``running_kw``. Shorter idle
    stretches are normal (a power distribution algorithm switching units on and
    off) and are reported but not counted.

    Returns one row per unit: running seconds, longest idle stretch, dropouts,
    seconds lost to dropouts and availability.
    """
    grid = np.asarray(grid_kw, dtype=float)
    running = np.abs(grid) > running_kw
    rows = []
    for unit in unit_ac_kw.columns:
        idle = running & (np.abs(unit_ac_kw[unit].to_numpy(dtype=float)) < idle_kw)
        runs_s = _runs(idle) * dt_s
        dropouts = runs_s[runs_s >= dropout_s]
        running_s = running.sum() * dt_s
        rows.append(
            {
                "unit": unit,
                "running_s": running_s,
                "longest_idle_s": float(runs_s.max()) if runs_s.size else 0.0,
                "dropouts": int(dropouts.size),
                "dropout_s": float(dropouts.sum()),
                "availability": 1.0 - dropouts.sum() / running_s if running_s else float("nan"),
            }
        )
    return pd.DataFrame(rows)
