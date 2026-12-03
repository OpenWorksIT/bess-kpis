# Databricks notebook source
# MAGIC %md
# MAGIC # M5BAT field tests: the loss waterfall (gold)
# MAGIC
# MAGIC Computes the numbers for the paper's results table from the silver tables, and books every loss to one stage of the waterfall:
# MAGIC **availability → capability → efficiency → execution**. Each number is written to `gold_kpis` with its stage, unit and a note on how it was measured.
# MAGIC
# MAGIC **Source:** M5BAT field test dataset, RWTH Aachen, [doi:10.18154/RWTH-2025-06555](https://doi.org/10.18154/RWTH-2025-06555), CC BY 4.0,
# MAGIC with M. Celi Cortés et al., *Applied Energy* 407 (2026) 127340. Test 1 is the benchmark; Test 2 used the improved parametrisation.
# MAGIC
# MAGIC **Tables written**
# MAGIC - `gold_kpis`: every result, by test and waterfall stage.
# MAGIC - `gold_steps`: each 15-minute step, planned against measured, with any shortfall booked to capability or execution.
# MAGIC - `gold_energy_balance` and `gold_losses`: energy in and out at the grid point, the inverters and the batteries, and where the losses went.
# MAGIC - `gold_unit_capacity`: usable energy per unit against nameplate and against what the optimiser assumed.
# MAGIC - `gold_unit_availability`: whether any unit dropped out while the system was running.
# MAGIC - `gold_response_delay`: how many seconds the measurements' timestamps trail the schedule (a logging offset, see below).
# MAGIC - `gold_reproduction`: our numbers against every figure the paper publishes, and whether they match.
# MAGIC
# MAGIC **How each stage is measured**
# MAGIC - *Availability:* a unit counts as dropped out if it delivers nothing for at least a minute while the system runs above 1.5 MW.
# MAGIC - *Capability:* usable energy is DC energy discharged per percentage point of state of charge, scaled to 100%. It is compared with the 774 kWh nameplate and with the capacity the optimiser planned with.
# MAGIC   A schedule shortfall in a step where the battery went outside 10–80% charge is booked here: the paper's stress tests show the LMO units deliver full power only inside that window.
# MAGIC - *Efficiency:* round-trip efficiency is measured over the longest stretch of each test that starts and ends at the same state of charge, so no stored energy is counted as a loss.
# MAGIC   Comparing grid point, inverter AC and DC splits the losses between transformers and auxiliaries, inverters and batteries.
# MAGIC - *Execution:* each step's measured grid-point energy against its scheduled energy. The measured power appears to trail the schedule by 7 s in Test 1 and 12 s in
# MAGIC   Test 2. The dataset's corresponding author confirmed (3 December 2026) that this is an offset in the logging timestamps, not a delay in the battery's response,
# MAGIC   so it is removed before anything is booked; what it would wrongly show as undelivered is reported under *data*, not as a loss.
# MAGIC
# MAGIC Run `01_m5bat_bronze` and `02_m5bat_silver` first. This notebook stops if any silver quality check failed.

# COMMAND ----------

from pyspark.sql import Window
from pyspark.sql import functions as F

CATALOG = "workspace"
SCHEMA = "m5bat"

UNITS = [1, 2, 3, 4]
H = 1 / 3600  # hours per one-second sample
STEP_H = 0.25  # hours per schedule step
SOC_LOW, SOC_HIGH = 10.0, 80.0  # full power only inside this window (paper, section 3.4, from Koltermann et al.'s stress tests)
WINDOW_SOC_TOLERANCE = 0.05  # percentage points: how close "the same state of charge" must be
IDLE_KW = 1.0  # a unit below this is delivering nothing
SYSTEM_RUNNING_KW = 1500.0  # the system counts as running above this at the grid point
DROPOUT_S = 60  # a unit idle this long while the system runs has dropped out
DISCHARGE_MIN_KW = 50.0  # seconds used to measure usable energy
NOMINAL_UNIT_KWH = 774.0  # nameplate per LMO unit, from the dataset's supplementary file
MAX_DELAY_S = 30  # longest response delay to test, seconds
OFFSET_IS_LOGGING = True  # the measured delay is the logger's clock, not the battery (confirmed by the dataset's corresponding author, 3 December 2026)
SOC_GAP_THRESHOLD_PP = 5.0  # the paper's threshold for a schedule needing an update
TEST_NAMES = {1: "Benchmark (Test 1)", 2: "Improved (Test 2)"}


