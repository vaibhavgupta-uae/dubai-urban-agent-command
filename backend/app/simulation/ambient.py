"""Ambient telemetry jitter for the NOMINAL (no incident) digital-twin view.

Produces tiny, bounded, mean-reverting wobble around the baseline 17:00 values so the
dashboard looks like a live feed before any crisis is triggered. It never mutates the
simulator: it only computes *display* values from a baseline snapshot.

Safety: jitter is clamped to the requested amplitude AND to hard ceilings that sit well
below the red-zone breach thresholds (DEWA 85%, Salik 80%), so a pulse can never look
like an alarm.
"""

from __future__ import annotations

import random
from typing import Any

# Max absolute deviation from baseline (percentage points / degrees C)
DEWA_JITTER_PCT = 1.2
SALIK_JITTER_PCT = 1.5
TEMP_JITTER_C = 0.2

# Hard display ceilings, well below the 85% / 80% breach thresholds
DEWA_BREACH_PCT = 85.0
SALIK_BREACH_PCT = 80.0
# (Downtown's 17:00 baseline is already 79% DEWA, so +1.2 lands at ~80.2: still >4 points of headroom)
DEWA_CEILING_PCT = 82.0
SALIK_CEILING_PCT = 72.0

_REVERT = 0.55  # share of the previous offset kept each step (mean reversion)
_STEP_FRAC = 0.7  # random step as a fraction of the amplitude


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


class AmbientTwin:
    """Bounded random walk per zone/metric around a baseline snapshot."""

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(seed)
        self._base: dict[str, dict[str, float]] = {}
        self._off: dict[str, dict[str, float]] = {}

    # -- setup ---------------------------------------------------------
    def rebase(self, zones: list[dict[str, Any]]) -> None:
        """(Re)anchor on baseline zone telemetry; offsets start at zero."""
        self._base = {
            z["zone_id"]: {
                "dewa": float(z["dewa_load_pct"]),
                "salik": float(z["salik_congestion_pct"]),
                "temp": float(z["ambient_temp_c"]),
            }
            for z in zones
        }
        self._off = {zid: {"dewa": 0.0, "salik": 0.0, "temp": 0.0} for zid in self._base}

    @property
    def ready(self) -> bool:
        return bool(self._base)

    # -- evolution -----------------------------------------------------
    def step(self) -> None:
        amps = {"dewa": DEWA_JITTER_PCT, "salik": SALIK_JITTER_PCT, "temp": TEMP_JITTER_C}
        for off in self._off.values():
            for k, amp in amps.items():
                nxt = _REVERT * off[k] + self._rng.uniform(-1.0, 1.0) * amp * _STEP_FRAC
                off[k] = _clamp(nxt, -amp, amp)

    # -- read ----------------------------------------------------------
    def values(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for zid, base in self._base.items():
            off = self._off[zid]
            out[zid] = {
                "dewa_load_pct": round(
                    _clamp(base["dewa"] + off["dewa"], 0.0, min(DEWA_CEILING_PCT, DEWA_BREACH_PCT - 3)), 1
                ),
                "salik_congestion_pct": round(
                    _clamp(base["salik"] + off["salik"], 0.0, min(SALIK_CEILING_PCT, SALIK_BREACH_PCT - 8)), 1
                ),
                "ambient_temp_c": round(base["temp"] + off["temp"], 2),
            }
        return out

    def overlay(self, zones: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Copy of ``zones`` with the current ambient telemetry applied."""
        vals = self.values()
        return [{**z, **vals.get(z["zone_id"], {})} for z in zones]

    def pulse(self) -> dict[str, Any]:
        """Advance one step and return the payload for an `ambient_pulse` event."""
        self.step()
        vals = self.values()
        peak_zone, peak = max(vals.items(), key=lambda kv: kv[1]["dewa_load_pct"])
        return {
            "zones": [{"zone_id": zid, **v} for zid, v in vals.items()],
            "peak_dewa_load_pct": peak["dewa_load_pct"],
            "peak_zone_id": peak_zone,
        }
