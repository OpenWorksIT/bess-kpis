import numpy as np
import pandas as pd
import pytest

from bess_kpis import energy_in_out, equivalent_full_cycles, loss_breakdown, round_trip_efficiency, soc_neutral_window

HOUR = 3600.0


def test_energy_in_out_counts_each_direction():
    energy_in, energy_out = energy_in_out([100, 100, -50, -50, 0], dt_s=HOUR)
    assert energy_in == pytest.approx(100)
    assert energy_out == pytest.approx(200)


def test_units_are_not_netted_off():
    units = pd.DataFrame({"a": [100.0], "b": [-100.0]})
    assert energy_in_out(units, dt_s=HOUR) == pytest.approx((100, 100))


def test_equivalent_full_cycles():
    assert equivalent_full_cycles([-100, 100], capacity_kwh=100, dt_s=HOUR) == pytest.approx(1.0)


def test_soc_neutral_window_ends_at_last_return_to_start():
    assert soc_neutral_window([50, 60, 70, 60, 50.02, 40], tolerance_pp=0.05) == 4
    assert soc_neutral_window([50, 60, 70]) == 0


def test_round_trip_efficiency_over_neutral_window():
    power = [-100.0] * 10 + [90.0] * 10 + [500.0]  # the last sample is outside the window
    soc = list(np.linspace(50, 60, 11)) + list(np.linspace(59, 50, 10))
    rt = round_trip_efficiency(power, soc, dt_s=HOUR)
    assert rt.window_samples == 20
    assert rt.rte == pytest.approx(0.9)
    assert rt.loss_kwh == pytest.approx(100)


def test_loss_breakdown_adds_up():
    soc = [50, 55, 50, 40]
    grid = pd.Series([-110.0, 95.0, 0.0, 0.0])
    ac = pd.DataFrame({"u1": [-52.0, 49.0, 0, 0], "u2": [-52.0, 49.0, 0, 0]})  # 6 kWh lost in transformers on the way in, 3 on the way out
    dc = pd.DataFrame({"u1": [-50.0, 50.0, 0, 0], "u2": [-50.0, 50.0, 0, 0]})  # 4 + 2 kWh lost in the inverters
    lb = loss_breakdown(grid, ac, dc, soc, dt_s=HOUR)
    losses = lb.losses_kwh
    assert losses["transformers_and_auxiliaries"] == pytest.approx(9)
    assert losses["inverters"] == pytest.approx(6)
    assert losses["batteries"] == pytest.approx(0)
    assert sum(losses.values()) == pytest.approx(lb.total_loss_kwh)
    assert lb.conversion_share == pytest.approx(1.0)
    assert lb.rte_transformers_and_auxiliaries * lb.rte_inverters * lb.dc.rte == pytest.approx(lb.grid.rte)
