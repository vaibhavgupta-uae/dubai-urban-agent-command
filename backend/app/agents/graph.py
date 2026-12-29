"""LangGraph state machine wiring the four agents together.

    START -> telemetry -> forecasting -> negotiation -> guardrail
                 |                                         |
                 +-- no breach -> END                      +-- any intervention --> actuation (PAUSES before) -> END
                                                           +-- nothing proposed --> auto_actuation (no-op) --> END

Human-on-the-loop approval via UAE Pass is MANDATORY for every actuation decision:
the guardrail always escalates when any intervention is proposed, even if every lever
is inside the autonomous thresholds (those only set the receipt's ``risk_tier``:
ELEVATED_RISK vs WITHIN_SAFE_BOUNDS). ``actuation`` is compiled with
``interrupt_before=["actuation"]`` so the run always pauses for sign-off. LangGraph's
``interrupt_before`` is static, so the (never-executing-anything) empty-proposal case is
routed to ``auto_actuation``; ``actuation_node`` additionally refuses to run any real
intervention without ``hotl_approved``.

Resume a paused run::

    graph.update_state(config, {"hotl_approved": True}, as_node="guardrail")
    graph.invoke(None, config)

or use ``resolve_hotl(thread_id, approved=True)``, which also adds a
``uae_pass_human``-signed approval receipt.

Granular approval
-----------------
The operator may approve 1, 2 or all 3 proposed levers (Salik toll surge, Metro
headway boost, district-cooling load shift). ``resolve_hotl(..., approved_policy=
{...})`` takes the human-modified policy, e.g.::

    {"salik_toll_aed": 6.0,                # back to the 6 AED baseline = lever rejected
     "metro_headway_reduction_pct": 30,
     "cooling_load_shift_pct": 45}

Omitted keys keep the proposed value. The operator may move each lever up or down
anywhere inside the engineering bounds (Salik 6.0-12.0 AED, Metro headway cut 0-40%,
cooling shift 0-45%) - not capped at the Negotiation Agent's proposal. Any approved
value that differs from the proposal is recorded as MODIFIED (adjustment LOWERED /
RAISED / ADDED); levers switched off are REJECTED. The exact per-lever records are in
the signed ``uae_pass_human`` receipt and that exact policy is what ``actuation`` executes.
"""

from __future__ import annotations

import itertools
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.crypto.signer import get_signer
from app.simulation.dubai_grid import ActuationPolicy

from .nodes import (
    AUTONOMOUS_COOLING_SHIFT_LIMIT,
    AUTONOMOUS_TOLL_LIMIT_AED,
    ENG_COOLING_MAX_PCT,
    ENG_METRO_MAX_PCT,
    ENG_TOLL_MAX_AED,
    actuation_node,
    forecasting_node,
    get_simulator,
    guardrail_node,
    negotiation_node,
    project_policy,
    telemetry_node,
)
from .state import UrbanAgentState, new_state


# --------------------------------------------------------------------- routing
def route_after_telemetry(state: UrbanAgentState) -> str:
    alert = state.get("telemetry_alert") or {}
    return "forecasting" if alert.get("breached") else END


def route_after_guardrail(state: UrbanAgentState) -> str:
    # Mandatory HOTL: the guardrail sets requires_hotl for any proposed intervention,
    # so every real decision lands on the interrupted node.
    return "actuation" if state.get("requires_hotl") else "auto_actuation"


