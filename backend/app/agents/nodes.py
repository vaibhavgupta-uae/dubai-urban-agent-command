"""Agent nodes for the Dubai urban-resilience LangGraph.

Pipeline::

    telemetry -> forecasting -> negotiation -> guardrail -> actuation -> END
                                                   |            ^
                                                   +-- HOTL ----+  (pauses for UAE Pass approval)

Every node signs an Ed25519 JSON-LD A2A receipt with ``get_signer().sign_receipt``
and returns it in ``receipts`` (the state reducer appends it).

Simulator access
----------------
The ``DubaiGridSimulator`` is stateful and not checkpoint-serialisable, so it
lives in a per-``thread_id`` registry (``get_simulator``) instead of the graph
state. The state only carries JSON snapshots of it.
"""

from __future__ import annotations

import copy
import itertools
import json
import math
import os
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from app.crypto.signer import get_signer
from app.simulation.dubai_grid import (
    ACTUATION_TICKS,
    GREEN_HEX,
    ActuationPolicy,
    DubaiGridSimulator,
)  # GREEN_HEX is re-exported for callers that colour-check snapshots

from .state import UrbanAgentState

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

# ----------------------------------------------------------------- thresholds
DEWA_BREACH_PCT = 85.0  # telemetry: DEWA substation load above this is a breach
SALIK_BREACH_PCT = 80.0  # telemetry: Salik corridor congestion above this is a breach
THERMAL_LIMIT_PCT = 95.0  # derated transformer thermal limit at ~46C ambient
FORECAST_HORIZON_MIN = 60

# guardrail: risk-tier thresholds. Above these a lever is annotated ELEVATED_RISK; they do NOT
# gate approval - every actuation decision needs UAE Pass sign-off regardless.
AUTONOMOUS_TOLL_LIMIT_AED = 8.0
AUTONOMOUS_COOLING_SHIFT_LIMIT = 0.25

# Full engineering bounds, shared by the Negotiation Agent and the human sliders
# (the human may move any lever up or down inside them; toll floor = baseline toll).
ENG_TOLL_MAX_AED = 12.0
ENG_METRO_MAX_PCT = 40.0
ENG_COOLING_MAX_PCT = 45.0

DEFAULT_MODEL = "claude-3-5-sonnet-latest"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"


# ----------------------------------------------------------- simulator registry
_SIMULATORS: dict[str, DubaiGridSimulator] = {}
_SIM_LOCK = threading.Lock()


def get_simulator(thread_id: str, scenario: str | None = None) -> DubaiGridSimulator:
    """Return the simulator for ``thread_id``, creating it (and triggering
    ``scenario``) on first use."""
    with _SIM_LOCK:
        sim = _SIMULATORS.get(thread_id)
        if sim is None:
            sim = DubaiGridSimulator()
            if scenario:
                sim.trigger_crisis(scenario)
            _SIMULATORS[thread_id] = sim
        return sim


def set_simulator(thread_id: str, sim: DubaiGridSimulator) -> None:
    """Inject a pre-built simulator (tests, custom seeds)."""
    with _SIM_LOCK:
        _SIMULATORS[thread_id] = sim


def drop_simulator(thread_id: str) -> None:
    with _SIM_LOCK:
        _SIMULATORS.pop(thread_id, None)


# --------------------------------------------------------------------- helpers
def _jsonable(obj: Any) -> Any:
    """Coerce numpy scalars etc. so receipts are canonical-JSON safe."""
    return json.loads(json.dumps(obj, default=float))


def _sign(sender: str, receiver: str, payload: dict[str, Any]) -> dict[str, Any]:
    return get_signer().sign_receipt(sender, receiver, _jsonable(payload))


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _all_green(snapshot: dict[str, Any]) -> bool:
    """True when every zone is in the green band (stress < 0.25, color ~ GREEN_HEX)."""
    return all(z["status"] == "green" for z in snapshot["zones"])


def _policy_dict(policy: ActuationPolicy) -> dict[str, Any]:
    return asdict(policy)


