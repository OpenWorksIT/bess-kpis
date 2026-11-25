import numpy as np
import pytest

from bess_kpis import response_delay, schedule_deviation, soc_gap, step_end_values, step_energy

PLAN_KW = [0.0, 1000.0, -1000.0, 500.0]
STEP_S = 60.0


def _delayed_measurements(delay: int) -> np.ndarray:
    followed = np.repeat(PLAN_KW, int(STEP_S))
    return np.concatenate([np.zeros(delay), followed])


def test_response_delay_is_found():
    fit = response_delay(_delayed_measurements(5), PLAN_KW, step_s=STEP_S, max_delay_s=20)
    assert fit.delay_s == 5
    assert fit.rmse_kw == pytest.approx(0.0)
    assert fit.rmse_without_delay_kw > 0


def test_step_energy_on_the_clock_and_delay_corrected():
    measured = _delayed_measurements(5)
    on_clock = step_energy(measured, 4, step_s=STEP_S)
    corrected = step_energy(measured, 4, step_s=STEP_S, delay_s=5)
    planned = np.array(PLAN_KW) * STEP_S / 3600
    assert corrected == pytest.approx(planned)
    assert on_clock[1] == pytest.approx(1000 * 55 / 3600)  # five seconds of the step were still at the old setpoint


def test_schedule_deviation_shortfall_is_directional():
    result = schedule_deviation([10.0, -10.0, 10.0, -10.0], [8.0, -12.0, 12.0, -8.0])
    assert result["deviation_kwh"].tolist() == pytest.approx([2, 2, 2, 2])
    assert result["shortfall_kwh"].tolist() == pytest.approx([2, 0, 0, 2])  # over-delivery is not a shortfall


def test_soc_gap_and_threshold_time():
    gap = soc_gap([50, 50, 50, 50], [50, 53, 56, 49], threshold_pp=5, step_s=900)
    assert gap.max_abs_pp == pytest.approx(6)
    assert gap.end_pp == pytest.approx(-1)
    assert gap.hours_until_threshold == pytest.approx(0.75)
    assert soc_gap([50], [52]).hours_until_threshold is None


def test_step_end_values():
    series = np.arange(10)
    assert step_end_values(series, 2, step_s=5).tolist() == [4, 9]


def test_step_must_be_whole_samples():
    with pytest.raises(ValueError):
        step_energy([1.0] * 10, 1, step_s=2.5, dt_s=1.0)
