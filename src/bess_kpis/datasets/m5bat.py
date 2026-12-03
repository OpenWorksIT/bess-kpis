"""The public M5BAT field-test dataset from RWTH Aachen.

Two 72-hour intraday trading tests on M5BAT's four lithium manganese oxide (LMO)
units, 774 kWh each on 630 kW inverters, measured every second, with the
15-minute schedules they were asked to follow.

The data is not bundled with bess-kpis. Download it from the record below and
pass the zip file (or the folder it unpacks to) to :func:`load_m5bat`.

Licence: CC BY 4.0. Cite both the dataset and the article (see ``CITATION``).
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from ..waterfall import SiteLayout, Thresholds

RECORD_URL = "https://publications.rwth-aachen.de/record/1015732"
DATASET_DOI = "10.18154/RWTH-2025-06555"
ARTICLE_DOI = "10.1016/j.apenergy.2025.127340"
CITATION = (
    "Celi Cortés M, Koltermann L, Nsir N, van Ouwerkerk J, Sauer DU. Improving real-world execution of optimized "
    "trading schedules for large-scale battery storage systems through data-driven component parametrization: "
    f"dataset. RWTH Aachen University, 2025. doi:{DATASET_DOI}. CC BY 4.0.\n"
    "Celi Cortés M, Koltermann L, Nsir N, van Ouwerkerk J, Sauer DU. Improving real-world execution of optimized "
    "trading schedules for large-scale battery storage systems through data-driven component parametrization. "
    f"Applied Energy 407 (2026) 127340. doi:{ARTICLE_DOI}."
)

UNITS = (1, 2, 3, 4)
MEASUREMENT_UTC_OFFSET = "+02:00"  # per the dataset's supplementary file

M5BAT_LAYOUT = SiteLayout(
    grid_kw="bess_power_ac",
    system_soc="bess_soc",
    unit_ac_kw=[f"lmo{u}_power_ac" for u in UNITS],
    unit_dc_kw=[f"lmo{u}_power_dc" for u in UNITS],
    unit_soc=[f"lmo{u}_soc" for u in UNITS],
    schedule_grid_kw="bess_power_ac",
    schedule_soc="bess_soc",
    schedule_unit_energy_kwh=[f"lmo{u}_energy" for u in UNITS],
    nominal_unit_kwh=774.0,
)

# 10-80% is the window in which the LMO units deliver full power (the article, section 3.4).
# The measured power appears to trail the schedule by 7 s in Test 1 and 12 s in Test 2. The dataset's
# corresponding author confirmed (3 December 2026) that this is an offset in the logging timestamps, not a
# delay in the battery's response, so it is removed before anything is booked.
M5BAT_THRESHOLDS = Thresholds(soc_low_pct=10.0, soc_high_pct=80.0, running_kw=1500.0, offset_is_logging=True)

# Figures published in the article that the dataset lets you recompute: (test, kpi, value, unit, where).
# The article's "unfulfilled energy" is its total energy deviation per quarter-hour, which matches the
# data once the logging offset is removed, so it is compared with deviation_energy_delay_corrected.
PAPER_FIGURES = [
    (1, "rte_dc", 0.9547, "share", "Section 3.5"),
    (2, "rte_grid_point", 0.8571, "share", "Fig. 16a"),
    (2, "rte_transformers_and_auxiliaries", 0.9411, "share", "Fig. 16a"),
    (2, "rte_inverters", 0.9411, "share", "Fig. 16a"),
    (2, "rte_dc", 0.9677, "share", "Fig. 16a"),
    (2, "rte_inverter_ac", 0.9107, "share", "Fig. 16a"),
    (1, "hours_until_soc_gap_exceeds_threshold", 7.0, "h", "Fig. 8"),
    (2, "hours_until_soc_gap_exceeds_threshold", 22.25, "h", "Fig. 8"),
    (2, "soc_gap_max", 17.7, "pp", "Section 4.1"),
    (1, "soc_end", 41.0, "%", "Section 3.4"),
    (1, "deviation_energy_delay_corrected", 1094.0, "kWh", "Section 4.2, Fig. 12b"),
    (2, "deviation_energy_delay_corrected", 238.0, "kWh", "Section 4.2, Fig. 12b"),
]
TOLERANCE = {"share": 0.005, "h": 0.25, "pp": 0.5, "%": 0.5, "kWh": 0.05}  # kWh is relative


def reproduced(value: float | None, paper: float, unit: str) -> bool:
    if value is None:
        return False
    if unit == "kWh":
        return abs(value / paper - 1) <= TOLERANCE[unit]
    return abs(value - paper) <= TOLERANCE[unit]


@dataclass
class M5batTest:
    test_id: int
    measurements: pd.DataFrame  # one row per second from the test start; ts_utc, elapsed_s
    schedule: pd.DataFrame  # one row per 15-minute step; step, step_start_utc


_NAME = re.compile(r"test_(\d+)_(measurement|schedule)_data\.csv$")


def _sources(path: Path) -> dict[tuple[int, str], object]:
    found = {}
    if path.is_file() and zipfile.is_zipfile(path):
        archive = zipfile.ZipFile(path)
        for name in archive.namelist():
            match = _NAME.search(name)
            if match:
                found[(int(match.group(1)), match.group(2))] = lambda n=name: archive.open(n)
    else:
        for file in sorted(path.rglob("test_*_data.csv")):
            match = _NAME.search(file.name)
            if match:
                found[(int(match.group(1)), match.group(2))] = lambda f=file: open(f, "rb")  # noqa: SIM115 (opened by the caller's with-block)
    return found


def load_m5bat(path: str | Path) -> dict[int, M5batTest]:
    """Load both tests from the dataset's zip file or the folder it unpacks to.

    Measurement times are read as UTC+2 and converted to UTC. The schedule is
    aligned by elapsed time from each test's first measured second: its own
    timestamps describe the price period it was optimised on, not when it ran.
    """
    sources = _sources(Path(path))
    tests = {}
    for test_id in sorted({t for t, _ in sources}):
        if (test_id, "measurement") not in sources or (test_id, "schedule") not in sources:
            raise FileNotFoundError(f"Test {test_id} needs both its measurement and schedule files")
        with sources[(test_id, "measurement")]() as fh:
            m = pd.read_csv(fh)
        with sources[(test_id, "schedule")]() as fh:
            s = pd.read_csv(fh)

        m["ts_utc"] = pd.to_datetime(m["timestamp"] + MEASUREMENT_UTC_OFFSET, format="%Y-%m-%d %H:%M:%S%z", utc=True)
        m = m.sort_values("ts_utc").reset_index(drop=True)
        steps_s = m["ts_utc"].diff().dt.total_seconds().dropna()
        if not (steps_s == 1).all():
            raise ValueError(f"Test {test_id}: measurements are not one per second ({int((steps_s != 1).sum())} irregular gaps)")
        m["elapsed_s"] = (m["ts_utc"] - m["ts_utc"].iloc[0]).dt.total_seconds().astype(int)

        s = s.sort_values("timestamp").reset_index(drop=True)
        s.insert(0, "step", np.arange(len(s)))
        s["step_start_utc"] = m["ts_utc"].iloc[0] + pd.to_timedelta(s["step"] * 900, unit="s")
        tests[test_id] = M5batTest(test_id, m, s)
    if not tests:
        raise FileNotFoundError(f"No M5BAT test files found in {path}")
    return tests
