"""Shared state for the four-agent LangGraph state machine.

Every agent node reads from / writes to ``UrbanAgentState``. All values are
plain JSON-compatible types so the state can be checkpointed (MemorySaver) and
so every signed A2A receipt stays verifiable after a checkpoint round-trip.
"""

import operator
import uuid
from typing import Annotated, Any, Literal, Optional, TypedDict

Status = Literal[
    "RUNNING",
    "AWAITING_HOTL_APPROVAL",
    "ACTUATED",  # policy executed but not every zone is back to green
    "RESOLVED",  # policy executed and all zones are green (#10B981)
    "REJECTED",  # human-on-the-loop (UAE Pass) refused the policy
    "NOMINAL",  # telemetry found no threshold breach; nothing to do
]


class ProposedPolicy(TypedDict):
    """Mirrors ``app.simulation.dubai_grid.ActuationPolicy`` field-for-field."""

    name: str
    dynamic_toll_peak_aed: Optional[float]  # dynamic Salik toll (None = disabled)
    metro_headway_cut_frac: float  # Metro headway reduction, 0..1
    cooling_load_shift_frac: float  # district-cooling load shift, 0..1
    min_headway_min: float  # physical signalling floor, minutes


class UrbanAgentState(TypedDict, total=False):
    thread_id: str
    scenario: str  # e.g. "marina_surge_heatwave"
    grid_snapshot: dict[str, Any]  # DubaiGridSimulator.snapshot()
    telemetry_alert: Optional[dict[str, Any]]
    forecast_report: Optional[dict[str, Any]]
    proposed_policy: Optional[ProposedPolicy]
    # Exact policy the human operator authorized (possibly a subset of the proposal).
    # When set, actuation executes this instead of ``proposed_policy``.
    approved_policy: Optional[ProposedPolicy]
    rationale: str
    projected_roi: Optional[dict[str, Any]]  # dual-ROI of the proposed policy
    requires_hotl: bool  # human-on-the-loop approval needed
    hotl_approved: bool
    status: Status
    # Reducer: nodes return only their *new* receipts; LangGraph appends them.
    receipts: Annotated[list[dict[str, Any]], operator.add]


def new_state(scenario: str, thread_id: Optional[str] = None) -> UrbanAgentState:
    """Initial state for a fresh incident."""
    return UrbanAgentState(
        thread_id=thread_id or f"incident-{uuid.uuid4().hex[:12]}",
        scenario=scenario,
        grid_snapshot={},
        telemetry_alert=None,
        forecast_report=None,
        proposed_policy=None,
        approved_policy=None,
        rationale="",
        projected_roi=None,
        requires_hotl=False,
        hotl_approved=False,
        status="RUNNING",
        receipts=[],
    )
