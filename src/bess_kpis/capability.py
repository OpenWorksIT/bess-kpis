"""What the battery can actually store and deliver."""

from __future__ import annotations

import numpy as np


def usable_energy(dc_kw, soc_pct, dt_s: float = 1.0, min_discharge_kw: float = 50.0) -> float:
    """Usable energy of one unit in kWh: DC energy discharged per percentage point of
    state of charge, scaled to 100%.

    Only samples discharging above ``min_discharge_kw`` count, so idle drift and
    rounding in the reported state of charge don't swamp the estimate. The result
    is only as good as the battery management system's state of charge, which is
    worth saying wherever it's reported.
    """
    p = np.asarray(dc_kw, dtype=float)
    soc = np.asarray(soc_pct, dtype=float)
    discharging = p[1:] > min_discharge_kw
    energy_kwh = np.nansum(p[1:][discharging]) * dt_s / 3600.0
    soc_drop = np.nansum((soc[:-1] - soc[1:])[discharging])
    return float(energy_kwh / soc_drop * 100.0) if soc_drop > 0 else float("nan")


def planned_capacity(unit_energy_kwh, system_soc_pct, min_soc_pct: float = 5.0) -> float:
    """The capacity per unit an optimiser planned with: planned energy content divided
    by planned state of charge, median over the schedule.

    ``unit_energy_kwh`` holds one column per unit; ``system_soc_pct`` is the planned
    state of charge of the whole system at the same moments.
    """
    energy = np.asarray(unit_energy_kwh, dtype=float)
    energy = energy.reshape(-1, 1) if energy.ndim == 1 else energy
    soc = np.asarray(system_soc_pct, dtype=float)
    use = soc > min_soc_pct
    per_unit = energy[use].sum(axis=1) / (soc[use] / 100.0) / energy.shape[1]
    return float(np.median(per_unit)) if per_unit.size else float("nan")
