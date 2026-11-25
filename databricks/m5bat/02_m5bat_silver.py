# Databricks notebook source
# MAGIC %md
# MAGIC # M5BAT field tests: bronze into clean silver tables
# MAGIC
# MAGIC Turns the raw M5BAT tables into typed, time-aligned tables ready for analysis, and records every data-quality check in `silver_quality`.
# MAGIC Nothing is filled in or smoothed: gaps, duplicates and out-of-range values are counted, not fixed.
# MAGIC
# MAGIC **Source:** M. Celi Cortés, L. Koltermann, N. Nsir, J. van Ouwerkerk, D.U. Sauer, *Improving Real-World Execution of Optimized Trading Schedules
# MAGIC for Large-Scale Battery Storage Systems through Data-Driven Component Parametrization: Dataset*, RWTH Aachen, 2025,
# MAGIC [doi:10.18154/RWTH-2025-06555](https://doi.org/10.18154/RWTH-2025-06555), CC BY 4.0. Cite both the dataset and the paper
# MAGIC (*Applied Energy* 407, 127340) when using it.
# MAGIC
# MAGIC **What the data is** (from the dataset's supplementary file): two 72-hour intraday trading tests on M5BAT's four lithium manganese oxide (LMO) units,
# MAGIC 774 kWh each, each on its own 630 kW inverter, in pairs on two 1,260 kVA transformers.
# MAGIC Test 1 ran from 14 August 2023 and Test 2 from 28 May 2024. Measurements are every second; schedules are 15-minute steps from the M5Use optimiser.
# MAGIC Power is in kW, positive when discharging and negative when charging.
# MAGIC
# MAGIC **The one trap.** The schedule files' timestamps are not when the steps ran. Test 1's schedule is dated October 2022, the price period it was optimised on,
# MAGIC and the supplementary file gives the schedules UTC+1 but the measurements UTC+2. Lined up by time since each test started, schedule and measurement match
# MAGIC almost perfectly; lined up by the stated clocks they are an hour apart. So schedule steps are aligned by elapsed time, and the alignment check below proves it on every run.
# MAGIC
# MAGIC **Tables written**
# MAGIC - `silver_measurements`: one row per second per test, typed, with UTC time, elapsed seconds and the schedule step it falls in.
# MAGIC - `silver_schedule`: one row per 15-minute step per test, with the UTC time it actually ran.
# MAGIC - `silver_quality`: every check, its result, what was expected, and whether it passed.
# MAGIC
# MAGIC Run `01_m5bat_bronze` first.

# COMMAND ----------

from pyspark.sql import Window
from pyspark.sql import functions as F

CATALOG = "workspace"
SCHEMA = "m5bat"

MEAS_UTC_OFFSET = "+02:00"  # measurement clock, per the supplementary file (German summer time, no clock change inside either test)
STEP_S = 900  # schedule step: 15 minutes
INVERTER_RATING_KW = 630  # each LMO unit's inverter
RATING_TOLERANCE = 1.05  # flag inverter readings more than 5% above rating
MAX_ALIGNMENT_SHIFT = 8  # steps either side to test when checking the schedule alignment


def table(name):
    return f"{CATALOG}.{SCHEMA}.{name}"


try:
    spark.conf.set("spark.sql.session.timeZone", "UTC")  # show every timestamp in UTC
except Exception as err:
    print("Could not set the session time zone; timestamps are still stored correctly:", err)

UNITS = [1, 2, 3, 4]
SIGN = "(+ discharging, - charging)"

MEAS_COLUMNS = {"bess_soc": ("bess_soc_pct", "State of charge of the whole system at the end of the second, %"),
                "bess_power_ac": ("bess_power_ac_kw", f"Active power at the grid connection point, kW {SIGN}")}
for u in UNITS:
    MEAS_COLUMNS[f"lmo{u}_power_ac"] = (f"lmo{u}_power_ac_kw", f"AC power of LMO {u}'s inverter, kW {SIGN}")
