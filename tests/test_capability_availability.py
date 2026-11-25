import numpy as np
import pandas as pd
import pytest

from bess_kpis import planned_capacity, unit_availability, usable_energy


def test_usable_energy_scales_discharge_to_full_charge():
    dc = [0.0] + [360.0] * 10  # 360 kW for 10 s is 1 kWh
    soc = [50.0 - 0.1 * k for k in range(11)]  # 1 point of charge used
    assert usable_energy(dc, soc, dt_s=1) == pytest.approx(100.0)


def test_usable_energy_ignores_low_power_samples():
    dc = [0.0, 10.0, 10.0] + [360.0] * 10
    soc = [50.0, 49.0, 48.0] + [48.0 - 0.1 * k for k in range(1, 11)]
    assert usable_energy(dc, soc, dt_s=1, min_discharge_kw=50) == pytest.approx(100.0)


def test_planned_capacity_per_unit():
    energy = pd.DataFrame({"u1": [350.0, 175.0], "u2": [350.0, 175.0]})
    assert planned_capacity(energy, [50.0, 25.0]) == pytest.approx(700.0)


def test_unit_dropout_while_running():
    grid = np.full(200, 2000.0)
    a = np.full(200, 600.0)
    b = np.full(200, 600.0)
    b[50:120] = 0.0  # 70 s idle: a dropout
    b[150:160] = 0.0  # 10 s idle: switching, not counted
    result = unit_availability(pd.DataFrame({"a": a, "b": b}), grid, running_kw=1500, dropout_s=60).set_index("unit")
    assert result.loc["a", "dropouts"] == 0
    assert result.loc["b", "dropouts"] == 1
    assert result.loc["b", "longest_idle_s"] == 70
    assert result.loc["b", "availability"] == pytest.approx(1 - 70 / 200)


def test_idle_when_system_is_idle_is_not_a_dropout():
    grid = np.zeros(300)
    unit = pd.DataFrame({"a": np.zeros(300)})
    result = unit_availability(unit, grid)
    assert result.loc[0, "dropouts"] == 0