def table(name):
    return f"{CATALOG}.{SCHEMA}.{name}"


def save(df, name, comment):
    df.write.mode("overwrite").option("overwriteSchema", True).saveAsTable(table(name))
    try:
        spark.sql(f"COMMENT ON TABLE {table(name)} IS '{comment}'")
    except Exception:
        pass  # table comments are a nicety


failed_checks = spark.table(table("silver_quality")).where("NOT ok").count()
if failed_checks:
    raise RuntimeError(f"{failed_checks} silver quality checks failed: fix silver before computing gold.")

meas = spark.table(table("silver_measurements"))
sched = spark.table(table("silver_schedule"))
AC = [f"lmo{u}_power_ac_kw" for u in UNITS]
DC = [f"lmo{u}_power_dc_kw" for u in UNITS]

kpis = []  # (test_id, stage, kpi, value, unit, note)


def kpi(test, stage, name, value, unit, note):
    kpis.append((int(test), stage, name, None if value is None else float(value), unit, note))


# COMMAND ----------

# MAGIC %md
# MAGIC ## Availability
# MAGIC One row per unit per second, then the longest stretch each unit sat idle while the system was running.

# COMMAND ----------

units = meas.select(
    "test_id",
    "elapsed_s",
    "bess_power_ac_kw",
    F.explode(
        F.array(
            *[
                F.struct(
                    F.lit(u).alias("unit"),
                    F.col(f"lmo{u}_power_ac_kw").alias("ac_kw"),
                    F.col(f"lmo{u}_power_dc_kw").alias("dc_kw"),
                    F.col(f"lmo{u}_soc_pct").alias("soc_pct"),
                )
                for u in UNITS
            ]
        )
    ).alias("u"),
).select("test_id", "elapsed_s", "bess_power_ac_kw", "u.*")

running = F.abs(F.col("bess_power_ac_kw")) > SYSTEM_RUNNING_KW
idle_runs = (
    units.where(running & (F.abs(F.col("ac_kw")) < IDLE_KW))
    # consecutive idle seconds share the same value of elapsed_s minus their position
    .withColumn("run", F.col("elapsed_s") - F.row_number().over(Window.partitionBy("test_id", "unit").orderBy("elapsed_s")))
    .groupBy("test_id", "unit", "run")
    .agg(F.count("*").alias("seconds"))
)
running_s = units.where(running).groupBy("test_id", "unit").agg(F.count("*").alias("running_s"))
availability = (
    running_s.join(
        idle_runs.groupBy("test_id", "unit").agg(
            F.max("seconds").alias("longest_idle_s"),
            F.sum(F.when(F.col("seconds") >= DROPOUT_S, F.col("seconds")).otherwise(0)).alias("dropout_s"),
            F.sum((F.col("seconds") >= DROPOUT_S).cast("int")).alias("dropouts"),
        ),
        ["test_id", "unit"],
        "left",
    )
    .fillna(0, ["longest_idle_s", "dropout_s", "dropouts"])
    .withColumn("availability", 1 - F.col("dropout_s") / F.col("running_s"))
    .orderBy("test_id", "unit")
)
save(availability, "gold_unit_availability", "M5BAT: unit dropouts while the system ran above 1.5 MW")

for r in availability.groupBy("test_id").agg(
    F.sum("dropouts").alias("dropouts"), F.max("longest_idle_s").alias("longest"),
    (1 - F.sum("dropout_s") / F.sum("running_s")).alias("availability"),
).collect():
    kpi(r.test_id, "availability", "unit_dropouts", r.dropouts, "count",
        f"units idle for {DROPOUT_S} s or more while the system ran above {SYSTEM_RUNNING_KW / 1000:.1f} MW")
    kpi(r.test_id, "availability", "longest_unit_idle_while_running", r.longest, "s",
        "longest stretch any unit sat idle while the system ran; short stretches are the power distribution switching units")
    kpi(r.test_id, "availability", "unit_availability", r.availability, "share", "time-based, over seconds the system was running")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Capability
# MAGIC Usable energy per unit from the measured DC energy and state of charge, against nameplate and against the optimiser's own assumption.

