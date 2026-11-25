# Changelog

## 0.1.0 (2026-11-25)

First release.

- Loss waterfall for one run: availability, capability, efficiency and execution KPIs, each with its stage, unit and how it was measured (`waterfall`).
- Building blocks: energy in and out, round-trip efficiency over a state-of-charge-neutral window, loss split between transformers and auxiliaries, inverters and batteries, usable energy, the optimiser's assumed capacity, unit availability, response delay, step energies, schedule deviation and shortfall, and planned-versus-measured state of charge.
- Loader for the public M5BAT field-test dataset, aligned by elapsed time, and tests that reproduce the figures published with it.
- Databricks reference pipeline (bronze, silver, gold) for the same dataset.
