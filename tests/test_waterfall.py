import numpy as np
import pandas as pd
import pytest

from bess_kpis import SiteLayout, Thresholds, waterfall

STEP = 60
DELAY = 3
PLAN = np.array([-1000.0, -1000.0, 900.0, 900.0, 0.0])  # charge, discharge, rest

LAYOUT = SiteLayout(
    grid_kw="grid",
    system_soc="soc",
    unit_ac_kw=["ac1", "ac2"],
    unit_dc_kw=["dc1", "dc2"],
    unit_soc=["soc1", "soc2"],
    schedule_grid_kw="grid",
    schedule_soc="soc",
    schedule_unit_energy_kwh=["e1", "e2"],
    nominal_unit_kwh=100.0,
)
THRESHOLDS = Thresholds(step_s=STEP, running_kw=500, soc_low_pct=10, soc_high_pct=90, max_delay_s=10, min_discharge_kw=10)


@pytest.fixture(scope="module")
def site():
    grid = np.concatenate([np.zeros(DELAY), np.repeat(PLAN, STEP)])
    n = grid.size
    ac = grid / 2 * np.where(grid > 0, 1 / 0.98, 0.98)  # 2% transformer loss each way
    dc = ac * np.where(ac > 0, 1 / 0.97, 0.97)  # 3% inverter loss each way
    stored = -np.cumsum(dc / 2) / 3600  # kWh stored per unit since the start
    soc_unit = 50 + stored / 100 * 100  # each unit holds 100 kWh
    soc_unit -= (soc_unit[-1] - 50) * np.arange(n) / (n - 1)  # make the run end where it started
    m = pd.DataFrame(
        {"grid": grid, "ac1": ac, "ac2": ac, "dc1": dc / 2, "dc2": dc / 2, "soc": soc_unit, "soc1": soc_unit, "soc2": soc_unit}
    )
    planned_soc = 50 + np.cumsum(-PLAN * STEP / 3600) / 200 * 100
    s = pd.DataFrame({"grid": PLAN, "soc": planned_soc, "e1": planned_soc, "e2": planned_soc})
    return waterfall(m, s, LAYOUT, THRESHOLDS)


def test_every_stage_is_reported(site):
    assert set(site.kpis["stage"]) == {"availability", "capability", "efficiency", "execution"}
    assert site.kpis["kpi"].is_unique


def test_finds_the_response_delay(site):
    assert site.value("response_delay") == DELAY
    assert site.value("deviation_energy_delay_corrected") == pytest.approx(0, abs=1e-9)
    assert site.value("deviation_energy") > 0


def test_undelivered_energy_parts_add_up(site):
    parts = (
        site.value("undelivered_energy_outside_full_power_window")
        + site.value("undelivered_energy_response_delay")
        + site.value("undelivered_energy_other")
    )
    assert parts == pytest.approx(site.value("undelivered_energy"))


def test_conversion_losses_are_split(site):
    assert site.value("rte_transformers_and_auxiliaries") == pytest.approx(0.98**2, rel=1e-3)
    assert site.value("rte_inverters") == pytest.approx(0.97**2, rel=1e-3)


def test_steps_table(site):
    assert len(site.steps) == len(PLAN)
    assert {"scheduled_kwh", "measured_kwh", "shortfall_stage", "soc_gap_pp"} <= set(site.steps.columns)