# COMMAND ----------

unit_order = Window.partitionBy("test_id", "unit").orderBy("elapsed_s")
capacity = (
    units.withColumn("soc_drop_pct", F.lag("soc_pct").over(unit_order) - F.col("soc_pct"))
    .where(F.col("dc_kw") > DISCHARGE_MIN_KW)
    .groupBy("test_id", "unit")
    .agg((F.sum("dc_kw") * H).alias("dc_discharged_kwh"), F.sum("soc_drop_pct").alias("soc_drop_pct"))
    .withColumn("usable_kwh", F.col("dc_discharged_kwh") / F.col("soc_drop_pct") * 100)
)

# The capacity the optimiser planned with: planned energy content divided by planned state of charge, per unit.
energy = sum(F.col(f"lmo{u}_energy_end_kwh") for u in UNITS)
planned_capacity = (
    sched.where(F.col("bess_soc_end_pct") > 5)
    .groupBy("test_id")
    .agg(F.percentile_approx(energy / (F.col("bess_soc_end_pct") / 100) / len(UNITS), 0.5).alias("optimiser_kwh"))
)
capacity = (
    capacity.join(planned_capacity, "test_id", "left")
    .withColumn("nominal_kwh", F.lit(NOMINAL_UNIT_KWH))
    .withColumn("share_of_nominal", F.col("usable_kwh") / F.col("nominal_kwh"))
    .withColumn("optimiser_overestimate", F.col("optimiser_kwh") / F.col("usable_kwh") - 1)
    .orderBy("test_id", "unit")
)
save(capacity, "gold_unit_capacity", "M5BAT: usable energy per unit against nameplate and the optimiser assumption")

for r in capacity.groupBy("test_id").agg(
    F.avg("usable_kwh").alias("usable"), F.min("usable_kwh").alias("usable_min"),
    F.first("optimiser_kwh").alias("optimiser"),
).collect():
    kpi(r.test_id, "capability", "usable_energy_per_unit", r.usable, "kWh",
        f"DC energy discharged per 100% state of charge, average of the four units (lowest {r.usable_min:.0f} kWh); nameplate {NOMINAL_UNIT_KWH:.0f} kWh")
    kpi(r.test_id, "capability", "usable_share_of_nameplate", r.usable / NOMINAL_UNIT_KWH, "share", "usable energy against nameplate")
    kpi(r.test_id, "capability", "optimiser_capacity_per_unit", r.optimiser, "kWh", "planned energy content divided by planned state of charge")
    kpi(r.test_id, "capability", "optimiser_capacity_overestimate", r.optimiser / r.usable - 1, "share",
        "how much more energy the optimiser assumed each unit holds than the measurements show")

for r in meas.groupBy("test_id").agg(
    F.min("bess_soc_pct").alias("lo"), F.max("bess_soc_pct").alias("hi"),
    F.min(F.least(*[F.col(f"lmo{u}_soc_pct") for u in UNITS])).alias("unit_lo"),
).collect():
    kpi(r.test_id, "capability", "system_soc_range_min", r.lo, "%", "lowest state of charge of the whole system")
    kpi(r.test_id, "capability", "system_soc_range_max", r.hi, "%", "highest state of charge of the whole system")
    kpi(r.test_id, "capability", "unit_soc_min", r.unit_lo, "%", "lowest state of charge of any single unit")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Efficiency
# MAGIC The window for each test runs from its first second to the last second the system is back at its starting state of charge.

# COMMAND ----------

start_soc = meas.where("elapsed_s = 0").select("test_id", F.col("bess_soc_pct").alias("soc0"))
window_end = (
    meas.join(start_soc, "test_id")
    .where(F.abs(F.col("bess_soc_pct") - F.col("soc0")) <= WINDOW_SOC_TOLERANCE)
    .groupBy("test_id")
    .agg(F.max("elapsed_s").alias("window_end_s"))
)
window = meas.join(window_end, "test_id").where(F.col("elapsed_s") < F.col("window_end_s"))


def out_kwh(cols):  # energy delivered (positive power), summed per unit
    return F.sum(sum(F.greatest(F.col(c), F.lit(0.0)) for c in cols)) * H


def in_kwh(cols):  # energy taken in (negative power), summed per unit
    return F.sum(sum(F.greatest(-F.col(c), F.lit(0.0)) for c in cols)) * H


