"""In-memory NumPy/Pandas state simulator for three Dubai zones.

Zones: ``dubai_marina``, ``business_bay``, ``downtown_dubai``. Each zone tracks
DEWA substation load (%), Salik corridor congestion (%), Metro headway (min)
and ambient temperature (C), seeded from ``app/data/dubai_pulse_seed.csv``.

Lifecycle (one ``tick()`` = ``tick_minutes`` of simulated time)::

    sim = DubaiGridSimulator()
    sim.trigger_crisis("marina_surge_heatwave")   # instant: zones go red
    sim.apply_actuation("full_response")          # arms the policy
    for _ in range(5):
        state = sim.tick()                        # red -> amber -> green, ROI accrues

How actuation works
-------------------
A policy has three *levers*: Salik toll, Metro headway and the share of cooling
load shifted to district cooling. Each lever moves from its start value to its
target along a smoothstep curve over ``ACTUATION_TICKS`` (5) ticks. The zone
metrics are then *derived* from the levers (not interpolated directly):

* toll up      -> fewer vehicles (constant-elasticity demand)
* headway down -> mode shift from car to Metro
* fewer cars   -> lower congestion (BPR-style power law)
* cooling load shifted off-peak -> lower DEWA substation load

so the ROI numbers are consistent with what the map shows. Zone color is a
function of a composite stress score (0 = healthy, 1 = crisis): Green #10B981
-> Amber #F59E0B -> Red #EF4444.
"""

from __future__ import annotations

import warnings
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .roi_metrics import ROIAssumptions, ROITracker

# pandas 2.2.x emits a spurious ChainedAssignmentError FutureWarning for plain
# `df["col"] = ...` on Python 3.14 (refcount change). pandas 3.x does not.
warnings.filterwarnings(
    "ignore", message=".*ChainedAssignmentError.*", category=FutureWarning
)

DEFAULT_SEED_PATH = Path(__file__).resolve().parents[1] / "data" / "dubai_pulse_seed.csv"

RED_HEX = "#EF4444"
AMBER_HEX = "#F59E0B"
GREEN_HEX = "#10B981"

ACTUATION_TICKS = 5
DUBAI_TZ = timezone(timedelta(hours=4))

# Stress score saturation points ("red zone" definitions)
RED_DEWA_PCT = 90.0  # DEWA load >= 90% is a red zone
RED_SALIK_PCT = 85.0
RED_HEADWAY_MULT = 1.4  # headway >= 1.4x baseline is fully degraded
# Deadbands above baseline that still count as fully healthy
DEWA_DEADBAND = 5.0
SALIK_DEADBAND = 6.0
HEADWAY_DEADBAND_MIN = 0.3
STRESS_WEIGHTS = {"dewa": 0.50, "salik": 0.35, "metro": 0.15}

# Behavioural model
TOLL_ELASTICITY = -0.30  # volume ~ (toll / base_toll) ** elasticity
MODE_SHIFT_COEFF = 0.15  # share of drivers moving to Metro per 100% headway cut
CONGESTION_EXPONENT = 1.6  # congestion ~ volume ** exponent

SCENARIOS: dict[str, dict[str, Any]] = {
    "marina_surge_heatwave": {
        "description": (
            "Dubai Marina evening surge during an extreme heatwave: ambient hits 46C, "
            "cooling demand pushes the DEWA substation into the 94% red zone and the "
            "Salik corridor jams at 89%. Neighbouring zones are hit by spillover."
        ),
        "zones": {
            "dubai_marina": dict(
                ambient_temp_c=46.0, dewa_load_pct=94.0, salik_congestion_pct=89.0,
                headway_mult=1.45,
            ),
            "business_bay": dict(
                ambient_temp_c=46.5, dewa_load_pct=91.0, salik_congestion_pct=87.0,
                headway_mult=1.40,
            ),
            "downtown_dubai": dict(
                ambient_temp_c=46.3, dewa_load_pct=90.0, salik_congestion_pct=85.0,
                headway_mult=1.40,
            ),
        },
    }
}