# ===================================================================== telemetry
def telemetry_node(state: UrbanAgentState) -> dict[str, Any]:
    """telemetry_agent -> forecasting_agent: detect threshold breaches."""
    thread_id = state["thread_id"]
    sim = get_simulator(thread_id, state.get("scenario"))
    snapshot = state.get("grid_snapshot") or sim.snapshot()

    breaches: list[dict[str, Any]] = []
    for z in snapshot["zones"]:
        if z["dewa_load_pct"] > DEWA_BREACH_PCT:
            breaches.append(
                {"zone_id": z["zone_id"], "metric": "dewa_load_pct",
                 "value": z["dewa_load_pct"], "threshold": DEWA_BREACH_PCT}
            )
        if z["salik_congestion_pct"] > SALIK_BREACH_PCT:
            breaches.append(
                {"zone_id": z["zone_id"], "metric": "salik_congestion_pct",
                 "value": z["salik_congestion_pct"], "threshold": SALIK_BREACH_PCT}
            )

    critical = any(
        (b["metric"] == "dewa_load_pct" and b["value"] >= 90.0)
        or (b["metric"] == "salik_congestion_pct" and b["value"] >= 85.0)
        for b in breaches
    )
    worst = max(snapshot["zones"], key=lambda z: z["stress"])
    alert = {
        "type": "telemetry_alert",
        "breached": bool(breaches),
        "severity": "CRITICAL" if critical else "WARNING" if breaches else "NOMINAL",
        "scenario": state.get("scenario"),
        "tick": snapshot["tick"],
        "sim_time": snapshot["sim_time"],
        "worst_zone": worst["zone_id"],
        "ambient_temp_c": max(z["ambient_temp_c"] for z in snapshot["zones"]),
        "breaches": breaches,
        "thresholds": {"dewa_load_pct": DEWA_BREACH_PCT, "salik_congestion_pct": SALIK_BREACH_PCT},
    }
    receipt = _sign("telemetry_agent", "forecasting_agent", alert)
    return {
        "grid_snapshot": snapshot,
        "telemetry_alert": alert,
        "status": "RUNNING" if breaches else "NOMINAL",
        "receipts": [receipt],
    }


# ==================================================================== forecasting
def project_zone_risk(z: dict[str, Any]) -> dict[str, Any]:
    """60-minute cascade projection for one zone from its current snapshot.

    Heat drives cooling demand, so DEWA load keeps climbing; if the substation
    trips, traffic signals/tunnel systems degrade and the Salik corridor
    gridlocks. Logistic curves convert the projected values into probabilities.
    """
    load, temp, cong = z["dewa_load_pct"], z["ambient_temp_c"], z["salik_congestion_pct"]
    load_growth = 0.5 * max(0.0, temp - 40.0) + 1.5  # points per hour
    proj_load = load + load_growth
    trip_prob = _sigmoid(0.8 * (proj_load - THERMAL_LIMIT_PCT))

    proj_cong = min(100.0, cong + 4.0 + 6.0 * trip_prob)  # outage spillover into traffic
    gridlock_prob = _sigmoid(0.25 * (proj_cong - 92.0))
    cascade = 1.0 - (1.0 - trip_prob) * (1.0 - gridlock_prob)

    if load >= THERMAL_LIMIT_PCT:
        eta = 0.0
    elif load_growth > 0 and proj_load >= THERMAL_LIMIT_PCT:
        eta = round(FORECAST_HORIZON_MIN * (THERMAL_LIMIT_PCT - load) / load_growth, 1)
    else:
        eta = None  # not expected within the horizon
    return {
        "zone_id": z["zone_id"],
        "projected_dewa_load_pct": round(proj_load, 1),
        "thermal_trip_prob": round(trip_prob, 3),
        "minutes_to_thermal_limit": eta,
        "projected_salik_congestion_pct": round(proj_cong, 1),
        "gridlock_prob": round(gridlock_prob, 3),
        "cascade_risk": round(cascade, 3),
    }