# ----------------------------------------------------------------------- build
def build_graph(checkpointer: Any | None = None):
    """Compile the graph. Defaults to an in-memory checkpointer."""
    builder = StateGraph(UrbanAgentState)
    builder.add_node("telemetry", telemetry_node)
    builder.add_node("forecasting", forecasting_node)
    builder.add_node("negotiation", negotiation_node)
    builder.add_node("guardrail", guardrail_node)
    builder.add_node("actuation", actuation_node)  # HOTL path: interrupted before it runs
    builder.add_node("auto_actuation", actuation_node)  # empty proposal only: nothing to authorize

    builder.add_edge(START, "telemetry")
    builder.add_conditional_edges(
        "telemetry", route_after_telemetry, {"forecasting": "forecasting", END: END}
    )
    builder.add_edge("forecasting", "negotiation")
    builder.add_edge("negotiation", "guardrail")
    builder.add_conditional_edges(
        "guardrail",
        route_after_guardrail,
        {"actuation": "actuation", "auto_actuation": "auto_actuation"},
    )
    builder.add_edge("actuation", END)
    builder.add_edge("auto_actuation", END)

    return builder.compile(
        checkpointer=checkpointer or MemorySaver(),
        interrupt_before=["actuation"],
    )


_graph = None


def get_graph():
    """Process-wide compiled graph (so checkpoints persist across API calls)."""
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


# --------------------------------------------------------------------- helpers
def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def run_incident(
    scenario: str = "marina_surge_heatwave",
    thread_id: str | None = None,
    graph=None,
) -> dict[str, Any]:
    """Start an incident. Returns the state at the first pause or at the end;
    ``status == "AWAITING_HOTL_APPROVAL"`` means it is waiting for UAE Pass."""
    graph = graph or get_graph()
    state = new_state(scenario, thread_id)
    return graph.invoke(state, _config(state["thread_id"]))


# ----------------------------------------------------------- granular HOTL levers
LEVERS = ("salik_toll", "metro_headway", "cooling_load_shift")
_EPS = 1e-6
_LEVER_META = {
    "salik_toll": {"label": "Dynamic Salik Surge", "unit": "AED"},
    "metro_headway": {"label": "RTA Metro Frequency Boost", "unit": "% headway reduction"},
    "cooling_load_shift": {"label": "DEWA District Cooling Load-Shift", "unit": "% load shifted"},
}


def engineering_bounds(base_toll: float) -> dict[str, dict[str, float]]:
    """Slider range per lever in display units (AED, %, %)."""
    return {
        "salik_toll": {"min": base_toll, "max": ENG_TOLL_MAX_AED},
        "metro_headway": {"min": 0.0, "max": ENG_METRO_MAX_PCT},
        "cooling_load_shift": {"min": 0.0, "max": ENG_COOLING_MAX_PCT},
    }


def _baseline_toll(thread_id: str) -> float:
    return float(get_simulator(thread_id).zones["salik_base_toll_aed"].max())


def _proposed_levers(policy: dict[str, Any], base_toll: float) -> dict[str, float]:
    """Active levers of a policy in display units (AED, %, %). Inactive ones are omitted."""
    levers: dict[str, float] = {}
    toll = policy.get("dynamic_toll_peak_aed")
    if toll is not None and float(toll) > base_toll + _EPS:
        levers["salik_toll"] = float(toll)
    cut = float(policy.get("metro_headway_cut_frac") or 0.0) * 100.0
    if cut > _EPS:
        levers["metro_headway"] = cut
    shift = float(policy.get("cooling_load_shift_frac") or 0.0) * 100.0
    if shift > _EPS:
        levers["cooling_load_shift"] = shift
    return levers


def _override_value(override: dict[str, Any], keys_pct: tuple[str, ...], keys_frac: tuple[str, ...]):
    """First present key among ``keys_pct`` (percent) / ``keys_frac`` (0..1) -> percent, else a sentinel."""
    for k in keys_pct:
        if k in override:
            return float(override[k]) if override[k] is not None else 0.0
    for k in keys_frac:
        if k in override:
            return float(override[k]) * 100.0 if override[k] is not None else 0.0
    return None