balance_rows = (
    window.groupBy("test_id")
    .agg(
        F.max("window_end_s").alias("window_end_s"),
        in_kwh(["bess_power_ac_kw"]).alias("grid_in"), out_kwh(["bess_power_ac_kw"]).alias("grid_out"),
        in_kwh(AC).alias("ac_in"), out_kwh(AC).alias("ac_out"),
        in_kwh(DC).alias("dc_in"), out_kwh(DC).alias("dc_out"),
    )
    .orderBy("test_id")
    .collect()
)

balance, losses = [], []
for r in balance_rows:
    hours = r.window_end_s / 3600
    for level, e_in, e_out in [("grid_point", r.grid_in, r.grid_out), ("inverter_ac", r.ac_in, r.ac_out), ("dc", r.dc_in, r.dc_out)]:
        balance.append((r.test_id, level, e_in, e_out, e_out / e_in, hours))
    parts = {
        "transformers_and_auxiliaries": (r.grid_in - r.ac_in) + (r.ac_out - r.grid_out),
        "inverters": (r.ac_in - r.dc_in) + (r.dc_out - r.ac_out),
        "batteries": r.dc_in - r.dc_out,
    }
    total = r.grid_in - r.grid_out
    for part, loss in parts.items():
        losses.append((r.test_id, part, loss, loss / total))

    note = f"over the first {hours:.1f} h, which start and end at the same state of charge"
    kpi(r.test_id, "efficiency", "rte_grid_point", r.grid_out / r.grid_in, "share", f"round-trip efficiency at the grid connection, auxiliaries included, {note}")
    kpi(r.test_id, "efficiency", "rte_inverter_ac", r.ac_out / r.ac_in, "share", f"round-trip efficiency at the inverters' AC side, {note}")
    kpi(r.test_id, "efficiency", "rte_dc", r.dc_out / r.dc_in, "share", f"round-trip efficiency at the batteries' DC terminals, {note}")
    rte_grid, rte_ac, rte_dc = r.grid_out / r.grid_in, r.ac_out / r.ac_in, r.dc_out / r.dc_in
    kpi(r.test_id, "efficiency", "rte_transformers_and_auxiliaries", rte_grid / rte_ac, "share", f"round trip through the transformers, auxiliaries included, {note}")
    kpi(r.test_id, "efficiency", "rte_inverters", rte_ac / rte_dc, "share", f"round trip through the inverters, {note}")
    kpi(r.test_id, "efficiency", "losses_total", total, "kWh", note)
    for part, loss in parts.items():
        kpi(r.test_id, "efficiency", f"losses_{part}", loss, "kWh", note)
    kpi(r.test_id, "efficiency", "conversion_share_of_losses", (parts["transformers_and_auxiliaries"] + parts["inverters"]) / total, "share",
        "share of all losses in the inverters, transformers and auxiliaries rather than the batteries")
    kpi(r.test_id, "efficiency", "efficiency_window", hours, "h", "length of the window used for the efficiency figures")

