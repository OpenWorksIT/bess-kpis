"""The loss waterfall: every KPI for one run, booked to one stage.

Stages, in the order losses are booked: availability, capability, efficiency,
execution. A fifth, data, holds what the measurements themselves get wrong, such
as a logger whose clock runs behind; it is reported but never booked as a loss. ``waterfall()`` takes one run's measurements and schedule (aligned
by elapsed time, see :mod:`bess_kpis.execution`) and returns every KPI with its
stage, unit and a note on how it was measured.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .availability import unit_availability
from .capability import planned_capacity, usable_energy
from .efficiency import loss_breakdown
from .execution import response_delay, schedule_deviation, soc_gap, step_end_values, step_energy


@dataclass(frozen=True)
class SiteLayout:
    """Which columns hold what. Power in kW (+ discharging, - charging); state of charge in %."""

    grid_kw: str
    system_soc: str
    unit_ac_kw: list[str]
    unit_dc_kw: list[str]
    unit_soc: list[str]
    schedule_grid_kw: str
    schedule_soc: str
    schedule_unit_energy_kwh: list[str] = field(default_factory=list)
    nominal_unit_kwh: float | None = None


@dataclass(frozen=True)
class Thresholds:
    """Settings for one site. The defaults suit M5BAT's LMO units; change them for yours."""

    soc_low_pct: float = 10.0  # below this the battery may not deliver full power
    soc_high_pct: float = 80.0  # above this likewise
    window_tolerance_pp: float = 0.05  # "same state of charge" for the efficiency window
    idle_kw: float = 1.0  # a unit below this is delivering nothing
    running_kw: float = 1500.0  # the system counts as running above this at the grid meter
    dropout_s: float = 60.0  # a unit idle this long while the system runs has dropped out
    min_discharge_kw: float = 50.0  # samples used to measure usable energy
    max_delay_s: float = 30.0  # longest response delay to test
    offset_is_logging: bool = False  # the measured delay is the logger's clock, not the battery: removed, and not booked as a loss
    soc_gap_threshold_pp: float = 5.0  # gap at which a schedule needs updating
    step_s: float = 900.0  # schedule step
    dt_s: float = 1.0  # measurement sample


@dataclass
class WaterfallResult:
    kpis: pd.DataFrame  # stage, kpi, value, unit, note
    steps: pd.DataFrame  # one row per schedule step
    availability: pd.DataFrame  # one row per unit
    capacity: pd.DataFrame  # one row per unit
    response_delay: pd.DataFrame  # one row per delay tried

    def value(self, kpi: str) -> float | None:
        row = self.kpis.loc[self.kpis["kpi"] == kpi, "value"]
        return None if row.empty else row.iloc[0]


