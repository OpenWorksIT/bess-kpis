"""Round-trip efficiency, and where the losses go.

Efficiency is measured over a window that starts and ends at the same state of
charge, so energy still stored at the end is not mistaken for a loss.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .energy import energy_in_out


def soc_neutral_window(soc_pct, tolerance_pp: float = 0.05) -> int:
    """Length, in samples, of the longest window from the first sample that ends
    back at the starting state of charge.

    The window is ``[0, n)``: it runs up to (not including) the last sample whose
    state of charge is within ``tolerance_pp`` percentage points of the first.
    Returns 0 if the state of charge never comes back.
    """
    soc = np.asarray(soc_pct, dtype=float)
    if soc.size == 0 or np.isnan(soc[0]):
        return 0
    back = np.flatnonzero(np.abs(soc - soc[0]) <= tolerance_pp)
    return int(back.max()) if back.size else 0


@dataclass(frozen=True)
class RoundTrip:
    """Round-trip efficiency at one measurement point."""

    energy_in_kwh: float
    energy_out_kwh: float
    window_samples: int
    dt_s: float

    @property
    def rte(self) -> float:
        return self.energy_out_kwh / self.energy_in_kwh if self.energy_in_kwh else float("nan")

    @property
    def window_h(self) -> float:
        return self.window_samples * self.dt_s / 3600.0

    @property
    def loss_kwh(self) -> float:
        return self.energy_in_kwh - self.energy_out_kwh


def round_trip_efficiency(power_kw, soc_pct, dt_s: float = 1.0, tolerance_pp: float = 0.05) -> RoundTrip:
    """Round-trip efficiency at one measurement point (grid meter, inverter AC or DC),
    over the state-of-charge-neutral window. ``power_kw`` may hold one column per unit."""
    n = soc_neutral_window(soc_pct, tolerance_pp)
    power = np.asarray(power_kw, dtype=float)[:n]
    energy_in, energy_out = energy_in_out(power, dt_s)
    return RoundTrip(energy_in, energy_out, n, dt_s)


@dataclass(frozen=True)
class LossBreakdown:
    """Energy at the grid meter, the inverters' AC side and the batteries' DC side,
    over one state-of-charge-neutral window, and the losses between them."""

    grid: RoundTrip
    inverter_ac: RoundTrip
    dc: RoundTrip

    @property
    def losses_kwh(self) -> dict[str, float]:
        g, a, d = self.grid, self.inverter_ac, self.dc
        return {
            "transformers_and_auxiliaries": (g.energy_in_kwh - a.energy_in_kwh) + (a.energy_out_kwh - g.energy_out_kwh),
            "inverters": (a.energy_in_kwh - d.energy_in_kwh) + (d.energy_out_kwh - a.energy_out_kwh),
            "batteries": d.energy_in_kwh - d.energy_out_kwh,
        }

    @property
    def total_loss_kwh(self) -> float:
        return self.grid.loss_kwh

    @property
    def conversion_share(self) -> float:
        """Share of all losses outside the batteries: inverters, transformers and auxiliaries."""
        losses = self.losses_kwh
        return (losses["transformers_and_auxiliaries"] + losses["inverters"]) / self.total_loss_kwh

    @property
    def rte_transformers_and_auxiliaries(self) -> float:
        return self.grid.rte / self.inverter_ac.rte

    @property
    def rte_inverters(self) -> float:
        return self.inverter_ac.rte / self.dc.rte


def loss_breakdown(grid_kw, ac_kw, dc_kw, soc_pct, dt_s: float = 1.0, tolerance_pp: float = 0.05) -> LossBreakdown:
    """Split round-trip losses between transformers and auxiliaries, inverters and batteries.

    ``grid_kw`` is the grid-connection meter; ``ac_kw`` and ``dc_kw`` hold one column
    per unit (inverter AC side and battery DC side); ``soc_pct`` is the whole system's
    state of charge, which sets the window.
    """
    return LossBreakdown(
        grid=round_trip_efficiency(grid_kw, soc_pct, dt_s, tolerance_pp),
        inverter_ac=round_trip_efficiency(ac_kw, soc_pct, dt_s, tolerance_pp),
        dc=round_trip_efficiency(dc_kw, soc_pct, dt_s, tolerance_pp),
    )