def forecasting_node(state: UrbanAgentState) -> dict[str, Any]:
    """forecasting_agent -> negotiation_agent: 60-minute cascade risk."""
    snapshot = state["grid_snapshot"]
    zones = [project_zone_risk(z) for z in snapshot["zones"]]
    top = max(zones, key=lambda r: r["cascade_risk"])
    risk = top["cascade_risk"]
    level = "CRITICAL" if risk >= 0.8 else "HIGH" if risk >= 0.6 else "ELEVATED" if risk >= 0.3 else "LOW"
    gridlock_zones = [r for r in zones if r["zone_id"] in ("dubai_marina", "business_bay")]

    threats = []
    for r in zones:
        if r["thermal_trip_prob"] >= 0.5:
            threats.append(
                f"{r['zone_id']}: {r['thermal_trip_prob']:.0%} chance of substation thermal trip "
                f"within {FORECAST_HORIZON_MIN} min"
            )
        if r["gridlock_prob"] >= 0.5:
            threats.append(f"{r['zone_id']}: {r['gridlock_prob']:.0%} chance of Salik corridor gridlock")

    report = {
        "type": "forecast_report",
        "horizon_minutes": FORECAST_HORIZON_MIN,
        "cascade_risk": risk,
        "risk_level": level,
        "highest_risk_zone": top["zone_id"],
        "substation_thermal_trip_prob": max(r["thermal_trip_prob"] for r in zones),
        "marina_business_bay_gridlock_prob": max(r["gridlock_prob"] for r in gridlock_zones),
        "zones": zones,
        "primary_threats": threats,
        "basis_alert": (state.get("telemetry_alert") or {}).get("severity"),
    }
    receipt = _sign("forecasting_agent", "negotiation_agent", report)
    return {"forecast_report": report, "receipts": [receipt]}


# ==================================================================== negotiation
class PolicyProposal(BaseModel):
    """Structured output requested from the LLM."""

    dynamic_toll_peak_aed: float | None = Field(
        None, ge=0, le=ENG_TOLL_MAX_AED,
        description="Dynamic Salik peak toll in AED (6.0 = baseline, max 12.0); null to leave tolls unchanged.",
    )
    metro_headway_cut_frac: float = Field(
        ..., ge=0, le=ENG_METRO_MAX_PCT / 100,
        description="Fractional Metro headway reduction (0.4 = 40% shorter headways; max 0.40).",
    )
    cooling_load_shift_frac: float = Field(
        ..., ge=0, le=ENG_COOLING_MAX_PCT / 100,
        description="Fraction of district-cooling load shifted off-peak (max 0.45).",
    )
    rationale: str = Field(..., description="2-4 sentences on the Dual-ROI and green-recovery reasoning.")


@dataclass(frozen=True)
class NegotiationWeights:
    """Heuristic valuation used by the deterministic planner (all AED)."""

    co2_aed_per_tonne: float = 200.0  # ~USD 55/t social cost of carbon
    commuter_aed_per_minute: float = 0.75  # ~AED 45 / hour value of time
    metro_cost_per_10pct_cut: float = 8_000.0  # extra train-km for the window
    cooling_cost_per_10pct_shift: float = 5_000.0  # thermal-storage cycling/dispatch
    toll_equity_cost_per_aed: float = 3_000.0  # public-acceptance cost per AED above base


WEIGHTS = NegotiationWeights()

# Candidate grid for the deterministic planner
_TOLLS = (8.0, 12.0)
_METRO_CUTS = (0.3, 0.4)
_COOLING_SHIFTS = (0.25, 0.35, 0.45)