def _apply_override(
    proposed: dict[str, float], override: dict[str, Any] | None, base_toll: float
) -> dict[str, float]:
    """Approved levers = proposal, replaced by the operator's override.

    Omitted keys keep the proposed value. The operator may move any lever up OR down
    anywhere inside the engineering bounds (Salik baseline..12 AED, Metro 0..40%,
    cooling 0..45%) - not just below the AI's proposal - or switch it off (toll <=
    baseline, pct == 0). A lever the AI did not propose may also be added.
    """
    approved = dict(proposed)
    if not override:
        return approved

    # Salik toll (AED); a value at/below the baseline toll means "no surge"
    for k in ("salik_toll_aed", "dynamic_toll_peak_aed"):
        if k in override:
            v = override[k]
            if v is None or float(v) <= base_toll + _EPS:
                approved.pop("salik_toll", None)
            elif float(v) > ENG_TOLL_MAX_AED + _EPS:
                raise ValueError(
                    f"Approved toll AED {float(v):g} is outside the engineering bounds "
                    f"({base_toll:g}-{ENG_TOLL_MAX_AED:g} AED)"
                )
            else:
                approved["salik_toll"] = float(v)
            break

    for lever, keys_pct, keys_frac, max_pct in (
        ("metro_headway", ("metro_headway_reduction_pct",), ("metro_headway_cut_frac",), ENG_METRO_MAX_PCT),
        ("cooling_load_shift", ("cooling_load_shift_pct",), ("cooling_load_shift_frac",), ENG_COOLING_MAX_PCT),
    ):
        v = _override_value(override, keys_pct, keys_frac)
        if v is None:
            continue
        if not 0.0 <= v <= max_pct + _EPS:
            raise ValueError(f"{lever}: {v:g}% is outside the engineering bounds (0-{max_pct:g}%)")
        if v <= _EPS:
            approved.pop(lever, None)
        else:
            approved[lever] = v
    return approved


def _lever_records(
    proposed: dict[str, float], approved: dict[str, float], base_toll: float
) -> list[dict[str, Any]]:
    records = []
    for key in LEVERS:
        p, a = proposed.get(key), approved.get(key)
        # MODIFIED = any approved value that differs from the AI proposal (lowered, raised,
        # or added by the human); REJECTED = proposed by the AI but switched off.
        adjustment = None
        if p is None and a is None:
            decision = "NOT_PROPOSED"
        elif a is None:
            decision = "REJECTED"
        elif p is None:
            decision, adjustment = "MODIFIED", "ADDED"
        elif abs(a - p) > _EPS:
            decision, adjustment = "MODIFIED", ("RAISED" if a > p else "LOWERED")
        else:
            decision = "APPROVED"
        off_value = base_toll if key == "salik_toll" else 0.0
        records.append(
            {
                "lever": key,
                **_LEVER_META[key],
                "baseline": base_toll if key == "salik_toll" else 0.0,
                "proposed": round(p, 4) if p is not None else off_value,
                "approved": round(a, 4) if a is not None else off_value,  # rejected toll stays at baseline
                "decision": decision,
                "adjustment": adjustment,
            }
        )
    return records


def _policy_from_levers(proposed_policy: dict[str, Any], levers: dict[str, float], name: str) -> dict[str, Any]:
    """ProposedPolicy-shaped dict (ActuationPolicy fields) for a set of approved levers."""
    return {
        "name": name,
        "dynamic_toll_peak_aed": levers.get("salik_toll"),
        "metro_headway_cut_frac": round(levers.get("metro_headway", 0.0) / 100.0, 6),
        "cooling_load_shift_frac": round(levers.get("cooling_load_shift", 0.0) / 100.0, 6),
        "min_headway_min": proposed_policy.get("min_headway_min", 2.0),
    }


