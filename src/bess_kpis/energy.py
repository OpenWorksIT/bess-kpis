"""Energy in and out of a battery from sampled power.

Sign convention throughout bess-kpis: power in kW, positive when the battery
discharges (delivers energy), negative when it charges (takes energy in).
"""

from __future__ import annotations

import numpy as np


def _as_2d(power_kw) -> np.ndarray:
    """One column per meter or unit, one row per sample."""
    arr = np.asarray(power_kw, dtype=float)
    return arr.reshape(-1, 1) if arr.ndim == 1 else arr


def energy_in_out(power_kw, dt_s: float = 1.0) -> tuple[float, float]:
    """Energy taken in and delivered, in kWh.

    With several columns (one per unit), each unit's charging and discharging are
    counted separately and then added, so one unit charging while another
    discharges is not netted off. Missing samples are skipped; check for gaps
    upstream.

    Returns ``(energy_in_kwh, energy_out_kwh)``.
    """
    p = _as_2d(power_kw)
    hours = dt_s / 3600.0
    energy_out = float(np.nansum(np.clip(p, 0.0, None)) * hours)
    energy_in = float(np.nansum(np.clip(-p, 0.0, None)) * hours)
    return energy_in, energy_out


def equivalent_full_cycles(power_kw, capacity_kwh: float, dt_s: float = 1.0) -> float:
    """Throughput expressed as full cycles: (energy in + energy out) / 2 / capacity."""
    energy_in, energy_out = energy_in_out(power_kw, dt_s)
    return (energy_in + energy_out) / 2.0 / capacity_kwh