for u in UNITS:
    MEAS_COLUMNS[f"lmo{u}_power_dc"] = (f"lmo{u}_power_dc_kw", f"DC power of LMO {u}'s inverter, kW {SIGN}")
for u in UNITS:
    MEAS_COLUMNS[f"lmo{u}_soc"] = (f"lmo{u}_soc_pct", f"State of charge of battery unit LMO {u} at the end of the second, %")

SCHED_COLUMNS = {"bess_soc": ("bess_soc_end_pct", "Planned state of charge of the whole system at the end of the step, %"),
                 "bess_power_ac": ("bess_power_ac_kw", f"Planned active power at the grid connection point, kW {SIGN}")}
for u in UNITS:
    SCHED_COLUMNS[f"lmo{u}_power_ac"] = (f"lmo{u}_power_ac_kw", f"Planned AC power of LMO {u}'s inverter, kW {SIGN}")
for u in UNITS:
    SCHED_COLUMNS[f"lmo{u}_power_dc"] = (f"lmo{u}_power_dc_kw", f"Planned DC power of LMO {u}'s inverter, kW {SIGN}")
SCHED_COLUMNS["trafo_lmo1_lmo2_power"] = ("trafo_lmo1_lmo2_power_kw", f"Planned power of the transformer for LMO 1 and 2, kW {SIGN}")
SCHED_COLUMNS["trafo_lmo3_lmo4_power"] = ("trafo_lmo3_lmo4_power_kw", f"Planned power of the transformer for LMO 3 and 4, kW {SIGN}")
for u in UNITS:
    SCHED_COLUMNS[f"lmo{u}_energy"] = (f"lmo{u}_energy_end_kwh", f"Planned energy content of LMO {u} at the end of the step, kWh")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Read bronze
# MAGIC The bronze tables are found through `bronze_files`, so this works whatever bronze named them.

# COMMAND ----------

bronze_files = spark.table(table("bronze_files"))


def bronze_for(pattern):
    names = [r.table for r in bronze_files.where(F.col("path").rlike(pattern)).select("table").distinct().collect()]
    if len(names) != 1:
        raise ValueError(f"Expected one bronze table for files matching {pattern!r}, found {names}. Run 01_m5bat_bronze first.")
    return spark.table(table(names[0]))


test_id = F.regexp_extract(F.col("_source_file"), r"test_(\d+)_", 1).cast("int")
meas_raw = bronze_for(r"test_\d+_measurement_data").withColumn("test_id", test_id)
sched_raw = bronze_for(r"test_\d+_schedule_data").withColumn("test_id", test_id)

missing = [c for c in MEAS_COLUMNS if c not in meas_raw.columns] + [c for c in SCHED_COLUMNS if c not in sched_raw.columns]
if missing:
    raise ValueError(f"Columns missing from bronze: {missing}")


def typed(mapping):
    return [F.col(src).cast("double").alias(dst, metadata={"comment": note}) for src, (dst, note) in mapping.items()]


# COMMAND ----------

# MAGIC %md
# MAGIC ## Measurements
# MAGIC Time as written is read as UTC+2 and stored in UTC. `elapsed_s` counts seconds from each test's first sample, and `step` is the 15-minute schedule step that second falls in.
# MAGIC The final sample of each test (exactly 72 hours in) falls after the last step and has `in_schedule = false`.

# COMMAND ----------

n_steps = sched_raw.groupBy("test_id").agg(F.count("*").alias("n_steps"))

meas = meas_raw.withColumn(
    "ts_utc", F.to_timestamp(F.concat(F.col("timestamp"), F.lit(MEAS_UTC_OFFSET)), "yyyy-MM-dd HH:mm:ssXXX")
)
starts = meas.groupBy("test_id").agg(F.min("ts_utc").alias("test_start_utc"))

meas = (
    meas.join(starts, "test_id")
    .join(n_steps, "test_id", "left")
    .withColumn("elapsed_s", (F.col("ts_utc").cast("long") - F.col("test_start_utc").cast("long")).cast("int"))
    .withColumn("step", F.floor(F.col("elapsed_s") / STEP_S).cast("int"))
    .withColumn("in_schedule", F.col("step") < F.col("n_steps"))
)