def resolve_hotl(
    thread_id: str,
    approved: bool,
    note: str = "",
    approved_policy: dict[str, Any] | None = None,
    graph=None,
) -> dict[str, Any]:
    """Record the UAE Pass decision (signed by ``uae_pass_human``) and resume.

    ``approved_policy`` optionally narrows the proposal to the levers the operator
    kept, e.g. ``{"salik_toll_aed": 6.0, "metro_headway_reduction_pct": 30,
    "cooling_load_shift_pct": 45}`` (Salik surge unchecked -> stays at the 6 AED
    baseline). Raises ``ValueError`` for an invalid override (nothing is recorded).
    """
    graph = graph or get_graph()
    config = _config(thread_id)
    snapshot = graph.get_state(config)
    if not snapshot.next:
        raise RuntimeError(f"Thread {thread_id!r} is not paused (status: {snapshot.values.get('status')})")
    if snapshot.values.get("status") != "AWAITING_HOTL_APPROVAL":
        raise RuntimeError("Thread is not awaiting HOTL approval")

    proposed_policy = dict(snapshot.values["proposed_policy"])
    base_toll = _baseline_toll(thread_id)
    proposed_levers = _proposed_levers(proposed_policy, base_toll)

    # validate BEFORE anything is signed or written
    if approved:
        approved_levers = _apply_override(proposed_levers, approved_policy, base_toll)
        if not approved_levers:
            raise ValueError("No interventions approved - use Reject Intervention instead")
    else:
        approved_levers = {}

    records = _lever_records(proposed_levers, approved_levers, base_toll)
    by_decision = lambda d: [r["lever"] for r in records if r["decision"] == d]  # noqa: E731
    fully_approved = approved and all(r["decision"] in ("APPROVED", "NOT_PROPOSED") for r in records)
    decision = "REJECTED" if not approved else "APPROVED" if fully_approved else "PARTIAL"
    approved_policy_dict = (
        _policy_from_levers(
            proposed_policy,
            approved_levers,
            proposed_policy["name"] if fully_approved else f"{proposed_policy['name']} (operator-approved)",
        )
        if approved
        else None
    )

    receipt = get_signer().sign_receipt(
        "uae_pass_human",
        "guardrail_agent",
        {
            "type": "hotl_decision",
            "decision": decision,
            "note": note,
            "policy": proposed_policy,  # what the agents proposed
            "approved_policy": approved_policy_dict,  # exactly what will be executed
            "levers": records,
            "approved_levers": by_decision("APPROVED"),
            "modified_levers": by_decision("MODIFIED"),
            "rejected_levers": by_decision("REJECTED"),
            "approved_count": len(by_decision("APPROVED")) + len(by_decision("MODIFIED")),
            "total_levers": len(set(proposed_levers) | set(approved_levers)),
            "added_levers": [r["lever"] for r in records if r["adjustment"] == "ADDED"],
            "engineering_bounds": engineering_bounds(base_toll),
        },
    )
    graph.update_state(
        config,
        {
            "hotl_approved": approved,
            "approved_policy": approved_policy_dict,
            "status": "RUNNING",
            "receipts": [receipt],
        },
        as_node="guardrail",
    )
    return graph.invoke(None, config)


def preview_hotl_policy(
    thread_id: str, override: dict[str, Any] | None, graph=None
) -> dict[str, Any]:
    """Quick what-if of the operator's slider values (nothing is executed or mutated).

    ``override`` uses the same format and validation as ``resolve_hotl`` (omitted keys keep
    the proposal; levers can only be lowered/switched off). Runs a 5-tick simulation on a
    deep copy of the thread's simulator.
    """
    graph = graph or get_graph()
    values = graph.get_state(_config(thread_id)).values
    if not values:
        raise KeyError(thread_id)
    if values.get("status") != "AWAITING_HOTL_APPROVAL":
        raise RuntimeError("Thread is not awaiting HOTL approval")

    proposed_policy = dict(values["proposed_policy"])
    sim = get_simulator(thread_id)
    base_toll = _baseline_toll(thread_id)
    levers = _apply_override(_proposed_levers(proposed_policy, base_toll), override, base_toll)

    if not levers:  # nothing selected: the crisis simply persists
        snap = sim.snapshot()
        zero_biz = {"peak_grid_penalties_avoided_aed": 0.0, "dynamic_toll_revenue_aed": 0.0, "total_aed": 0.0}
        zero_soc = {"co2_avoided_tonnes": 0.0, "commuter_minutes_saved": 0.0, "commuter_hours_saved": 0.0}
        return {
            "thread_id": thread_id,
            "projected_roi": {"business": zero_biz, "societal": zero_soc, "net_value_aed": 0.0,
                              "societal_value_aed": 0.0, "intervention_cost_aed": 0.0, "horizon_ticks": 5},
            "all_zones_green": False,
            "zone_colors": {z["zone_id"]: z["color"] for z in snap["zones"]},
            "zone_status": {z["zone_id"]: z["status"] for z in snap["zones"]},
            "active_count": 0,
            "active_levers": [],
        }

    policy = ActuationPolicy(**_policy_from_levers(proposed_policy, levers, "simulate-preview"))
    proj = project_policy(sim, policy)
    return {
        "thread_id": thread_id,
        "projected_roi": {
            "business": proj["business"],
            "societal": proj["societal"],
            "net_value_aed": proj["net_value_aed"],
            "societal_value_aed": proj["societal_value_aed"],
            "intervention_cost_aed": proj["intervention_cost_aed"],
            "horizon_ticks": proj["horizon_ticks"],
        },
        "all_zones_green": proj["all_zones_green"],
        "zone_colors": proj["final_zone_colors"],
        "zone_status": proj["final_zone_status"],
        "active_count": len(levers),
        "active_levers": [k for k in LEVERS if k in levers],
    }


