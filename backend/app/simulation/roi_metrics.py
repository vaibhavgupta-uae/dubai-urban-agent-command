"""Business and Societal ROI for the Dubai grid simulator.

ROI is always measured against a *counterfactual*: the crisis state held
unchanged (no actuation). Each simulation tick we compare the live state with
that counterfactual and accumulate the difference.

Business ROI (AED)
    * peak-grid penalties avoided  - DEWA load above ``penalty_threshold_pct`` of
      substation capacity is charged at ``peak_penalty_aed_per_mwh``.
    * dynamic toll revenue         - extra Salik revenue vs. the base tariff at
      crisis traffic volume (higher toll x fewer vehicles).

Societal ROI
    * tons of CO2 avoided          - fewer vehicle-km + peak-grid energy shifted
      from gas peakers to cleaner off-peak supply.
    * commuter minutes saved       - less road delay for drivers still on the
      corridor + shorter Metro platform waits.

All coefficients are *assumptions* (see ``ROIAssumptions``) meant to be tuned;
they are plausible for Dubai but are not official figures.

Expected columns in the zone DataFrame passed to ``compute_tick_roi``:
    dewa_capacity_mw, dewa_load_pct, crisis_dewa_load_pct,
    salik_gate_vph, salik_base_toll_aed, salik_toll_aed, volume_ratio,
    salik_congestion_pct, crisis_salik_congestion_pct,
    metro_riders_per_hour, metro_headway_min, crisis_metro_headway_min
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class ROIAssumptions:
    # --- grid
    penalty_threshold_pct: float = 85.0  # load % of capacity above which penalties apply
    peak_penalty_aed_per_mwh: float = 2500.0  # ~6-7x the base commercial tariff
    peak_emission_factor_t_per_mwh: float = 0.55  # gas peaking plants
    offpeak_emission_factor_t_per_mwh: float = 0.38  # off-peak mix (solar/nuclear/CCGT)
    # --- traffic
    avg_trip_km: float = 12.0
    vehicle_kg_co2_per_km: float = 0.192  # average ICE passenger car
    occupancy: float = 1.4  # persons per vehicle
    delay_min_per_congestion_pct: float = 0.25  # 89% congestion ~ 22 min delay/trip


@dataclass
class ROISummary:
    business: dict
    societal: dict
    last_tick: dict
    by_zone: dict

    def to_dict(self) -> dict:
        return {
            "business": self.business,
            "societal": self.societal,
            "last_tick": self.last_tick,
            "by_zone": self.by_zone,
        }


_COMPONENTS = [
    "grid_penalties_avoided_aed",
    "dynamic_toll_revenue_aed",
    "co2_avoided_vehicle_t",
    "co2_avoided_grid_t",
    "road_minutes_saved",
    "metro_wait_minutes_saved",
]


def compute_tick_roi(
    z: pd.DataFrame,
    assumptions: ROIAssumptions | None = None,
    tick_minutes: float = 15.0,
) -> pd.DataFrame:
    """ROI delta for one tick, per zone (rows), one column per component."""
    a = assumptions or ROIAssumptions()
    hours = tick_minutes / 60.0

    # --- Business: grid penalties avoided
    cap = z["dewa_capacity_mw"]
    threshold_mw = a.penalty_threshold_pct / 100.0 * cap
    mw_cf = z["crisis_dewa_load_pct"] / 100.0 * cap
    mw_now = z["dewa_load_pct"] / 100.0 * cap
    excess_cf = (mw_cf - threshold_mw).clip(lower=0.0)
    excess_now = (mw_now - threshold_mw).clip(lower=0.0)
    penalties = (excess_cf - excess_now).clip(lower=0.0) * hours * a.peak_penalty_aed_per_mwh

    # --- Business: incremental dynamic toll revenue (vs base toll @ crisis volume)
    vehicles_cf = z["salik_gate_vph"] * hours
    toll_revenue = vehicles_cf * (
        z["salik_toll_aed"] * z["volume_ratio"] - z["salik_base_toll_aed"]
    )

    # --- Societal: CO2
    vehicles_removed = vehicles_cf * (1.0 - z["volume_ratio"]).clip(lower=0.0)
    co2_vehicle = vehicles_removed * a.avg_trip_km * a.vehicle_kg_co2_per_km / 1000.0
    shifted_mwh = (mw_cf - mw_now).clip(lower=0.0) * hours
    co2_grid = shifted_mwh * (
        a.peak_emission_factor_t_per_mwh - a.offpeak_emission_factor_t_per_mwh
    )

    # --- Societal: commuter minutes
    persons_on_road = vehicles_cf * z["volume_ratio"] * a.occupancy
    delay_saved_min = (
        a.delay_min_per_congestion_pct
        * (z["crisis_salik_congestion_pct"] - z["salik_congestion_pct"])
    ).clip(lower=0.0)
    road_minutes = persons_on_road * delay_saved_min
    # average platform wait is half the headway
    metro_wait = (
        z["metro_riders_per_hour"]
        * hours
        * (z["crisis_metro_headway_min"] - z["metro_headway_min"]).clip(lower=0.0)
        / 2.0
    )

    return pd.DataFrame(
        {
            "grid_penalties_avoided_aed": penalties,
            "dynamic_toll_revenue_aed": toll_revenue,
            "co2_avoided_vehicle_t": co2_vehicle,
            "co2_avoided_grid_t": co2_grid,
            "road_minutes_saved": road_minutes,
            "metro_wait_minutes_saved": metro_wait,
        },
        index=z.index,
    )


class ROITracker:
    """Accumulates per-tick ROI deltas into running totals."""

    def __init__(
        self, assumptions: ROIAssumptions | None = None, tick_minutes: float = 15.0
    ) -> None:
        self.assumptions = assumptions or ROIAssumptions()
        self.tick_minutes = tick_minutes
        self._cumulative: pd.DataFrame | None = None
        self._last: pd.DataFrame | None = None

    def reset(self) -> None:
        self._cumulative = None
        self._last = None

    def update(self, zones: pd.DataFrame) -> pd.DataFrame:
        """Accrue one tick of ROI from the current zone state; returns the delta."""
        delta = compute_tick_roi(zones, self.assumptions, self.tick_minutes)
        self._last = delta
        self._cumulative = delta if self._cumulative is None else self._cumulative + delta
        return delta

    @staticmethod
    def _totals(df: pd.DataFrame | None) -> dict:
        s = df.sum() if df is not None else pd.Series(0.0, index=_COMPONENTS)
        penalties = float(s["grid_penalties_avoided_aed"])
        toll = float(s["dynamic_toll_revenue_aed"])
        co2 = float(s["co2_avoided_vehicle_t"] + s["co2_avoided_grid_t"])
        minutes = float(s["road_minutes_saved"] + s["metro_wait_minutes_saved"])
        return {
            "business": {
                "peak_grid_penalties_avoided_aed": round(penalties, 2),
                "dynamic_toll_revenue_aed": round(toll, 2),
                "total_aed": round(penalties + toll, 2),
            },
            "societal": {
                "co2_avoided_tonnes": round(co2, 3),
                "co2_from_traffic_tonnes": round(float(s["co2_avoided_vehicle_t"]), 3),
                "co2_from_grid_tonnes": round(float(s["co2_avoided_grid_t"]), 3),
                "commuter_minutes_saved": round(minutes, 1),
                "commuter_hours_saved": round(minutes / 60.0, 1),
            },
        }

    def summary(self) -> ROISummary:
        total = self._totals(self._cumulative)
        last = self._totals(self._last)
        by_zone: dict = {}
        if self._cumulative is not None:
            for zone_id in self._cumulative.index:
                by_zone[zone_id] = self._totals(self._cumulative.loc[[zone_id]])
        return ROISummary(
            business=total["business"],
            societal=total["societal"],
            last_tick={"business": last["business"], "societal": last["societal"]},
            by_zone=by_zone,
        )