def project_policy(sim: DubaiGridSimulator, policy: ActuationPolicy) -> dict[str, Any]:
    """What-if: run ``policy`` on a copy of the simulator for the actuation window."""
    clone = copy.deepcopy(sim)
    clone.apply_actuation(policy)
    clone.run(ACTUATION_TICKS)
    snap = clone.snapshot()
    roi = snap["roi"]
    biz, soc = roi["business"], roi["societal"]
    base_toll = float(clone.zones["salik_base_toll_aed"].max())
    toll_aed = policy.dynamic_toll_peak_aed or base_toll
    cost = (
        policy.metro_headway_cut_frac * 10 * WEIGHTS.metro_cost_per_10pct_cut
        + policy.cooling_load_shift_frac * 10 * WEIGHTS.cooling_cost_per_10pct_shift
        + max(0.0, toll_aed - base_toll) * WEIGHTS.toll_equity_cost_per_aed
    )
    societal_value = (
        soc["co2_avoided_tonnes"] * WEIGHTS.co2_aed_per_tonne
        + soc["commuter_minutes_saved"] * WEIGHTS.commuter_aed_per_minute
    )
    return {
        "horizon_ticks": ACTUATION_TICKS,
        "all_zones_green": _all_green(snap),
        "final_zone_status": {z["zone_id"]: z["status"] for z in snap["zones"]},
        "final_zone_colors": {z["zone_id"]: z["color"] for z in snap["zones"]},
        "business": biz,
        "societal": soc,
        "societal_value_aed": round(societal_value, 2),
        "intervention_cost_aed": round(cost, 2),
        "net_value_aed": round(biz["total_aed"] + societal_value - cost, 2),
    }


def _deterministic_policy(sim: DubaiGridSimulator) -> tuple[ActuationPolicy, dict[str, Any], str]:
    """Pick the best candidate by net dual-ROI value, preferring ones that return
    every zone to green."""
    evaluated = []
    for toll, cut, shift in itertools.product(_TOLLS, _METRO_CUTS, _COOLING_SHIFTS):
        pol = ActuationPolicy(
            name="deterministic_dual_roi",
            dynamic_toll_peak_aed=toll,
            metro_headway_cut_frac=cut,
            cooling_load_shift_frac=shift,
        )
        evaluated.append((pol, project_policy(sim, pol)))
    green = [e for e in evaluated if e[1]["all_zones_green"]]
    pool = green or evaluated
    pol, proj = max(pool, key=lambda e: e[1]["net_value_aed"])
    rationale = (
        f"Evaluated {len(evaluated)} candidate policies over {ACTUATION_TICKS} ticks and picked the "
        f"best net dual-ROI"
        f"{' among those restoring every zone to green' if green else ' (none restored all zones)'}: "
        f"Salik peak toll AED {pol.dynamic_toll_peak_aed:g}, Metro headway -{pol.metro_headway_cut_frac:.0%}, "
        f"cooling load shift {pol.cooling_load_shift_frac:.0%}. Societal ROI (grid stability): "
        f"{proj['societal']['co2_avoided_tonnes']:.1f} tCO2 avoided and "
        f"{proj['societal']['commuter_minutes_saved']:,.0f} commuter-minutes saved. Business ROI: "
        f"AED {proj['business']['peak_grid_penalties_avoided_aed']:,.0f} in peak-grid penalties avoided "
        f"plus AED {proj['business']['dynamic_toll_revenue_aed']:,.0f} dynamic toll revenue."
    )
    return pol, proj, rationale


def _llm_enabled() -> tuple[bool, str]:
    if os.getenv("MOCK_LLM", "false").strip().lower() in ("1", "true", "yes", "on"):
        return False, "MOCK_LLM=true"
    if _llm_provider() is None:
        return False, "no ANTHROPIC_API_KEY or OPENAI_API_KEY set"
    return True, ""


def _llm_provider() -> str | None:
    """'anthropic' | 'openai' | None. LLM_PROVIDER forces one; otherwise Anthropic, then OpenAI."""
    forced = os.getenv("LLM_PROVIDER", "").strip().lower()
    has = {"anthropic": bool(os.getenv("ANTHROPIC_API_KEY")), "openai": bool(os.getenv("OPENAI_API_KEY"))}
    if forced in has:
        return forced if has[forced] else None
    for name in ("anthropic", "openai"):
        if has[name]:
            return name
    return None


def _llm_model_name() -> str:
    if _llm_provider() == "openai":
        return os.getenv("OPENAI_MODEL", DEFAULT_OPENAI_MODEL)
    return os.getenv("ANTHROPIC_MODEL", DEFAULT_MODEL)


