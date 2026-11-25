"""The loss waterfall for both M5BAT field tests, and a check against the published figures.

    python examples/m5bat_waterfall.py path/to/Dataset.zip

Download the dataset from https://publications.rwth-aachen.de/record/1015732 (CC BY 4.0).
"""

import sys

import pandas as pd

import bess_kpis as bk
from bess_kpis.datasets.m5bat import CITATION, M5BAT_LAYOUT, M5BAT_THRESHOLDS, PAPER_FIGURES, load_m5bat, reproduced

FORMATS = {"share": "{:.1%}", "kWh": "{:,.0f} kWh", "%": "{:.1f}%", "pp": "{:+.1f} pp", "h": "{:.2f} h", "s": "{:.0f} s", "kW": "{:.1f} kW"}


def fmt(value, unit, kpi=""):
    if value is None or pd.isna(value):
        return "n/a"
    if unit == "pp" and kpi in ("soc_gap_max", "soc_gap_mean"):  # these are sizes, not signed gaps
        return f"{value:.1f} pp"
    return FORMATS.get(unit, "{:,.0f}").format(value)


def main(path: str) -> None:
    tests = load_m5bat(path)
    results = {k: bk.waterfall(t.measurements, t.schedule, M5BAT_LAYOUT, M5BAT_THRESHOLDS) for k, t in tests.items()}

    table = results[1].kpis[["stage", "kpi", "unit"]].copy()
    for test_id, result in results.items():
        table[f"Test {test_id}"] = [fmt(v, u, k) for v, u, k in zip(result.kpis["value"], result.kpis["unit"], result.kpis["kpi"])]
    print(table.drop(columns="unit").to_string(index=False))

    print("\nAgainst the published figures:")
    for test_id, kpi, paper, unit, where in PAPER_FIGURES:
        ours = results[test_id].value(kpi)
        mark = "yes" if reproduced(ours, paper, unit) else "NO "
        print(f"  {mark}  Test {test_id}  {kpi:<40} paper {fmt(paper, unit, kpi):>10}  ours {fmt(ours, unit, kpi):>10}  ({where})")

    print("\nData:\n" + CITATION)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
