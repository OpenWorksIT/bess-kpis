# Databricks reference pipeline: M5BAT

Three notebooks that take the public M5BAT field-test dataset from raw files to the loss waterfall in Unity Catalog, using the same definitions as the bess-kpis library. They run on serverless compute, including Databricks Free Edition.

| Notebook | Writes | What it does |
| --- | --- | --- |
| `m5bat/01_m5bat_bronze.py` | `bronze_*` tables, `bronze_columns`, `bronze_files` | Unpacks archives in the volume and loads every file as received: all values as text, the source file on every row, the original headers kept |
| `m5bat/02_m5bat_silver.py` | `silver_measurements`, `silver_schedule`, `silver_quality` | Types the data, converts times to UTC, aligns each schedule step by elapsed time and records every data-quality check (gaps, duplicates, ranges, alignment) without filling anything in |
| `m5bat/03_m5bat_gold.py` | `gold_kpis`, `gold_steps`, `gold_energy_balance`, `gold_losses`, `gold_unit_capacity`, `gold_unit_availability`, `gold_response_delay`, `gold_reproduction` | Computes the waterfall and checks each result against the figures published in the article; stops if any silver check failed |

## Running it

1. Import the three notebooks: **Workspace → your folder → ⋮ → Import → File**. Import from the Workspace page; importing from the notebook editor's side panel fails.
2. Run the first cell of `01_m5bat_bronze`. It creates the `m5bat` schema and a `raw` volume in the `workspace` catalog (change `CATALOG` at the top of each notebook if yours differs).
3. Download `Dataset.zip` from the [dataset record](https://publications.rwth-aachen.de/record/1015732) and upload it through **Catalog → workspace → m5bat → Volumes → raw → Upload to this volume**. (Uploading to a Workspace folder called "Volumes" is not the same thing.)
4. Run the three notebooks in order.

`gold_reproduction` should show every row as reproduced.

## Notes

- The schedule files' timestamps aren't when the steps ran: Test 1's is dated October 2022, the price period it was optimised on. Silver aligns steps by elapsed time and checks the alignment on every run.
- The notebooks are plain Spark and don't import bess-kpis, so they run without installing anything; the library's tests and the gold notebook's reproduction table check the same published figures.

Data: Celi Cortés et al., RWTH Aachen, 2025, [doi:10.18154/RWTH-2025-06555](https://doi.org/10.18154/RWTH-2025-06555), CC BY 4.0.