_SYSTEM_PROMPT = """You are the Negotiation Agent for Dubai's urban-resilience control plane.
Propose ONE actuation policy that balances:
 - Societal ROI: DEWA grid stability (avoid substation thermal trips), CO2 avoided, commuter minutes saved.
 - Business ROI: peak-grid penalties avoided and Salik/RTA dynamic toll revenue.
Optimize strictly for maximum Dual-ROI, net of intervention cost: Business ROI (avoided DEWA peak-grid
penalties plus dynamic toll revenue) AND Societal ROI (tCO2 avoided plus commuter minutes saved), while
restoring EVERY zone to green. Choose the best policy across the full engineering bounds:
 - dynamic_toll_peak_aed: 6.0 (baseline = no surge) to 12.0 AED
 - metro_headway_cut_frac: 0.00 to 0.40 (headway reduction)
 - cooling_load_shift_frac: 0.00 to 0.45 (district-cooling load moved off-peak)
Do NOT treat 8 AED or 25% (or any other number) as a target to stay under, and do not self-censor or
trade ROI for caution: use the strength each lever's marginal benefit justifies, up to the bounds.
Human authorization via UAE Pass is MANDATORY for every actuation decision regardless of risk tier, and the
operator can adjust each lever up or down before signing - so your job is the best policy, not the safest-looking one."""


def _llm_policy(
    state: UrbanAgentState, sim: DubaiGridSimulator
) -> tuple[ActuationPolicy, dict[str, Any], str]:
    model_name = _llm_model_name()
    if _llm_provider() == "openai":
        from langchain_openai import ChatOpenAI  # imported lazily: only needed off-mock

        llm = ChatOpenAI(model=model_name, temperature=0, max_tokens=700, timeout=30, max_retries=1)
    else:
        from langchain_anthropic import ChatAnthropic

        llm = ChatAnthropic(model=model_name, temperature=0, max_tokens=700, timeout=30, max_retries=1)
    structured = llm.with_structured_output(PolicyProposal)
    context = {
        "scenario": state.get("scenario"),
        "telemetry_alert": state.get("telemetry_alert"),
        "forecast_report": state.get("forecast_report"),
        "zones": [
            {k: z[k] for k in ("zone_id", "dewa_load_pct", "salik_congestion_pct",
                               "metro_headway_min", "ambient_temp_c", "status")}
            for z in state["grid_snapshot"]["zones"]
        ],
    }
    result: PolicyProposal = structured.invoke(
        [("system", _SYSTEM_PROMPT), ("human", json.dumps(context, default=float))]
    )
    pol = ActuationPolicy(
        name="llm_dual_roi",
        # clamp to the engineering envelope even if the model ignored the schema bounds
        dynamic_toll_peak_aed=(
            None if result.dynamic_toll_peak_aed is None else min(result.dynamic_toll_peak_aed, ENG_TOLL_MAX_AED)
        ),
        metro_headway_cut_frac=min(result.metro_headway_cut_frac, ENG_METRO_MAX_PCT / 100),
        cooling_load_shift_frac=min(result.cooling_load_shift_frac, ENG_COOLING_MAX_PCT / 100),
    )
    return pol, project_policy(sim, pol), result.rationale.strip()


def negotiation_node(state: UrbanAgentState) -> dict[str, Any]:
    """negotiation_agent -> guardrail_agent: propose a dual-ROI ActuationPolicy."""
    sim = get_simulator(state["thread_id"], state.get("scenario"))
    enabled, reason = _llm_enabled()
    source, fallback_reason = "deterministic", reason
    result = None
    if enabled:
        try:
            result = _llm_policy(state, sim)
            source = f"{_llm_provider()}:{_llm_model_name()}"
            fallback_reason = ""
        except Exception as exc:  # network/auth/model-retired/parsing: degrade gracefully
            fallback_reason = f"LLM unavailable ({type(exc).__name__}: {str(exc)[:160]})"
    if result is None:
        result = _deterministic_policy(sim)
    policy, projection, rationale = result

    policy_dict = _policy_dict(policy)
    payload = {
        "type": "policy_proposal",
        "policy": policy_dict,
        "rationale": rationale,
        "projected_roi": projection,
        "source": source,
        "fallback_reason": fallback_reason or None,
    }
    receipt = _sign("negotiation_agent", "guardrail_agent", payload)
    return {
        "proposed_policy": policy_dict,
        "rationale": rationale,
        "projected_roi": projection,
        "receipts": [receipt],
    }