save(
    spark.createDataFrame(balance, "test_id int, level string, energy_in_kwh double, energy_out_kwh double, rte double, window_h double"),
    "gold_energy_balance", "M5BAT: energy in and out at grid point, inverter AC and DC over a window that starts and ends at the same state of charge",
)
save(
    spark.createDataFrame(losses, "test_id int, component string, loss_kwh double, share_of_losses double"),
    "gold_losses", "M5BAT: where the round-trip losses went",
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Response delay
# MAGIC Shifts the measurements 0–30 seconds against the schedule and keeps the shift with the smallest error, per test.

# COMMAND ----------

lags = spark.range(0, MAX_DELAY_S + 1).withColumnRenamed("id", "delay_s")
sched_kw = sched.select("test_id", "step", F.col("bess_power_ac_kw").alias("scheduled_kw"))
delay_fit = (
    meas.select("test_id", "elapsed_s", "bess_power_ac_kw")
    .crossJoin(lags)
    .withColumn("step", F.floor((F.col("elapsed_s") - F.col("delay_s")) / 900).cast("int"))
    .join(sched_kw, ["test_id", "step"])
    .withColumn("error_kw", F.col("bess_power_ac_kw") - F.col("scheduled_kw"))
    .groupBy("test_id", "delay_s")
    .agg(F.sqrt(F.avg(F.col("error_kw") * F.col("error_kw"))).alias("rmse_kw"), F.avg(F.abs("error_kw")).alias("mean_abs_error_kw"))
    .withColumn("best", F.row_number().over(Window.partitionBy("test_id").orderBy("rmse_kw")) == 1)
    .orderBy("test_id", "delay_s")
)
save(delay_fit, "gold_response_delay", "M5BAT: error between measured and scheduled grid-point power for each assumed response delay")
best_delay = spark.table(table("gold_response_delay")).where("best").select("test_id", "delay_s", "rmse_kw", "mean_abs_error_kw")

for r in best_delay.collect():
    at_zero = spark.table(table("gold_response_delay")).where((F.col("test_id") == r.test_id) & (F.col("delay_s") == 0)).first()
    errors = f"per-second error {at_zero.rmse_kw:.0f} kW RMS without the shift, {r.rmse_kw:.0f} kW with it"
    if OFFSET_IS_LOGGING:
        kpi(r.test_id, "data", "logging_offset", r.delay_s, "s",
            f"the logger's timestamps run this far behind the schedule; removed before anything is booked, as it is the clock, not the battery; {errors}")
    else:
        kpi(r.test_id, "execution", "response_delay", r.delay_s, "s", f"measured power trails the schedule by this much; {errors}")
    removed = "the logging offset" if OFFSET_IS_LOGGING else "the response delay"
    kpi(r.test_id, "execution", "tracking_error_rms_delay_corrected", r.rmse_kw, "kW", f"per-second error after removing {removed}")
    kpi(r.test_id, "execution", "tracking_error_mean_abs_delay_corrected", r.mean_abs_error_kw, "kW", f"per-second mean absolute error after removing {removed}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Execution
# MAGIC Each step's measured grid-point energy against its schedule, with the logging offset removed (and, for comparison, on the clock as logged).
# MAGIC A shortfall is energy scheduled in one direction but not delivered in it; over-delivery counts as deviation but not as shortfall.
# MAGIC The shortfall splits into two parts that add up: **capability** (shortfall in steps outside 10–80% charge) and **other execution** (shortfall everywhere else).
# MAGIC What the offset alone would wrongly add, taking the timestamps as they are, is reported under **data**, not as a loss.

# COMMAND ----------

corrected = (
    meas.join(best_delay.select("test_id", "delay_s"), "test_id")
    .where(F.col("elapsed_s") >= F.col("delay_s"))
    .withColumn("step", F.floor((F.col("elapsed_s") - F.col("delay_s")) / 900).cast("int"))
    .groupBy("test_id", "step")
    .agg((F.avg("bess_power_ac_kw") * STEP_H).alias("measured_kwh_delay_corrected"))
)


def shortfall(measured):
    return F.greatest(F.lit(0.0), F.signum("scheduled_kwh") * (F.col("scheduled_kwh") - F.col(measured)))


steps = (
    meas.where("in_schedule")
    .groupBy("test_id", "step")
    .agg(
        (F.avg("bess_power_ac_kw") * STEP_H).alias("measured_kwh"),
        F.min("bess_soc_pct").alias("soc_min_pct"),
        F.max("bess_soc_pct").alias("soc_max_pct"),
        F.max_by("bess_soc_pct", "elapsed_s").alias("measured_soc_end_pct"),
        F.count("*").alias("seconds"),
    )
    .join(
        sched.select(
            "test_id", "step", "step_start_utc",
            (F.col("bess_power_ac_kw") * STEP_H).alias("scheduled_kwh"),
            F.col("bess_soc_end_pct").alias("planned_soc_end_pct"),
        ),
        ["test_id", "step"],
    )
    .join(corrected, ["test_id", "step"], "left")
    .withColumn("direction", F.when(F.col("scheduled_kwh") > 0.25, "discharge").when(F.col("scheduled_kwh") < -0.25, "charge").otherwise("idle"))
    .withColumn("deviation_kwh", F.abs(F.col("measured_kwh") - F.col("scheduled_kwh")))
    .withColumn("deviation_delay_corrected_kwh", F.abs(F.col("measured_kwh_delay_corrected") - F.col("scheduled_kwh")))
    .withColumn("shortfall_kwh", shortfall("measured_kwh"))
    .withColumn("shortfall_delay_corrected_kwh", shortfall("measured_kwh_delay_corrected"))
    .withColumn("response_delay_kwh", F.col("shortfall_kwh") - F.col("shortfall_delay_corrected_kwh"))
    .withColumn("outside_full_power_window", (F.col("soc_min_pct") < SOC_LOW) | (F.col("soc_max_pct") > SOC_HIGH))
    .withColumn(
        "shortfall_stage",
        F.when(F.col("shortfall_delay_corrected_kwh") < 0.001, F.lit(None).cast("string"))
        .when(F.col("outside_full_power_window"), "capability")
        .otherwise("execution"),
    )
    .withColumn("soc_gap_pp", F.col("measured_soc_end_pct") - F.col("planned_soc_end_pct"))
    .orderBy("test_id", "step")
)
save(steps, "gold_steps", "M5BAT: every 15-minute step, planned against measured, shortfalls booked to a waterfall stage")

outside = F.col("outside_full_power_window")
in_window = ~outside
for r in spark.table(table("gold_steps")).groupBy("test_id").agg(
    F.sum(F.abs("scheduled_kwh")).alias("throughput"),
    F.sum("deviation_kwh").alias("deviation"),
    F.sum("deviation_delay_corrected_kwh").alias("deviation_corrected"),
    F.sum("shortfall_kwh").alias("shortfall"),
    F.sum("shortfall_delay_corrected_kwh").alias("shortfall_corrected"),
    F.sum(F.when(outside, F.col("shortfall_delay_corrected_kwh")).otherwise(0)).alias("short_cap"),
    F.sum(F.when(in_window, F.col("shortfall_delay_corrected_kwh")).otherwise(0)).alias("short_exec"),
    F.sum((F.col("shortfall_stage") == "capability").cast("int")).alias("steps_cap"),
    F.max(F.abs("soc_gap_pp")).alias("gap_max"),
    F.avg(F.abs("soc_gap_pp")).alias("gap_mean"),
    F.max_by("soc_gap_pp", "step").alias("gap_end"),
    F.max_by("measured_soc_end_pct", "step").alias("soc_end"),
    F.min(F.when(F.abs("soc_gap_pp") > SOC_GAP_THRESHOLD_PP, F.col("step"))).alias("first_gap_step"),
    (F.sum(F.when(in_window & (F.col("direction") == "discharge"), F.col("measured_kwh_delay_corrected")))
     / F.sum(F.when(in_window & (F.col("direction") == "discharge"), F.col("scheduled_kwh")))).alias("ratio_dis"),
    (F.sum(F.when(in_window & (F.col("direction") == "charge"), F.col("measured_kwh_delay_corrected")))
     / F.sum(F.when(in_window & (F.col("direction") == "charge"), F.col("scheduled_kwh")))).alias("ratio_ch"),
).collect():
    kpi(r.test_id, "execution", "scheduled_throughput", r.throughput, "kWh", "scheduled energy in and out at the grid point")
    lg = OFFSET_IS_LOGGING
    how = "with the logging offset removed" if lg else "on the clock"
    kpi(r.test_id, "execution", "deviation_energy", r.deviation_corrected if lg else r.deviation, "kWh",
        f"sum over steps of |measured - scheduled| energy at the grid point, {how}")
    kpi(r.test_id, "execution", "deviation_energy_delay_corrected", r.deviation_corrected, "kWh",
        f"the same with {removed} removed; this is the paper's 'unfulfilled energy' (total energy deviation per quarter-hour)")
    undelivered = r.shortfall_corrected if lg else r.shortfall
    parts = "the capability and other parts" if lg else "the capability, response-delay and other parts"
    kpi(r.test_id, "execution", "undelivered_energy", undelivered, "kWh", f"scheduled energy not delivered in its quarter-hour, {how}; {parts} add up to this")
    kpi(r.test_id, "capability", "undelivered_energy_outside_full_power_window", r.short_cap, "kWh",
        f"shortfall, {removed} removed, in steps where the battery went outside {SOC_LOW:.0f}-{SOC_HIGH:.0f}% charge ({r.steps_cap} steps)")
    if lg:
        kpi(r.test_id, "data", "undelivered_energy_apparent_from_offset", r.shortfall - r.shortfall_corrected, "kWh",
            "what the logging offset would wrongly show as undelivered if the timestamps were taken as they are; not a loss")
    else:
        kpi(r.test_id, "execution", "undelivered_energy_response_delay", r.shortfall - r.shortfall_corrected, "kWh", "shortfall caused by the response delay alone")
    kpi(r.test_id, "execution", "undelivered_energy_other", r.short_exec, "kWh", f"shortfall, {removed} removed, in steps inside the full-power window")
    kpi(r.test_id, "execution", "fulfilment_rate", 1 - undelivered / r.throughput, "share", f"1 - undelivered energy / scheduled throughput, {how}")
    kpi(r.test_id, "execution", "delivery_ratio_discharge", r.ratio_dis, "share",
        f"delay-corrected measured / scheduled energy in discharge steps inside {SOC_LOW:.0f}-{SOC_HIGH:.0f}% charge")
    kpi(r.test_id, "execution", "delivery_ratio_charge", r.ratio_ch, "share", "the same for charge steps")
    kpi(r.test_id, "execution", "soc_gap_max", r.gap_max, "pp", "largest gap between measured and planned state of charge at the end of a step")
    kpi(r.test_id, "execution", "soc_gap_mean", r.gap_mean, "pp", "average gap between measured and planned state of charge")
    kpi(r.test_id, "execution", "soc_gap_end", r.gap_end, "pp", "measured minus planned state of charge at the end of the test; positive means fuller than planned")
    kpi(r.test_id, "execution", "soc_end", r.soc_end, "%", "measured state of charge of the whole system at the end of the last step (planned: 50%)")
    kpi(r.test_id, "execution", "hours_until_soc_gap_exceeds_threshold",
        None if r.first_gap_step is None else (r.first_gap_step + 1) * STEP_H, "h",
        f"time until measured and planned state of charge first differ by more than {SOC_GAP_THRESHOLD_PP:.0f} points")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Results

# COMMAND ----------

gold_kpis = spark.createDataFrame(kpis, "test_id int, stage string, kpi string, value double, unit string, note string")
save(gold_kpis, "gold_kpis", "M5BAT: loss waterfall results by test and stage. Source: doi:10.18154/RWTH-2025-06555 (CC BY 4.0)")

values = {(t, k): v for t, _, k, v, _, _ in kpis}


def fmt(v, unit):
    if v is None:
        return "n/a"
    return {"share": f"{v:.1%}", "kWh": f"{v:,.0f} kWh", "%": f"{v:.1f}%", "pp": f"{v:+.1f} pp", "pp_abs": f"{v:.1f} pp", "h": f"{v:.1f} h", "s": f"{v:.0f} s"}.get(unit, f"{v:,.0f}")


PAPER_TABLE = [
    ("Unit dropouts while running", "unit_dropouts", "count", "Availability"),
    ("Usable energy per unit (nameplate 774 kWh)", "usable_energy_per_unit", "kWh", "Capability"),
    ("Optimiser's assumed capacity vs measured", "optimiser_capacity_overestimate", "share", "Capability"),
    ("Lowest state of charge reached", "system_soc_range_min", "%", "Capability"),
    ("Undelivered energy outside 10-80% charge", "undelivered_energy_outside_full_power_window", "kWh", "Capability"),
    ("Round-trip efficiency at the grid connection", "rte_grid_point", "share", "Efficiency"),
    ("Round-trip efficiency at DC (batteries)", "rte_dc", "share", "Efficiency"),
    ("Conversion share of total losses", "conversion_share_of_losses", "share", "Efficiency"),
    ("Undelivered energy, other", "undelivered_energy_other", "kWh", "Execution"),
    ("Undelivered energy, total", "undelivered_energy", "kWh", "Execution"),
    ("Schedule fulfilment rate", "fulfilment_rate", "share", "Execution"),
    ("Energy deviation (paper's 'unfulfilled')", "deviation_energy_delay_corrected", "kWh", "Execution"),
    ("Logging offset (removed, not a loss)", "logging_offset", "s", "Data"),
    ("Undelivered energy the offset would wrongly show", "undelivered_energy_apparent_from_offset", "kWh", "Data"),
    ("Hours until SOC gap exceeds 5 points", "hours_until_soc_gap_exceeds_threshold", "h", "Execution"),
    ("Largest planned-vs-measured SOC gap", "soc_gap_max", "pp_abs", "Execution"),
    ("SOC gap at end of test", "soc_gap_end", "pp", "Execution"),
]
w = max(len(label) for label, *_ in PAPER_TABLE)
print(f"{'Measure':<{w}}  {TEST_NAMES[1]:>20}  {TEST_NAMES[2]:>20}  Stage")
for label, key, unit, stage in PAPER_TABLE:
    print(f"{label:<{w}}  {fmt(values.get((1, key)), unit):>20}  {fmt(values.get((2, key)), unit):>20}  {stage}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Reproduction check
# MAGIC Every figure the paper publishes that this data can recompute, with the page it comes from. Efficiencies count as reproduced within 0.5 percentage points,
# MAGIC times within one step, state-of-charge figures within 0.5 points and energies within 5%.
# MAGIC The paper's "unfulfilled energy" is its "total energy deviation in the quarter-hour" (section 4.2); it matches this data only once the logging offset is removed,
# MAGIC so it is compared with `deviation_energy_delay_corrected`.

# COMMAND ----------

PAPER = [  # (test, kpi, paper value, unit, where in the paper)
    (1, "rte_dc", 0.9547, "share", "Section 3.5: battery round-trip efficiency from Test 1"),
    (2, "rte_grid_point", 0.8571, "share", "Fig. 16a: BESS, measured"),
    (2, "rte_transformers_and_auxiliaries", 0.9411, "share", "Fig. 16a: transformer, measured"),
    (2, "rte_inverters", 0.9411, "share", "Fig. 16a: inverter, measured"),
    (2, "rte_dc", 0.9677, "share", "Fig. 16a: battery, measured"),
    (2, "rte_inverter_ac", 0.9107, "share", "Fig. 16a: inverter and battery, measured"),
    (1, "hours_until_soc_gap_exceeds_threshold", 7.0, "h", "Fig. 8 and Section 4.1"),
    (2, "hours_until_soc_gap_exceeds_threshold", 22.25, "h", "Fig. 8 and Section 4.1"),
    (2, "soc_gap_max", 17.7, "pp", "Section 4.1: largest SOC deviation in Test 2"),
    (1, "soc_end", 41.0, "%", "Section 3.4: end SOC of Test 1"),
    (1, "deviation_energy_delay_corrected", 1094.0, "kWh", "Section 4.2 and Fig. 12b: 'unfulfilled energy'"),
    (2, "deviation_energy_delay_corrected", 238.0, "kWh", "Section 4.2 and Fig. 12b: 'unfulfilled energy'"),
]
TOLERANCE = {"share": lambda ours, theirs: abs(ours - theirs) <= 0.005, "h": lambda ours, theirs: abs(ours - theirs) <= STEP_H,
             "pp": lambda ours, theirs: abs(ours - theirs) <= 0.5, "%": lambda ours, theirs: abs(ours - theirs) <= 0.5,
             "kWh": lambda ours, theirs: abs(ours / theirs - 1) <= 0.05}
repro = []
for test, key, theirs, unit, where in PAPER:
    ours = values.get((test, key))
    repro.append((test, key, theirs, ours, None if ours is None else ours - theirs, unit,
                  ours is not None and TOLERANCE[unit](ours, theirs), where))
reproduction = spark.createDataFrame(
    repro, "test_id int, kpi string, paper double, ours double, difference double, unit string, reproduced boolean, source string"
)
save(reproduction, "gold_reproduction", "M5BAT: our results against the figures published in Celi Cortes et al. 2026")

print()
for test, key, theirs, ours, diff, unit, ok, where in repro:
    print(f"{'yes' if ok else 'NO ':<4} Test {test}  {key:<40} paper {fmt(theirs, unit):>10}  ours {fmt(ours, unit):>10}   ({where})")
d1, d2 = values.get((1, "deviation_energy_delay_corrected")), values.get((2, "deviation_energy_delay_corrected"))
if d1 and d2 is not None:
    print(f"\nThe paper's 'unfulfilled energy' is the total energy deviation per quarter-hour with the logging offset removed: "
          f"{d1:,.0f} -> {d2:,.0f} kWh, a {1 - d2 / d1:.1%} reduction (paper: 1,094 -> 238 kWh, 78.2%).")
display(gold_kpis.orderBy("stage", "kpi", "test_id"))
