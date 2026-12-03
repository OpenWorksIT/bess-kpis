"""bess-kpis: independent loss attribution for battery energy storage.

Books every unit of lost value to one stage of a loss waterfall
(availability, capability, efficiency, execution) from data an owner holds:
the grid meter, inverter and BMS readings, and the schedule the battery was
asked to follow.

Power is in kW, positive when discharging and negative when charging;
state of charge is in %.
"""

from .availability import unit_availability
from .capability import planned_capacity, usable_energy
from .efficiency import LossBreakdown, RoundTrip, loss_breakdown, round_trip_efficiency, soc_neutral_window
from .energy import energy_in_out, equivalent_full_cycles
from .execution import DelayFit, SocGap, response_delay, schedule_deviation, soc_gap, step_end_values, step_energy
from .waterfall import SiteLayout, Thresholds, WaterfallResult, waterfall

__version__ = "0.1.1"

__all__ = [
    "DelayFit",
    "LossBreakdown",
    "RoundTrip",
    "SiteLayout",
    "SocGap",
    "Thresholds",
    "WaterfallResult",
    "energy_in_out",
    "equivalent_full_cycles",
    "loss_breakdown",
    "planned_capacity",
    "response_delay",
    "round_trip_efficiency",
    "schedule_deviation",
    "soc_gap",
    "soc_neutral_window",
    "step_end_values",
    "step_energy",
    "unit_availability",
    "usable_energy",
    "waterfall",
]