# ===================================================================== guardrail
def _baseline_toll(thread_id: str, scenario: str | None = None) -> float:
    return float(get_simulator(thread_id, scenario).zones["salik_base_toll_aed"].max())


def active_interventions(policy: ActuationPolicy, base_toll: float) -> dict[str, float]:
    """Levers that actually change something, in display units (AED, %, %)."""
    out: dict[str, float] = {}
    if policy.dynamic_toll_peak_aed is not None and policy.dynamic_toll_peak_aed > base_toll + 1e-6:
        out["salik_toll"] = float(policy.dynamic_toll_peak_aed)
    if policy.metro_headway_cut_frac > 1e-6:
        out["metro_headway"] = policy.metro_headway_cut_frac * 100.0
    if policy.cooling_load_shift_frac > 1e-6:
        out["cooling_load_shift"] = policy.cooling_load_shift_frac * 100.0
    return out


def guardrail_node(state: UrbanAgentState) -> dict[str, Any]:
    """guardrail_agent -> uae_pass_human. Every actuation decision needs UAE Pass sign-off;
    the 8 AED / 25% thresholds only annotate the risk tier of the signed receipt."""
    policy = ActuationPolicy.from_any(dict(state["proposed_policy"]))
    base_toll = _baseline_toll(state["thread_id"], state.get("scenario"))
    active = active_interventions(policy, base_toll)

    # Threshold checks are RISK-TIER ANNOTATIONS only: they no longer decide whether a
    # human is needed (sovereign governance: every actuation decision needs UAE Pass).
    violations = []
    lever_risk: dict[str, dict[str, Any]] = {}
    if "salik_toll" in active:
        over = active["salik_toll"] > AUTONOMOUS_TOLL_LIMIT_AED
        lever_risk["salik_toll"] = {
            "value": active["salik_toll"], "unit": "AED", "limit": AUTONOMOUS_TOLL_LIMIT_AED,
            "risk_tier": "ELEVATED_RISK" if over else "WITHIN_SAFE_BOUNDS",
        }
        if over:
            violations.append(
                f"dynamic Salik toll AED {active['salik_toll']:g} exceeds autonomous limit "
                f"AED {AUTONOMOUS_TOLL_LIMIT_AED:g}"
            )
    if "metro_headway" in active:
        lever_risk["metro_headway"] = {
            "value": active["metro_headway"], "unit": "%", "limit": None,
            "risk_tier": "WITHIN_SAFE_BOUNDS",
        }
    if "cooling_load_shift" in active:
        over = active["cooling_load_shift"] > AUTONOMOUS_COOLING_SHIFT_LIMIT * 100.0
        lever_risk["cooling_load_shift"] = {
            "value": active["cooling_load_shift"], "unit": "%",
            "limit": AUTONOMOUS_COOLING_SHIFT_LIMIT * 100.0,
            "risk_tier": "ELEVATED_RISK" if over else "WITHIN_SAFE_BOUNDS",
        }
        if over:
            violations.append(
                f"cooling load shift {policy.cooling_load_shift_frac:.0%} exceeds autonomous limit "
                f"{AUTONOMOUS_COOLING_SHIFT_LIMIT:.0%}"
            )
    risk_tier = "ELEVATED_RISK" if violations else "WITHIN_SAFE_BOUNDS"

    # Mandatory HOTL: any proposed intervention must be signed off via UAE Pass.
    requires_hotl = bool(active)

    payload = {
        "type": "hotl_escalation" if requires_hotl else "guardrail_clearance",
        "decision": "ESCALATE_TO_HUMAN" if requires_hotl else "NO_INTERVENTION",
        "escalation_reason": "MANDATORY_HOTL_AUTHORIZATION" if requires_hotl else None,
        "mandatory_hotl": requires_hotl,
        "risk_tier": risk_tier,
        "lever_risk": lever_risk,
        "policy": _policy_dict(policy),
        "violations": violations,
        "limits": {
            "max_autonomous_toll_aed": AUTONOMOUS_TOLL_LIMIT_AED,
            "max_autonomous_cooling_shift_frac": AUTONOMOUS_COOLING_SHIFT_LIMIT,
        },
        "next": "uae_pass_human" if requires_hotl else "actuation",
    }
    # The registry has no "actuation" identity, so a no-op clearance is
    # self-addressed by the guardrail agent.
    receiver = "uae_pass_human" if requires_hotl else "guardrail_agent"
    receipt = _sign("guardrail_agent", receiver, payload)

    rationale = state.get("rationale", "")
    if requires_hotl:
        rationale += (
            " | Guardrail: mandatory UAE Pass human-on-the-loop sign-off required - "
            + (f"risk tier ELEVATED_RISK ({'; '.join(violations)})." if violations
               else "risk tier WITHIN_SAFE_BOUNDS (all levers within autonomous thresholds).")
        )
    else:
        rationale += " | Guardrail: no intervention proposed; nothing to authorize."
    return {
        "requires_hotl": requires_hotl,
        "status": "AWAITING_HOTL_APPROVAL" if requires_hotl else "RUNNING",
        "rationale": rationale,
        "receipts": [receipt],
    }


