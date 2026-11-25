"""Reproduces the published M5BAT figures. Needs the dataset, which isn't bundled:

    M5BAT_DATA=/path/to/Dataset.zip pytest tests/test_m5bat.py

Download it from https://publications.rwth-aachen.de/record/1015732 (CC BY 4.0).
"""

import os

import pytest

from bess_kpis import waterfall
from bess_kpis.datasets.m5bat import M5BAT_LAYOUT, M5BAT_THRESHOLDS, PAPER_FIGURES, load_m5bat, reproduced

DATA = os.environ.get("M5BAT_DATA")
pytestmark = pytest.mark.skipif(not DATA, reason="set M5BAT_DATA to the M5BAT dataset zip or folder")


@pytest.fixture(scope="module")
def results():
    tests = load_m5bat(DATA)
    return {k: waterfall(t.measurements, t.schedule, M5BAT_LAYOUT, M5BAT_THRESHOLDS) for k, t in tests.items()}


def test_loads_both_tests():
    tests = load_m5bat(DATA)
    assert sorted(tests) == [1, 2]
    for t in tests.values():
        assert len(t.measurements) == 72 * 3600 + 1
        assert len(t.schedule) == 288


@pytest.mark.parametrize("test_id,kpi,paper,unit,where", PAPER_FIGURES, ids=[f"test{t}-{k}" for t, k, *_ in PAPER_FIGURES])
def test_reproduces_published_figure(results, test_id, kpi, paper, unit, where):
    ours = results[test_id].value(kpi)
    assert reproduced(ours, paper, unit), f"{kpi}: paper {paper} ({where}), ours {ours}"


def test_reduction_in_deviation_matches_the_paper(results):
    before = results[1].value("deviation_energy_delay_corrected")
    after = results[2].value("deviation_energy_delay_corrected")
    assert 1 - after / before == pytest.approx(0.782, abs=0.02)


@pytest.mark.parametrize("test_id", [1, 2])
def test_undelivered_parts_add_up(results, test_id):
    r = results[test_id]
    parts = (
        r.value("undelivered_energy_outside_full_power_window")
        + r.value("undelivered_energy_response_delay")
        + r.value("undelivered_energy_other")
    )
    assert parts == pytest.approx(r.value("undelivered_energy"))
