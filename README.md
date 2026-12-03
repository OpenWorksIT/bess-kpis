# bess-kpis

[![tests](https://github.com/OpenWorksIT/bess-kpis/actions/workflows/tests.yml/badge.svg)](https://github.com/OpenWorksIT/bess-kpis/actions/workflows/tests.yml)
[![licence: Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue.svg)](LICENSE)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24740808.svg)](https://doi.org/10.5281/zenodo.24740808)

**Independent loss attribution for battery energy storage.**

When a grid battery earns less than it should, everyone involved has an explanation, and it usually matches what they sell. bess-kpis takes the data an owner already holds (the grid meter, inverter and BMS readings, and the schedule the battery was asked to follow) and books every lost kilowatt-hour to exactly one stage of a loss waterfall:

| Stage | What's lost | How it's measured |
| --- | --- | --- |
| **Availability** | Time a unit couldn't run | Units idle while the system runs, for longer than a switching blip |
| **Capability** | Energy or power the available plant can't deliver | Usable energy per unit against nameplate and against what the optimiser assumed; shortfalls near empty or full |
| **Efficiency** | Energy lost between charging and discharging | Round-trip efficiency at the grid meter, inverters and DC terminals, over a window that starts and ends at the same state of charge |
| **Execution** | Energy scheduled but not delivered | Step-by-step against the schedule, with the controller's response delay measured and booked on its own (or removed, when it's only the logger's clock) |

Losses are booked in that order, so nothing is counted twice, and each stage points at whoever can fix it: the OEM, the controls, the optimiser or the operator. Every KPI is listed in [docs/kpis.md](docs/kpis.md).

It's plain Python (NumPy and pandas), with no platform dependencies: the same calculation runs on a laptop, in a Databricks notebook or anywhere else. A reference pipeline for Databricks is in [`databricks/`](databricks/).

## Install

```bash
pip install git+https://github.com/OpenWorksIT/bess-kpis
```

Python 3.10 or newer.

## Quick start

The library is tested against the public [M5BAT field-test dataset](https://publications.rwth-aachen.de/record/1015732) from RWTH Aachen: two 72-hour trading tests on the 3 MWh lithium section of a 5 MW hybrid battery, measured every second, with the schedules it was asked to follow. Download `Dataset.zip` from the record, then:

```python
import bess_kpis as bk
from bess_kpis.datasets.m5bat import load_m5bat, M5BAT_LAYOUT, M5BAT_THRESHOLDS

tests = load_m5bat("Dataset.zip")
result = bk.waterfall(tests[1].measurements, tests[1].schedule, M5BAT_LAYOUT, M5BAT_THRESHOLDS)

result.kpis    # every KPI: stage, kpi, value, unit, note
result.steps   # each 15-minute step, planned against measured, with any shortfall booked to a stage
```

Or run the whole comparison, including the check against the published figures:

```bash
python examples/m5bat_waterfall.py Dataset.zip
```

## Your own data

Describe your columns with a `SiteLayout` and your site's limits with `Thresholds`:

```python
layout = bk.SiteLayout(
    grid_kw="poi_power",                          # grid meter
    system_soc="soc",                             # whole-system state of charge, %
    unit_ac_kw=["inv1_ac", "inv2_ac"],            # one column per inverter, AC side
    unit_dc_kw=["inv1_dc", "inv2_dc"],            # the same units, DC side
    unit_soc=["bank1_soc", "bank2_soc"],          # each unit's state of charge, %
    schedule_grid_kw="planned_power",             # the schedule, at the grid meter
    schedule_soc="planned_soc",                   # planned state of charge at the end of each step
    schedule_unit_energy_kwh=["bank1_e", "bank2_e"],  # optional: planned energy per unit
    nominal_unit_kwh=2_000,                       # optional: nameplate per unit
)
thresholds = bk.Thresholds(soc_low_pct=5, soc_high_pct=95, running_kw=10_000, step_s=1800, dt_s=1)
result = bk.waterfall(measurements, schedule, layout, thresholds)
```

Four things to get right:

- **Sign convention.** Power in kW, positive when the battery discharges and negative when it charges.
- **Alignment.** `measurements` holds one row per sample from the start of the run, every `dt_s` seconds; `schedule` holds one row per step, in order. Align them by elapsed time from the start of the run, not by the schedule's own timestamps, which may describe the price period it was optimised on rather than when it ran. (M5BAT is exactly that case.)
- **Thresholds.** `soc_low_pct` and `soc_high_pct` should be the window in which your battery delivers full power; `running_kw` a level comfortably above idle.
- **Clocks.** The waterfall measures how far the measured power trails the schedule. If that's the battery responding late, it's an execution loss; if it's only the logger's timestamps, set `offset_is_logging=True` and it's removed before anything is booked. Ask whoever runs the logger; the data can't tell the two apart.

The building blocks (`loss_breakdown`, `usable_energy`, `unit_availability`, `response_delay`, `schedule_deviation`, `soc_gap` and the rest) are public too, if you only need one of them.

## M5BAT: what the waterfall shows

Test 1 is the benchmark; Test 2 ran nine months later on the same hardware and prices, with the optimiser re-parametrised from Test 1's measurements.

| Measure | Test 1 | Test 2 | Stage |
| --- | ---: | ---: | --- |
| Unit dropouts while running | 0 | 0 | Availability |
| Usable energy per unit (nameplate 774 kWh) | 686 kWh | 708 kWh | Capability |
| Optimiser's assumed capacity over measured | 8.1% | 2.2% | Capability |
| Lowest state of charge reached | 1.2% | 9.0% | Capability |
| Undelivered energy outside the 10–80% window | 850 kWh | 96 kWh | Capability |
| Round-trip efficiency at the grid meter | 84.7% | 85.5% | Efficiency |
| Round-trip efficiency at DC (batteries) | 95.8% | 96.6% | Efficiency |
| Share of losses outside the batteries | 74.2% | 78.1% | Efficiency |
| Undelivered energy, other | 35 kWh | 39 kWh | Execution |
| Undelivered energy, total | 885 kWh | 135 kWh | Execution |
| Schedule fulfilment | 97.8% | 99.6% | Execution |
| Largest gap between planned and measured state of charge | 14.6 pp | 17.7 pp | Execution |
| Logging offset, removed (not a loss) | 7 s | 12 s | Data |
| Undelivered energy the offset would wrongly show | 140 kWh | 405 kWh | Data |

Test 1's optimiser assumed each unit held more energy than it did, so the battery ran down to almost empty and couldn't deliver. Test 2 fixed that: what it actually failed to deliver fell from 885 kWh to 135 kWh, under 1% of the energy it was scheduled to discharge.

The measured power appears to trail each new setpoint by 7 seconds in Test 1 and 12 in Test 2. The dataset's corresponding author confirmed (3 December 2026) that this is an offset in the logging timestamps, not a delay in the battery's response, so the waterfall removes it before booking anything. Taken at face value, the timestamps would have shown 140 and 405 kWh as undelivered; those figures are reported under *data*, not as losses.

### Reproducing the published figures

The dataset accompanies M. Celi Cortés et al., [*Applied Energy* 407 (2026) 127340](https://doi.org/10.1016/j.apenergy.2025.127340). bess-kpis recomputes every figure in the article that the data allows:

| Figure (article section) | Article | bess-kpis |
| --- | ---: | ---: |
| Battery round-trip efficiency, Test 1 (3.5) | 95.5% | 95.8% |
| System round-trip efficiency, Test 2 (Fig. 16a) | 85.7% | 85.5% |
| Transformer round trip, Test 2 (Fig. 16a) | 94.1% | 94.1% |
| Inverter round trip, Test 2 (Fig. 16a) | 94.1% | 94.1% |
| Battery round trip, Test 2 (Fig. 16a) | 96.8% | 96.6% |
| Inverter and battery round trip, Test 2 (Fig. 16a) | 91.1% | 90.9% |
| Hours until the SOC gap exceeds 5 points, Test 1 (Fig. 8) | 7.0 h | 7.0 h |
| Hours until the SOC gap exceeds 5 points, Test 2 (Fig. 8) | 22.25 h | 22.25 h |
| Largest SOC gap, Test 2 (4.1) | 17.7 pp | 17.7 pp |
| End state of charge, Test 1 (3.4) | 41% | 40.9% |
| "Unfulfilled energy", Test 1 (4.2) | 1,094 kWh | 1,094 kWh |
| "Unfulfilled energy", Test 2 (4.2) | 238 kWh | 229 kWh |

The article's "unfulfilled energy" is the total energy deviation per quarter-hour; it matches the data once the logging offset is removed, which is `deviation_energy_delay_corrected` here. These checks run as tests (below).

## Databricks

[`databricks/m5bat/`](databricks/m5bat/) holds a bronze, silver and gold pipeline that loads the M5BAT files into Unity Catalog, cleans and aligns them with every data-quality check recorded, and writes the waterfall tables, including a table that checks each result against the article. See [its README](databricks/README.md).

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The M5BAT reproduction tests need the dataset and are skipped without it:

```bash
M5BAT_DATA=path/to/Dataset.zip pytest tests/test_m5bat.py
```

## Status

Version 0.1, early: the definitions are settled and tested, but the API may still change. The method and the M5BAT results are written up in T. vd Merwe, *Where BESS Performance Leaks: an independent loss-attribution framework for on-grid battery energy storage*, OpenWorks IT, 2026, [doi:10.5281/zenodo.24544407](https://doi.org/10.5281/zenodo.24544407).

Version 1.0 of the paper left one question open: why the measured power trails each new setpoint by 7 seconds in Test 1 and 12 in Test 2. The dataset's corresponding author has since confirmed it is a logging timestamp offset; from 0.1.1 the waterfall treats it as one, and the paper's next version will follow.

Issues and pull requests are welcome, particularly from anyone with a public dataset to test against.

## Citing

If you use bess-kpis, please cite it using [`CITATION.cff`](CITATION.cff) (GitHub's "Cite this repository" button). It's archived on Zenodo: [doi:10.5281/zenodo.24740808](https://doi.org/10.5281/zenodo.24740808) for all versions, or [doi:10.5281/zenodo.24740809](https://doi.org/10.5281/zenodo.24740809) for v0.1.0, the version the paper's figures come from. If you use the method, cite the paper ([doi:10.5281/zenodo.24544407](https://doi.org/10.5281/zenodo.24544407)) as well. If you use the M5BAT data, cite the dataset ([doi:10.18154/RWTH-2025-06555](https://doi.org/10.18154/RWTH-2025-06555)) and the article too.

## Licence

Code: [Apache License 2.0](LICENSE), © 2026 OpenWorks IT (Pty) Ltd.

The M5BAT data isn't included; it's published by RWTH Aachen under CC BY 4.0.

## Acknowledgements

Thanks to the M5BAT team at RWTH Aachen (ISEA, PGS and CARL) for publishing measurements together with the schedules behind them, which is rather rare and the reason this could be tested at all.

Developed by Tiaan vd Merwe at [OpenWorks IT](https://openworks.co.za), with coding and research assistance from Claude (Anthropic). Every definition and number is checked by the tests above against published results.