def waterfall(
    measurements: pd.DataFrame, schedule: pd.DataFrame, layout: SiteLayout, thresholds: Thresholds | None = None
) -> WaterfallResult:
    """Every waterfall KPI for one run.

    ``measurements`` holds one row per sample from the start of the run, every
    ``thresholds.dt_s`` seconds; ``schedule`` holds one row per step, in order.
    """
    t = thresholds or Thresholds()
    m, s = measurements, schedule
    kpis: list[dict] = []

    def kpi(stage, name, value, unit, note):
        kpis.append({"stage": stage, "kpi": name, "value": None if value is None else float(value), "unit": unit, "note": note})

    # Availability
    avail = unit_availability(
        m[layout.unit_ac_kw],
        m[layout.grid_kw],
        idle_kw=t.idle_kw,
        running_kw=t.running_kw,
        dropout_s=t.dropout_s,
        dt_s=t.dt_s,
    )
    kpi(
        "availability",
        "unit_dropouts",
        avail["dropouts"].sum(),
        "count",
        f"units idle for {t.dropout_s:.0f} s or more while the system ran above {t.running_kw:,.0f} kW",
    )
    kpi(
        "availability",
        "longest_unit_idle_while_running",
        avail["longest_idle_s"].max(),
        "s",
        "longest stretch any unit sat idle while the system ran",
    )
    kpi(
        "availability",
        "unit_availability",
        1 - avail["dropout_s"].sum() / avail["running_s"].sum(),
        "share",
        "time-based, over the seconds the system was running",
    )

    # Capability
    capacity = pd.DataFrame(
        {
            "unit": layout.unit_dc_kw,
            "usable_kwh": [usable_energy(m[dc], m[soc], t.dt_s, t.min_discharge_kw) for dc, soc in zip(layout.unit_dc_kw, layout.unit_soc)],
        }
    )
    usable = capacity["usable_kwh"].mean()
    kpi(
        "capability",
        "usable_energy_per_unit",
        usable,
        "kWh",
        f"DC energy discharged per 100% state of charge, average of the units (lowest {capacity['usable_kwh'].min():.0f} kWh)",
    )
    if layout.nominal_unit_kwh:
        capacity["share_of_nominal"] = capacity["usable_kwh"] / layout.nominal_unit_kwh
        kpi("capability", "usable_share_of_nameplate", usable / layout.nominal_unit_kwh, "share", "usable energy against nameplate")
    if layout.schedule_unit_energy_kwh:
        assumed = planned_capacity(s[layout.schedule_unit_energy_kwh], s[layout.schedule_soc])
        capacity["optimiser_kwh"] = assumed
        kpi("capability", "optimiser_capacity_per_unit", assumed, "kWh", "planned energy content divided by planned state of charge")
        kpi(
            "capability",
            "optimiser_capacity_overestimate",
            assumed / usable - 1,
            "share",
            "how much more energy the optimiser assumed each unit holds than the measurements show",
        )
    kpi("capability", "system_soc_range_min", m[layout.system_soc].min(), "%", "lowest state of charge of the whole system")
    kpi("capability", "system_soc_range_max", m[layout.system_soc].max(), "%", "highest state of charge of the whole system")
    kpi("capability", "unit_soc_min", m[layout.unit_soc].min().min(), "%", "lowest state of charge of any single unit")

    # Efficiency
    lb = loss_breakdown(m[layout.grid_kw], m[layout.unit_ac_kw], m[layout.unit_dc_kw], m[layout.system_soc], t.dt_s, t.window_tolerance_pp)
    note = f"over the first {lb.grid.window_h:.1f} h, which start and end at the same state of charge"
    kpi("efficiency", "rte_grid_point", lb.grid.rte, "share", f"round-trip efficiency at the grid connection, auxiliaries included, {note}")
    kpi("efficiency", "rte_inverter_ac", lb.inverter_ac.rte, "share", f"round-trip efficiency at the inverters' AC side, {note}")
    kpi("efficiency", "rte_dc", lb.dc.rte, "share", f"round-trip efficiency at the batteries' DC terminals, {note}")
    kpi(
        "efficiency",
        "rte_transformers_and_auxiliaries",
        lb.rte_transformers_and_auxiliaries,
        "share",
        f"round trip through the transformers, auxiliaries included, {note}",
    )
    kpi("efficiency", "rte_inverters", lb.rte_inverters, "share", f"round trip through the inverters, {note}")
    kpi("efficiency", "losses_total", lb.total_loss_kwh, "kWh", note)
    for part, loss in lb.losses_kwh.items():
        kpi("efficiency", f"losses_{part}", loss, "kWh", note)
    kpi(
        "efficiency",
        "conversion_share_of_losses",
        lb.conversion_share,
        "share",
        "share of all losses in the inverters, transformers and auxiliaries rather than the batteries",
    )
    kpi("efficiency", "efficiency_window", lb.grid.window_h, "h", "length of the window used for the efficiency figures")

    # Execution
    n = len(s)
    scheduled_kw = s[layout.schedule_grid_kw].to_numpy(dtype=float)
    scheduled_kwh = scheduled_kw * t.step_s / 3600.0
    delay = response_delay(m[layout.grid_kw], scheduled_kw, step_s=t.step_s, dt_s=t.dt_s, max_delay_s=t.max_delay_s)
    logging = t.offset_is_logging
    errors = f"per-sample error {delay.rmse_without_delay_kw:.0f} kW RMS without the shift, {delay.rmse_kw:.0f} kW with it"
    if logging:
        kpi(
            "data",
            "logging_offset",
            delay.delay_s,
            "s",
            f"the logger's timestamps run this far behind the schedule; removed before anything is booked, as it is the clock, not the battery; {errors}",
        )
    else:
        kpi("execution", "response_delay", delay.delay_s, "s", f"measured power trails the schedule by this much; {errors}")
    removed = "the logging offset" if logging else "the response delay"
    kpi("execution", "tracking_error_rms_delay_corrected", delay.rmse_kw, "kW", f"per-sample error after removing {removed}")
    kpi(
        "execution",
        "tracking_error_mean_abs_delay_corrected",
        delay.mean_abs_error_kw,
        "kW",
        f"per-sample mean absolute error after removing {removed}",
    )

    clock = schedule_deviation(scheduled_kwh, step_energy(m[layout.grid_kw], n, step_s=t.step_s, dt_s=t.dt_s))
    fixed = schedule_deviation(scheduled_kwh, step_energy(m[layout.grid_kw], n, step_s=t.step_s, dt_s=t.dt_s, delay_s=delay.delay_s))
    step = round(t.step_s / t.dt_s)
    soc = m[layout.system_soc].to_numpy(dtype=float)
    windows = [soc[k * step : (k + 1) * step] for k in range(n)]
    soc_min = np.array([np.nanmin(w) if w.size else np.nan for w in windows])
    soc_max = np.array([np.nanmax(w) if w.size else np.nan for w in windows])
    outside = (soc_min < t.soc_low_pct) | (soc_max > t.soc_high_pct)
    measured_end = step_end_values(soc, n, step_s=t.step_s, dt_s=t.dt_s)
    gap = soc_gap(s[layout.schedule_soc], measured_end, threshold_pp=t.soc_gap_threshold_pp, step_s=t.step_s)

    steps = pd.DataFrame(
        {
            "step": np.arange(n),
            "scheduled_kwh": scheduled_kwh,
            "measured_kwh": clock["measured_kwh"],
            "measured_kwh_delay_corrected": fixed["measured_kwh"],
            "deviation_kwh": clock["deviation_kwh"],
            "deviation_delay_corrected_kwh": fixed["deviation_kwh"],
            "shortfall_kwh": clock["shortfall_kwh"],
            "shortfall_delay_corrected_kwh": fixed["shortfall_kwh"],
            "outside_full_power_window": outside,
            "planned_soc_end_pct": s[layout.schedule_soc].to_numpy(dtype=float),
            "measured_soc_end_pct": measured_end,
            "soc_gap_pp": gap.gap_pp,
        }
    )
    steps["response_delay_kwh"] = steps["shortfall_kwh"] - steps["shortfall_delay_corrected_kwh"]
    steps["direction"] = np.select([steps["scheduled_kwh"] > 0.25, steps["scheduled_kwh"] < -0.25], ["discharge", "charge"], "idle")
    steps["shortfall_stage"] = np.where(
        steps["shortfall_delay_corrected_kwh"] < 0.001, None, np.where(steps["outside_full_power_window"], "capability", "execution")
    )

    throughput = np.abs(scheduled_kwh).sum()
    corrected = steps["shortfall_delay_corrected_kwh"]
    on_clock = steps["shortfall_kwh"].sum()
    undelivered = corrected.sum() if logging else on_clock
    inside = ~steps["outside_full_power_window"]
    kpi(
        "capability",
        "undelivered_energy_outside_full_power_window",
        corrected[~inside].sum(),
        "kWh",
        f"delay-corrected shortfall in steps outside {t.soc_low_pct:.0f}-{t.soc_high_pct:.0f}% charge ({int((steps['shortfall_stage'] == 'capability').sum())} steps)",
    )
    kpi("execution", "scheduled_throughput", throughput, "kWh", "scheduled energy in and out at the grid meter")
    kpi(
        "execution",
        "deviation_energy",
        steps["deviation_delay_corrected_kwh" if logging else "deviation_kwh"].sum(),
        "kWh",
        "sum over steps of |measured - scheduled| energy, " + ("with the logging offset removed" if logging else "on the clock"),
    )
    kpi(
        "execution",
        "deviation_energy_delay_corrected",
        steps["deviation_delay_corrected_kwh"].sum(),
        "kWh",
        f"the same with {removed} removed (for M5BAT, the paper's 'unfulfilled energy')",
    )
    if logging:
        kpi(
            "execution",
            "undelivered_energy",
            undelivered,
            "kWh",
            "scheduled energy not delivered in its step, with the logging offset removed; the capability and other parts add up to this",
        )
        kpi(
            "data",
            "undelivered_energy_apparent_from_offset",
            on_clock - corrected.sum(),
            "kWh",
            "what the logging offset would wrongly show as undelivered if the timestamps were taken as they are; not a loss",
        )
    else:
        kpi(
            "execution",
            "undelivered_energy",
            undelivered,
            "kWh",
            "scheduled energy not delivered in its step, on the clock; the capability, response-delay and other parts add up to this",
        )
        kpi("execution", "undelivered_energy_response_delay", on_clock - corrected.sum(), "kWh", "shortfall caused by the response delay alone")
    kpi(
        "execution",
        "undelivered_energy_other",
        corrected[inside].sum(),
        "kWh",
        "delay-corrected shortfall in steps inside the full-power window",
    )
    kpi(
        "execution",
        "fulfilment_rate",
        1 - undelivered / throughput,
        "share",
        "1 - undelivered energy / scheduled throughput, " + ("with the logging offset removed" if logging else "on the clock"),
    )
    for direction, name in (("discharge", "delivery_ratio_discharge"), ("charge", "delivery_ratio_charge")):
        use = inside & (steps["direction"] == direction)
        kpi(
            "execution",
            name,
            steps.loc[use, "measured_kwh_delay_corrected"].sum() / steps.loc[use, "scheduled_kwh"].sum(),
            "share",
            f"measured / scheduled energy in {direction} steps inside the full-power window, {removed} removed",
        )
    kpi("execution", "soc_gap_max", gap.max_abs_pp, "pp", "largest gap between measured and planned state of charge at the end of a step")
    kpi("execution", "soc_gap_mean", gap.mean_abs_pp, "pp", "average gap between measured and planned state of charge")
    kpi(
        "execution",
        "soc_gap_end",
        gap.end_pp,
        "pp",
        "measured minus planned state of charge at the end of the run; positive means fuller than planned",
    )
    kpi("execution", "soc_end", measured_end[-1], "%", "measured state of charge of the whole system at the end of the last step")
    kpi(
        "execution",
        "hours_until_soc_gap_exceeds_threshold",
        gap.hours_until_threshold,
        "h",
        f"time until measured and planned state of charge first differ by more than {t.soc_gap_threshold_pp:.0f} points",
    )

    return WaterfallResult(pd.DataFrame(kpis), steps, avail, capacity, delay.table)
