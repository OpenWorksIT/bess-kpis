# KPI reference

Every KPI `waterfall()` returns, by stage, in the order losses are booked. Power is in kW (+ discharging, - charging); state of charge in %; `pp` means percentage points.

## Availability

| KPI | Unit | What it is |
| --- | --- | --- |
| `unit_dropouts` | count | Units idle for at least `dropout_s` while the system ran above `running_kw` |
| `longest_unit_idle_while_running` | s | Longest stretch any unit sat idle while the system ran |
| `unit_availability` | share | Time-based, over the seconds the system was running |

## Capability

| KPI | Unit | What it is |
| --- | --- | --- |
| `usable_energy_per_unit` | kWh | DC energy discharged per 100% state of charge, average of the units |
| `usable_share_of_nameplate` | share | Usable energy against nameplate |
| `optimiser_capacity_per_unit` | kWh | Planned energy content divided by planned state of charge |
| `optimiser_capacity_overestimate` | share | How much more energy the optimiser assumed each unit holds than the measurements show |
| `system_soc_range_min` | % | Lowest state of charge of the whole system |
| `system_soc_range_max` | % | Highest state of charge of the whole system |
| `unit_soc_min` | % | Lowest state of charge of any single unit |
| `undelivered_energy_outside_full_power_window` | kWh | Delay-corrected shortfall in steps outside the full-power window (`soc_low_pct` to `soc_high_pct`) |

## Efficiency

| KPI | Unit | What it is |
| --- | --- | --- |
| `rte_grid_point` | share | Round-trip efficiency at the grid connection, auxiliaries included, over the longest window that starts and ends at the same state of charge |
| `rte_inverter_ac` | share | Round-trip efficiency at the inverters' AC side, over the longest window that starts and ends at the same state of charge |
| `rte_dc` | share | Round-trip efficiency at the batteries' DC terminals, over the longest window that starts and ends at the same state of charge |
| `rte_transformers_and_auxiliaries` | share | Round trip through the transformers, auxiliaries included, over the longest window that starts and ends at the same state of charge |
| `rte_inverters` | share | Round trip through the inverters, over the longest window that starts and ends at the same state of charge |
| `losses_total` | kWh | Energy in minus energy out at the grid meter, over the longest window that starts and ends at the same state of charge |
| `losses_transformers_and_auxiliaries` | kWh | Lost between the grid meter and the inverters' AC side, both directions, over the longest window that starts and ends at the same state of charge |
| `losses_inverters` | kWh | Lost between the inverters' AC and DC sides, both directions, over the longest window that starts and ends at the same state of charge |
| `losses_batteries` | kWh | DC energy in minus DC energy out, over the longest window that starts and ends at the same state of charge |
| `conversion_share_of_losses` | share | Share of all losses in the inverters, transformers and auxiliaries rather than the batteries |
| `efficiency_window` | h | Length of the window used for the efficiency figures |

## Execution

| KPI | Unit | What it is |
| --- | --- | --- |
| `response_delay` | s | Measured power trails the schedule by this much |
| `tracking_error_rms_delay_corrected` | kW | Per-sample error after removing the response delay |
| `tracking_error_mean_abs_delay_corrected` | kW | Per-sample mean absolute error after removing the response delay |
| `scheduled_throughput` | kWh | Scheduled energy in and out at the grid meter |
| `deviation_energy` | kWh | Sum over steps of the absolute difference between measured and scheduled energy, on the clock |
| `deviation_energy_delay_corrected` | kWh | The same with the response delay removed (for M5BAT, the paper's 'unfulfilled energy') |
| `undelivered_energy` | kWh | Scheduled energy not delivered in its step, on the clock; the capability, response-delay and other parts add up to this |
| `undelivered_energy_response_delay` | kWh | Shortfall caused by the response delay alone |
| `undelivered_energy_other` | kWh | Delay-corrected shortfall in steps inside the full-power window |
| `fulfilment_rate` | share | 1 - undelivered energy / scheduled throughput, on the clock |
| `delivery_ratio_discharge` | share | Delay-corrected measured / scheduled energy in discharge steps inside the full-power window |
| `delivery_ratio_charge` | share | Delay-corrected measured / scheduled energy in charge steps inside the full-power window |
| `soc_gap_max` | pp | Largest gap between measured and planned state of charge at the end of a step |
| `soc_gap_mean` | pp | Average gap between measured and planned state of charge |
| `soc_gap_end` | pp | Measured minus planned state of charge at the end of the run; positive means fuller than planned |
| `soc_end` | % | Measured state of charge of the whole system at the end of the last step |
| `hours_until_soc_gap_exceeds_threshold` | h | Time until measured and planned state of charge first differ by more than `soc_gap_threshold_pp` |

## Settings

All thresholds live in `Thresholds`; the defaults suit M5BAT's LMO units. `soc_low_pct` and `soc_high_pct` should be the window in which your battery delivers full power, and `running_kw` a level well above idle for your site.