# ==================================================================== actuation
def actuation_node(state: UrbanAgentState) -> dict[str, Any]:
    """guardrail_agent -> telemetry_agent: execute the policy and restore green."""
    sim = get_simulator(state["thread_id"], state.get("scenario"))
    before = state["grid_snapshot"]

    # Defense in depth: whatever the routing did, a policy with any real intervention
    # never executes without a UAE Pass approval.
    proposed = ActuationPolicy.from_any(dict(state["proposed_policy"])) if state.get("proposed_policy") else None
    needs_human = state.get("requires_hotl") or (
        proposed is not None and bool(active_interventions(proposed, _baseline_toll(state["thread_id"], state.get("scenario"))))
    )
    if needs_human and not state.get("hotl_approved"):
        payload = {
            "type": "actuation_blocked",
            "reason": "UAE Pass human-on-the-loop approval not granted",
            "policy": state.get("proposed_policy"),
        }
        return {
            "status": "REJECTED",
            "receipts": [_sign("guardrail_agent", "telemetry_agent", payload)],
        }

    # Execute exactly what the human authorized (a subset of the proposal, if they
    # unchecked levers); otherwise the agent's proposal.
    human_policy = state.get("approved_policy")
    policy = ActuationPolicy.from_any(dict(human_policy or state["proposed_policy"]))
    sim.apply_actuation(policy)
    sim.run(ACTUATION_TICKS)
    after = sim.snapshot()
    resolved = _all_green(after)

    payload = {
        "type": "actuation",
        "policy": _policy_dict(policy),
        "proposed_policy": state.get("proposed_policy"),
        "human_modified": bool(human_policy)
        and dict(human_policy) != dict(state.get("proposed_policy") or {}),
        "approved_by": "uae_pass_human" if state.get("requires_hotl") else "autonomous",
        "ticks_advanced": ACTUATION_TICKS,
        "resolved": resolved,
        "before": {z["zone_id"]: {"status": z["status"], "color": z["color"]} for z in before["zones"]},
        "after": {z["zone_id"]: {"status": z["status"], "color": z["color"]} for z in after["zones"]},
        "realized_roi": after["roi"]["business"] | after["roi"]["societal"],
    }
    receipt = _sign("guardrail_agent", "telemetry_agent", payload)
    return {
        "grid_snapshot": after,
        "status": "RESOLVED" if resolved else "ACTUATED",
        "receipts": [receipt],
    }