silver_meas = meas.select(
    "test_id",
    F.col("ts_utc").alias("ts_utc", metadata={"comment": "Time of the sample, UTC"}),
    F.col("timestamp").alias("ts_source", metadata={"comment": f"Time as written in the source file (UTC{MEAS_UTC_OFFSET})"}),
    F.col("elapsed_s").alias("elapsed_s", metadata={"comment": "Seconds since the test's first sample"}),
    F.col("step").alias("step", metadata={"comment": "15-minute schedule step the second falls in, from 0"}),
    F.col("in_schedule").alias("in_schedule", metadata={"comment": "False for samples after the last schedule step"}),
    *typed(MEAS_COLUMNS),
    "_source_file",
)
silver_meas.write.mode("overwrite").option("overwriteSchema", True).saveAsTable(table("silver_measurements"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Schedules
# MAGIC Steps are numbered in time order from 0. `step_start_utc` is when the step actually ran: the test's first measured second plus 15 minutes per step.
# MAGIC `ts_label_source` keeps the file's own timestamp for reference only.

# COMMAND ----------

label = F.to_timestamp(F.col("timestamp"), "yyyy-MM-dd HH:mm:ss")
sched = (
    sched_raw.withColumn("label_ts", label)
    .withColumn("step", (F.row_number().over(Window.partitionBy("test_id").orderBy("label_ts")) - 1).cast("int"))
    .join(starts, "test_id", "left")
    .withColumn("step_start_utc", F.timestamp_seconds(F.col("test_start_utc").cast("long") + F.col("step") * STEP_S))
)

silver_sched = sched.select(
    "test_id",
    F.col("step").alias("step", metadata={"comment": "15-minute step, from 0, in time order"}),
    F.col("step_start_utc").alias("step_start_utc", metadata={"comment": "When the step ran: test start plus 15 minutes per step, UTC"}),
    F.col("timestamp").alias(
        "ts_label_source",
        metadata={"comment": "Timestamp as written in the schedule file. Not when the step ran (Test 1's is the Oct 2022 price period); use step_start_utc"},
    ),
    *typed(SCHED_COLUMNS),
    "_source_file",
)
silver_sched.write.mode("overwrite").option("overwriteSchema", True).saveAsTable(table("silver_schedule"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Alignment check
# MAGIC Correlates each scheduled step's grid-point power with the measured average for that step, shifting the schedule up to two hours either way.
# MAGIC The best match should be at shift 0. If it isn't, the alignment is wrong and nothing downstream can be trusted.

# COMMAND ----------

m_tbl = spark.table(table("silver_measurements"))
s_tbl = spark.table(table("silver_schedule"))

measured_steps = (
    m_tbl.where("in_schedule")
    .groupBy("test_id", "step")
    .agg(F.avg("bess_power_ac_kw").alias("measured_kw"))
    .withColumnRenamed("test_id", "m_test")
    .withColumnRenamed("step", "m_step")
)
shifts = spark.range(-MAX_ALIGNMENT_SHIFT, MAX_ALIGNMENT_SHIFT + 1).withColumnRenamed("id", "shift")
alignment = (
    s_tbl.select("test_id", "step", F.col("bess_power_ac_kw").alias("scheduled_kw"))
    .crossJoin(shifts)
    .join(
        measured_steps,
        (F.col("m_test") == F.col("test_id")) & (F.col("m_step") == F.col("step") + F.col("shift")),
    )
    .groupBy("test_id", "shift")
    .agg(F.corr("scheduled_kw", "measured_kw").alias("correlation"), F.count("*").alias("steps_compared"))
    .orderBy("test_id", "shift")
)
alignment_rows = alignment.collect()
display(alignment)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Quality checks
# MAGIC Every check is written to `silver_quality` with its value, what was expected and whether it passed.

# COMMAND ----------

checks = []  # (test_id, dataset, check, column, value, expected, ok, note)


def add(test, dataset, check, value, expected, ok=None, column=None, note=None):
    value = None if value is None else float(value)
    expected = None if expected is None else float(expected)
    if ok is None:
        ok = value == expected
    checks.append((int(test), dataset, check, column, value, expected, bool(ok), note))


# Measurements: completeness and timing
order = Window.partitionBy("test_id").orderBy("ts_utc")
gaps = (
    meas.where(F.col("ts_utc").isNotNull())
    .withColumn("gap_s", F.col("ts_utc").cast("long") - F.lag(F.col("ts_utc").cast("long")).over(order))
    .groupBy("test_id")
    .agg(F.max("gap_s").alias("longest_gap_s"))
)
timing = (
    meas.groupBy("test_id")
    .agg(
        F.count("*").alias("rows"),
        F.countDistinct("ts_utc").alias("distinct_ts"),
        F.max("elapsed_s").alias("max_elapsed"),
        F.sum(F.col("ts_utc").isNull().cast("int")).alias("ts_unparseable"),
        F.countDistinct("_source_file").alias("files"),
        F.first("n_steps").alias("n_steps"),
    )
    .join(gaps, "test_id", "left")
    .collect()
)
step_counts = {
    (r.test_id, r.step): r.n
    for r in meas.where("in_schedule").groupBy("test_id", "step").agg(F.count("*").alias("n")).collect()
}
for r in timing:
    expected_rows = r.max_elapsed + 1
    add(r.test_id, "measurements", "rows", r.rows, expected_rows, note="one per second from first to last sample")
    add(r.test_id, "measurements", "duplicate_timestamps", r.rows - r.distinct_ts, 0)
    add(r.test_id, "measurements", "missing_seconds", expected_rows - r.distinct_ts, 0)
    add(r.test_id, "measurements", "longest_gap_s", r.longest_gap_s, 1)
    add(r.test_id, "measurements", "timestamp_unparseable", r.ts_unparseable, 0)
    add(r.test_id, "measurements", "source_files", r.files, 1, note="more than one means the same test was loaded twice")
    short = sum(1 for s in range(r.n_steps or 0) if step_counts.get((r.test_id, s), 0) < STEP_S)
    add(r.test_id, "measurements", "steps_incomplete", short, 0, note=f"schedule steps with fewer than {STEP_S} seconds of data")
    expected_steps = r.max_elapsed // STEP_S
    add(r.test_id, "schedule", "rows", r.n_steps, expected_steps, note="72 hours of 15-minute steps")


def value_checks(raw, mapping, dataset):
    """Missing and unparseable values for every column."""
    aggs = []
    for src, (dst, _) in mapping.items():
        aggs.append(F.sum(F.col(src).isNull().cast("int")).alias(f"{dst}__null"))
        aggs.append(F.sum((F.col(src).isNotNull() & F.col(src).cast("double").isNull()).cast("int")).alias(f"{dst}__bad"))
    for r in raw.groupBy("test_id").agg(*aggs).collect():
        for src, (dst, _) in mapping.items():
            add(r.test_id, dataset, "missing_values", r[f"{dst}__null"], 0, column=dst)
            add(r.test_id, dataset, "unparseable_values", r[f"{dst}__bad"], 0, column=dst)


value_checks(meas_raw, MEAS_COLUMNS, "measurements")
value_checks(sched_raw, SCHED_COLUMNS, "schedule")

# Measurements: physical range
soc_cols = ["bess_soc_pct"] + [f"lmo{u}_soc_pct" for u in UNITS]
ac_cols = [f"lmo{u}_power_ac_kw" for u in UNITS]
limit = INVERTER_RATING_KW * RATING_TOLERANCE
ranges = m_tbl.groupBy("test_id").agg(
    *[F.sum(((F.col(c) < 0) | (F.col(c) > 100)).cast("int")).alias(f"{c}__out") for c in soc_cols],
    *[F.sum((F.abs(F.col(c)) > limit).cast("int")).alias(f"{c}__over") for c in ac_cols],
    *[F.min(c).alias(f"{c}__min") for c in soc_cols],
).collect()
for r in ranges:
    for c in soc_cols:
        add(r.test_id, "measurements", "soc_outside_0_100", r[f"{c}__out"], 0, column=c)
        add(r.test_id, "measurements", "soc_minimum_pct", r[f"{c}__min"], None, ok=True, column=c,
            note="for information: how close the unit came to empty")
    for c in ac_cols:
        add(r.test_id, "measurements", "inverter_above_rating", r[f"{c}__over"], 0, column=c,
            note=f"seconds above {limit:.0f} kW ({INVERTER_RATING_KW} kW rating + {RATING_TOLERANCE - 1:.0%})")

# Schedule: step spacing
label_gaps = (
    sched.withColumn("gap_s", F.col("label_ts").cast("long") - F.lag(F.col("label_ts").cast("long")).over(Window.partitionBy("test_id").orderBy("label_ts")))
    .groupBy("test_id")
    .agg(F.sum((F.col("gap_s") != STEP_S).cast("int")).alias("bad_gaps"))
    .collect()
)
for r in label_gaps:
    add(r.test_id, "schedule", "steps_not_15_min_apart", r.bad_gaps or 0, 0)

# Schedule alignment
for test in sorted({r.test_id for r in alignment_rows}):
    rows = [r for r in alignment_rows if r.test_id == test]
    best = max(rows, key=lambda r: r.correlation if r.correlation is not None else -2)
    at_zero = next((r.correlation for r in rows if r.shift == 0), None)
    add(test, "schedule", "alignment_best_shift_steps", best.shift, 0,
        note="shift of the schedule against the measurements that matches best; 0 means aligned by elapsed time")
    add(test, "schedule", "alignment_correlation", at_zero, None, ok=at_zero is not None and at_zero >= 0.95,
        note="correlation of scheduled and measured grid-point power per step at shift 0; should be 0.95 or more")

quality = spark.createDataFrame(
    checks,
    "test_id int, dataset string, check string, column string, value double, expected double, ok boolean, note string",
)
quality.write.mode("overwrite").option("overwriteSchema", True).saveAsTable(table("silver_quality"))

for name, text in [
    ("silver_measurements", "M5BAT field tests, one row per second per test, typed and in UTC. Source: doi:10.18154/RWTH-2025-06555 (CC BY 4.0)."),
    ("silver_schedule", "M5BAT optimised schedules, one row per 15-minute step per test, aligned to when each step ran. Source: doi:10.18154/RWTH-2025-06555 (CC BY 4.0)."),
    ("silver_quality", "Data-quality checks on the M5BAT silver tables: value, expected value and pass or fail."),
]:
    try:
        spark.sql(f"COMMENT ON TABLE {table(name)} IS '{text}'")
    except Exception:
        pass  # table comments are a nicety; the data is written either way

# COMMAND ----------

# MAGIC %md
# MAGIC ## Summary

# COMMAND ----------

failed = quality.where("NOT ok").orderBy("test_id", "dataset", "check", "column")
n_failed = failed.count()
utc_text = lambda c: F.date_format(c, "yyyy-MM-dd HH:mm:ss")  # format in Spark: Python would show collected times in the machine's own zone
for r in (
    m_tbl.groupBy("test_id")
    .agg(utc_text(F.min("ts_utc")).alias("start"), utc_text(F.max("ts_utc")).alias("end"), F.count("*").alias("rows"))
    .orderBy("test_id")
    .collect()
):
    n_sched = s_tbl.where(F.col("test_id") == r.test_id).count()
    corr = next((c[4] for c in checks if c[0] == r.test_id and c[2] == "alignment_correlation"), None)
    print(f"Test {r.test_id}: {r.rows:,} seconds from {r.start} to {r.end} UTC; {n_sched} schedule steps; "
          f"schedule-to-measurement correlation {corr:.4f}")
print()
print(f"{len(checks)} checks, {n_failed} failed." if n_failed else f"All {len(checks)} checks passed.")
if n_failed:
    display(failed)