# ----------------------------------------------------------------------- policy
@dataclass
class ActuationPolicy:
    """Levers applied together by ``apply_actuation``. Fractions are 0..1."""

    name: str = "full_response"
    dynamic_toll_peak_aed: float | None = 12.0  # None disables dynamic tolling
    metro_headway_cut_frac: float = 0.40  # 0.4 -> 40% shorter headway (more trains)
    cooling_load_shift_frac: float = 0.40  # share of cooling load moved off-peak
    min_headway_min: float = 2.0  # physical signalling limit

    def __post_init__(self) -> None:
        for field in ("metro_headway_cut_frac", "cooling_load_shift_frac"):
            if not 0.0 <= getattr(self, field) <= 1.0:
                raise ValueError(f"{field} must be between 0 and 1")
        if self.dynamic_toll_peak_aed is not None and self.dynamic_toll_peak_aed < 0:
            raise ValueError("dynamic_toll_peak_aed must be >= 0")

    @classmethod
    def from_any(cls, policy: "str | dict | ActuationPolicy | None") -> "ActuationPolicy":
        if policy is None:
            return PRESET_POLICIES["full_response"]
        if isinstance(policy, ActuationPolicy):
            return policy
        if isinstance(policy, str):
            if policy not in PRESET_POLICIES:
                raise ValueError(
                    f"Unknown policy {policy!r}. Presets: {sorted(PRESET_POLICIES)}"
                )
            return PRESET_POLICIES[policy]
        if isinstance(policy, dict):
            return cls(**policy)
        raise TypeError(f"Unsupported policy type: {type(policy).__name__}")


PRESET_POLICIES: dict[str, ActuationPolicy] = {
    "full_response": ActuationPolicy(),
    "toll_only": ActuationPolicy("toll_only", 12.0, 0.0, 0.0),
    "metro_only": ActuationPolicy("metro_only", None, 0.40, 0.0),
    "cooling_only": ActuationPolicy("cooling_only", None, 0.0, 0.40),
}


# ---------------------------------------------------------------------- helpers
def smoothstep(x: float) -> float:
    """0->1 ease-in-out curve."""
    x = float(np.clip(x, 0.0, 1.0))
    return x * x * (3.0 - 2.0 * x)


def _hex_to_rgb(h: str) -> np.ndarray:
    return np.array([int(h[i : i + 2], 16) for i in (1, 3, 5)], dtype=float)


def stress_to_hex(stress: float) -> str:
    """Map stress 0..1 onto Green -> Amber -> Red (exact endpoints)."""
    s = float(np.clip(stress, 0.0, 1.0))
    if s <= 0.5:
        a, b, t = GREEN_HEX, AMBER_HEX, s / 0.5
    else:
        a, b, t = AMBER_HEX, RED_HEX, (s - 0.5) / 0.5
    rgb = _hex_to_rgb(a) + (_hex_to_rgb(b) - _hex_to_rgb(a)) * t
    r, g, bl = (int(round(v)) for v in rgb)
    return f"#{r:02X}{g:02X}{bl:02X}"


def stress_to_status(stress: float) -> str:
    return "green" if stress < 0.25 else "amber" if stress < 0.75 else "red"