def project_lever_options(thread_id: str, graph=None) -> dict[str, Any]:
    """Per-lever and per-combination what-if ROI for the pending HOTL decision.

    Lets the approval UI show each lever's Business vs Societal impact and the
    exact outcome of whichever subset the operator ticks. Every subset is simulated
    on a copy of the thread's simulator (nothing is executed).
    """
    graph = graph or get_graph()
    values = graph.get_state(_config(thread_id)).values
    if not values:
        raise KeyError(thread_id)
    if values.get("status") != "AWAITING_HOTL_APPROVAL":
        raise RuntimeError("Thread is not awaiting HOTL approval")

    proposed_policy = dict(values["proposed_policy"])
    sim = get_simulator(thread_id)
    base_toll = _baseline_toll(thread_id)
    levers = _proposed_levers(proposed_policy, base_toll)
    keys = [k for k in LEVERS if k in levers]

    subsets: dict[str, Any] = {}
    for r in range(1, len(keys) + 1):
        for combo in itertools.combinations(keys, r):
            pol = ActuationPolicy(
                name="preview:" + "+".join(combo),
                dynamic_toll_peak_aed=levers["salik_toll"] if "salik_toll" in combo else None,
                metro_headway_cut_frac=levers["metro_headway"] / 100.0 if "metro_headway" in combo else 0.0,
                cooling_load_shift_frac=levers["cooling_load_shift"] / 100.0 if "cooling_load_shift" in combo else 0.0,
                min_headway_min=proposed_policy.get("min_headway_min", 2.0),
            )
            proj = project_policy(sim, pol)
            subsets["+".join(combo)] = {
                "business": proj["business"],
                "societal": proj["societal"],
                "all_zones_green": proj["all_zones_green"],
                "final_zone_status": proj["final_zone_status"],
                "net_value_aed": proj["net_value_aed"],
            }

    limits = {
        "max_autonomous_toll_aed": AUTONOMOUS_TOLL_LIMIT_AED,
        "max_autonomous_cooling_shift_pct": AUTONOMOUS_COOLING_SHIFT_LIMIT * 100.0,
    }
    flagged = {
        "salik_toll": levers.get("salik_toll", 0.0) > AUTONOMOUS_TOLL_LIMIT_AED,
        "metro_headway": False,
        "cooling_load_shift": levers.get("cooling_load_shift", 0.0) > AUTONOMOUS_COOLING_SHIFT_LIMIT * 100.0,
    }
    return {
        "thread_id": thread_id,
        "baseline_toll_aed": base_toll,
        "limits": limits,
        "bounds": engineering_bounds(base_toll),
        "levers": [
            {
                "lever": k,
                **_LEVER_META[k],
                "baseline": base_toll if k == "salik_toll" else 0.0,
                "proposed": round(levers[k], 4),
                "flagged": flagged[k],
            }
            for k in keys
        ],
        "subsets": subsets,
    }
