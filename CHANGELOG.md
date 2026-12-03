# Changelog

## 0.1.1 (2026-12-03)

- New setting `Thresholds.offset_is_logging`: when the delay between schedule and measurements is the logger's clock rather than the battery, it is removed before anything is booked. Its size and what it would wrongly show as undelivered are reported under a new *data* stage (`logging_offset`, `undelivered_energy_apparent_from_offset`), never as losses. Off by default, so other sites see no change.
- M5BAT: switched on. The dataset's corresponding author confirmed (3 December 2026) that the 7 s and 12 s are a logging timestamp offset. Undelivered energy is now 885 kWh in Test 1 and 135 kWh in Test 2 (was 1,024 and 540 kWh on the clock); schedule fulfilment 97.8% and 99.6%.
- The Databricks gold notebook, README and docs follow.

## 0.1.0 (2026-11-25)

First release.

- Loss waterfall for one run: availability, capability, efficiency and execution KPIs, each with its stage, unit and how it was measured (`waterfall`).
- Building blocks: energy in and out, round-trip efficiency over a state-of-charge-neutral window, loss split between transformers and auxiliaries, inverters and batteries, usable energy, the optimiser's assumed capacity, unit availability, response delay, step energies, schedule deviation and shortfall, and planned-versus-measured state of charge.
- Loader for the public M5BAT field-test dataset, aligned by elapsed time, and tests that reproduce the figures published with it.
- Databricks reference pipeline (bronze, silver, gold) for the same dataset.