# -------------------------------------------------------------------- simulator
class DubaiGridSimulator:
    """Tick-based, deterministic (seeded) simulator of three Dubai zones."""

    def __init__(
        self,
        seed_csv: str | Path | None = None,
        start_hour: int = 17,
        rng_seed: int = 42,
        tick_minutes: float = 15.0,
        roi_assumptions: ROIAssumptions | None = None,
    ) -> None:
        self.seed_csv = Path(seed_csv) if seed_csv else DEFAULT_SEED_PATH
        self.start_hour = start_hour
        self.rng_seed = rng_seed
        self.tick_minutes = tick_minutes
        self.roi = ROITracker(roi_assumptions, tick_minutes)
        self._seed_df = pd.read_csv(self.seed_csv)
        self.reset()

    # ------------------------------------------------------------ lifecycle
    def reset(self) -> dict[str, Any]:
        """Reload the seed state and clear any crisis/actuation."""
        hour_rows = self._seed_df[self._seed_df["hour"] == self.start_hour]
        if hour_rows.empty:
            raise ValueError(
                f"No seed rows for hour={self.start_hour}; "
                f"available: {sorted(self._seed_df['hour'].unique())}"
            )
        z = hour_rows.set_index("zone_id").drop(columns="hour").copy()
        for col in ("dewa_load_pct", "salik_congestion_pct", "metro_headway_min", "ambient_temp_c"):
            z[f"baseline_{col}"] = z[col]
        z["salik_toll_aed"] = z["salik_base_toll_aed"]  # lever
        z["cooling_shift_frac"] = 0.0  # lever
        z["volume_ratio"] = 1.0
        z["modeshift_frac"] = 0.0
        for col in ("dewa_load_pct", "salik_congestion_pct", "metro_headway_min", "ambient_temp_c"):
            z[f"crisis_{col}"] = z[col]  # counterfactual = baseline until a crisis hits
        self.zones = z
        self.rng = np.random.default_rng(self.rng_seed)
        self.tick_count = 0
        self.phase = "normal"  # normal | crisis | actuating | stabilized
        self.scenario: str | None = None
        self.policy: ActuationPolicy | None = None
        self._act_tick = 0
        self._lever_start: dict[str, pd.Series] = {}
        self._lever_target: dict[str, pd.Series] = {}
        self.history: list[dict[str, Any]] = []
        self.roi.reset()
        self._update_stress()
        return self.snapshot()

    # --------------------------------------------------------------- crisis
    def trigger_crisis(self, scenario: str = "marina_surge_heatwave") -> dict[str, Any]:
        """Instantly impose a crisis scenario (zones turn red)."""
        if scenario not in SCENARIOS:
            raise ValueError(f"Unknown scenario {scenario!r}. Available: {sorted(SCENARIOS)}")
        z = self.zones
        for zone_id, spec in SCENARIOS[scenario]["zones"].items():
            if zone_id not in z.index:
                continue
            z.loc[zone_id, "ambient_temp_c"] = spec["ambient_temp_c"]
            z.loc[zone_id, "dewa_load_pct"] = spec["dewa_load_pct"]
            z.loc[zone_id, "salik_congestion_pct"] = spec["salik_congestion_pct"]
            z.loc[zone_id, "metro_headway_min"] = round(
                z.loc[zone_id, "baseline_metro_headway_min"] * spec["headway_mult"], 2
            )
        # reset levers and freeze the counterfactual used for ROI
        z["salik_toll_aed"] = z["salik_base_toll_aed"]
        z["cooling_shift_frac"] = 0.0
        z["volume_ratio"] = 1.0
        z["modeshift_frac"] = 0.0
        for col in ("dewa_load_pct", "salik_congestion_pct", "metro_headway_min", "ambient_temp_c"):
            z[f"crisis_{col}"] = z[col]
        self.scenario = scenario
        self.policy = None
        self._act_tick = 0
        self.phase = "crisis"
        self.roi.reset()
        self._update_stress()
        return self._record()

    # ------------------------------------------------------------ actuation
    def apply_actuation(
        self, policy: "str | dict | ActuationPolicy | None" = "full_response"
    ) -> dict[str, Any]:
        """Arm a response policy; the next ``ACTUATION_TICKS`` ticks apply it smoothly.

        ``policy`` may be a preset name (``full_response``, ``toll_only``,
        ``metro_only``, ``cooling_only``), a dict of ``ActuationPolicy`` fields,
        or an ``ActuationPolicy``.
        """
        if self.phase == "normal":
            raise RuntimeError("No active crisis; call trigger_crisis() first")
        pol = ActuationPolicy.from_any(policy)
        z = self.zones

        self._lever_start = {
            "toll": z["salik_toll_aed"].copy(),
            "headway": z["metro_headway_min"].copy(),
            "shift": z["cooling_shift_frac"].copy(),
        }
        toll_target = self._lever_start["toll"].copy()
        if pol.dynamic_toll_peak_aed is not None:
            toll_target = np.maximum(toll_target, pol.dynamic_toll_peak_aed)
        headway_target = self._lever_start["headway"].copy()
        if pol.metro_headway_cut_frac > 0:
            boosted = np.maximum(
                z["baseline_metro_headway_min"] * (1.0 - pol.metro_headway_cut_frac),
                pol.min_headway_min,
            )
            headway_target = np.minimum(headway_target, boosted)
        shift_target = np.maximum(self._lever_start["shift"], pol.cooling_load_shift_frac)

        self._lever_target = {
            "toll": pd.Series(toll_target, index=z.index),
            "headway": pd.Series(headway_target, index=z.index),
            "shift": pd.Series(shift_target, index=z.index),
        }
        self.policy = pol
        self._act_tick = 0
        self.phase = "actuating"
        return self._record()

    # ----------------------------------------------------------------- tick
    def tick(self) -> dict[str, Any]:
        """Advance one step and return the new snapshot."""
        self.tick_count += 1
        if self.phase == "normal":
            self._idle_noise()
        elif self.phase == "actuating":
            self._act_tick += 1
            self._set_levers(smoothstep(self._act_tick / ACTUATION_TICKS))
            if self._act_tick >= ACTUATION_TICKS:
                self.phase = "stabilized"
        # ROI accrues once a policy has been applied (it then holds when stabilized)
        if self.phase in ("actuating", "stabilized"):
            self.roi.update(self.zones)
        self._update_stress()
        return self._record()

    def run(self, ticks: int = ACTUATION_TICKS) -> list[dict[str, Any]]:
        return [self.tick() for _ in range(ticks)]

    # ------------------------------------------------------------- internals
    def _set_levers(self, p: float) -> None:
        z = self.zones
        s, t = self._lever_start, self._lever_target
        z["salik_toll_aed"] = s["toll"] + (t["toll"] - s["toll"]) * p
        z["metro_headway_min"] = s["headway"] + (t["headway"] - s["headway"]) * p
        z["cooling_shift_frac"] = s["shift"] + (t["shift"] - s["shift"]) * p

        base_toll = z["salik_base_toll_aed"].where(z["salik_base_toll_aed"] > 0, 1.0)
        toll_volume = (z["salik_toll_aed"] / base_toll) ** TOLL_ELASTICITY
        crisis_hw = z["crisis_metro_headway_min"]
        hw_cut = ((crisis_hw - z["metro_headway_min"]) / crisis_hw).clip(0.0, 1.0)
        z["modeshift_frac"] = MODE_SHIFT_COEFF * hw_cut
        z["volume_ratio"] = toll_volume * (1.0 - z["modeshift_frac"])

        z["salik_congestion_pct"] = np.maximum(
            z["baseline_salik_congestion_pct"],
            z["crisis_salik_congestion_pct"] * z["volume_ratio"] ** CONGESTION_EXPONENT,
        )
        z["dewa_load_pct"] = np.maximum(
            z["baseline_dewa_load_pct"],
            z["crisis_dewa_load_pct"] * (1.0 - z["cooling_share_frac"] * z["cooling_shift_frac"]),
        )

    def _idle_noise(self) -> None:
        z = self.zones
        n = len(z)
        z["dewa_load_pct"] = np.clip(
            z["baseline_dewa_load_pct"] + self.rng.normal(0, 0.6, n), 0, 100
        )
        z["salik_congestion_pct"] = np.clip(
            z["baseline_salik_congestion_pct"] + self.rng.normal(0, 1.2, n), 0, 100
        )
        z["metro_headway_min"] = np.maximum(
            1.5, z["baseline_metro_headway_min"] + self.rng.normal(0, 0.05, n)
        )
        z["ambient_temp_c"] = z["baseline_ambient_temp_c"] + self.rng.normal(0, 0.1, n)

    def _update_stress(self) -> None:
        z = self.zones
        d_floor = z["baseline_dewa_load_pct"] + DEWA_DEADBAND
        s_floor = z["baseline_salik_congestion_pct"] + SALIK_DEADBAND
        h_base = z["baseline_metro_headway_min"]
        h_floor = h_base + HEADWAY_DEADBAND_MIN
        h_red = h_base * RED_HEADWAY_MULT

        def norm(x, lo, hi):
            return np.clip((x - lo) / np.maximum(hi - lo, 1e-9), 0.0, 1.0)

        stress = (
            STRESS_WEIGHTS["dewa"] * norm(z["dewa_load_pct"], d_floor, RED_DEWA_PCT)
            + STRESS_WEIGHTS["salik"] * norm(z["salik_congestion_pct"], s_floor, RED_SALIK_PCT)
            + STRESS_WEIGHTS["metro"] * norm(z["metro_headway_min"], h_floor, h_red)
        )
        z["stress"] = np.clip(stress, 0.0, 1.0)
        z["color"] = [stress_to_hex(s) for s in z["stress"]]
        z["status"] = [stress_to_status(s) for s in z["stress"]]

    # ------------------------------------------------------------- reporting
    def sim_time(self) -> datetime:
        start = datetime(2026, 7, 15, self.start_hour, 0, tzinfo=DUBAI_TZ)
        return start + timedelta(minutes=self.tick_minutes * self.tick_count)

    def snapshot(self) -> dict[str, Any]:
        """JSON-serialisable view of the current state (for the API/frontend)."""
        zones = []
        for zone_id, r in self.zones.iterrows():
            zones.append(
                {
                    "zone_id": zone_id,
                    "name": r["name"],
                    "lat": float(r["lat"]),
                    "lon": float(r["lon"]),
                    "dewa_load_pct": round(float(r["dewa_load_pct"]), 1),
                    "salik_congestion_pct": round(float(r["salik_congestion_pct"]), 1),
                    "metro_headway_min": round(float(r["metro_headway_min"]), 2),
                    "ambient_temp_c": round(float(r["ambient_temp_c"]), 1),
                    "salik_toll_aed": round(float(r["salik_toll_aed"]), 2),
                    "stress": round(float(r["stress"]), 3),
                    "status": r["status"],
                    "color": r["color"],
                }
            )
        return {
            "tick": self.tick_count,
            "sim_time": self.sim_time().isoformat(),
            "phase": self.phase,
            "scenario": self.scenario,
            "policy": asdict(self.policy) if self.policy else None,
            "actuation_progress": round(self._act_tick / ACTUATION_TICKS, 2),
            "zones": zones,
            "roi": self.roi.summary().to_dict(),
        }

    def _record(self) -> dict[str, Any]:
        snap = self.snapshot()
        self.history.append(snap)
        return snap
