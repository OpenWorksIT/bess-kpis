"""How well the battery followed its schedule.

The measurements must start when the schedule starts and be sampled every
``dt_s`` seconds; schedule row ``k`` then covers samples ``[k * step, (k + 1) * step)``
where ``step = step_s / dt_s``. Align by elapsed time from the start of the run,
not by the schedule's own timestamps, which may describe the price period the
schedule was optimised on rather than when it ran.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


def _step_samples(step_s: float, dt_s: float) -> int:
    n = step_s / dt_s
    if abs(n - round(n)) > 1e-9:
        raise ValueError("step_s must be a whole number of samples")
    return round(n)


@dataclass(frozen=True)
class DelayFit:
    """How far the measured power trails the schedule."""

    delay_s: float
    rmse_kw: float
    mean_abs_error_kw: float
    table: pd.DataFrame  # one row per delay tried

    @property
    def rmse_without_delay_kw(self) -> float:
        return float(self.table.loc[self.table["delay_s"] == 0, "rmse_kw"].iloc[0])


def response_delay(grid_kw, scheduled_kw, *, step_s: float = 900.0, dt_s: float = 1.0, max_delay_s: float = 30.0) -> DelayFit:
    """Shift the measurements against the schedule and keep the shift with the smallest
    per-sample RMS error.

    A delay found this way can be the controller taking time to reach each new
    setpoint, or the data logger's clock running behind the schedule's; the data
    alone can't tell them apart.
    """
    p = np.asarray(grid_kw, dtype=float)
    plan = np.repeat(np.asarray(scheduled_kw, dtype=float), _step_samples(step_s, dt_s))
    rows = []
    for lag in range(int(max_delay_s / dt_s) + 1):
        measured = p[lag : lag + plan.size]
        error = measured - plan[: measured.size]
        rows.append(
            {
                "delay_s": lag * dt_s,
                "rmse_kw": float(np.sqrt(np.nanmean(error**2))),
                "mean_abs_error_kw": float(np.nanmean(np.abs(error))),
            }
        )
    table = pd.DataFrame(rows)
    best = table.loc[table["rmse_kw"].idxmin()]
    return DelayFit(float(best["delay_s"]), float(best["rmse_kw"]), float(best["mean_abs_error_kw"]), table)


def step_energy(grid_kw, n_steps: int, *, step_s: float = 900.0, dt_s: float = 1.0, delay_s: float = 0.0) -> np.ndarray:
    """Measured energy per schedule step, in kWh: mean power over the step's samples
    times the step length. ``delay_s`` shifts the window later to allow for a
    response delay. A step with some samples missing is averaged over the rest."""
    p = np.asarray(grid_kw, dtype=float)
    step = _step_samples(step_s, dt_s)
    lag = round(delay_s / dt_s)
    out = np.full(n_steps, np.nan)
    for k in range(n_steps):
        window = p[lag + k * step : lag + (k + 1) * step]
        if window.size:
            out[k] = np.nanmean(window) * step_s / 3600.0
    return out


def step_end_values(series, n_steps: int, *, step_s: float = 900.0, dt_s: float = 1.0) -> np.ndarray:
    """The value at the last sample of each step, e.g. measured state of charge at
    the end of each step, to compare with a schedule's end-of-step plan."""
    v = np.asarray(series, dtype=float)
    idx = np.arange(1, n_steps + 1) * _step_samples(step_s, dt_s) - 1
    return v[np.minimum(idx, v.size - 1)]


def schedule_deviation(scheduled_kwh, measured_kwh) -> pd.DataFrame:
    """Per-step deviation and shortfall.

    ``deviation_kwh`` is ``|measured - scheduled|``. ``shortfall_kwh`` is energy
    scheduled in one direction but not delivered in it: over-delivery counts as
    deviation but not as shortfall.
    """
    s = np.asarray(scheduled_kwh, dtype=float)
    m = np.asarray(measured_kwh, dtype=float)
    return pd.DataFrame(
        {
            "scheduled_kwh": s,
            "measured_kwh": m,
            "deviation_kwh": np.abs(m - s),
            "shortfall_kwh": np.maximum(0.0, np.sign(s) * (s - m)),
        }
    )


@dataclass(frozen=True)
class SocGap:
    """Measured minus planned state of charge at the end of each step."""

    gap_pp: np.ndarray
    threshold_pp: float
    step_h: float

    @property
    def max_abs_pp(self) -> float:
        return float(np.nanmax(np.abs(self.gap_pp)))

    @property
    def mean_abs_pp(self) -> float:
        return float(np.nanmean(np.abs(self.gap_pp)))

    @property
    def end_pp(self) -> float:
        return float(self.gap_pp[-1])

    @property
    def hours_until_threshold(self) -> float | None:
        over = np.flatnonzero(np.abs(self.gap_pp) > self.threshold_pp)
        return float((over[0] + 1) * self.step_h) if over.size else None


def soc_gap(planned_soc_end_pct, measured_soc_end_pct, *, threshold_pp: float = 5.0, step_s: float = 900.0) -> SocGap:
    """How far the measured state of charge drifts from the plan, step by step."""
    gap = np.asarray(measured_soc_end_pct, dtype=float) - np.asarray(planned_soc_end_pct, dtype=float)
    return SocGap(gap, threshold_pp, step_s / 3600.0)
