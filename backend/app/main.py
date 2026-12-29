"""FastAPI backend for the Dubai Urban Command Center.

Run from ``backend/``::

    uvicorn app.main:app --reload --port 8000

REST endpoints drive the LangGraph incident workflow; every state change is also
pushed as a JSON event over Server-Sent Events (``GET /api/stream``):

    init, incident_update, hotl_required, actuation_tick, resolved, reset
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from app.agents.graph import (
    get_graph,
    preview_hotl_policy,
    project_lever_options,
    resolve_hotl,
    run_incident,
)
from app.agents.nodes import drop_simulator, get_simulator
from app.crypto.signer import get_signer, verify_receipt
from app.simulation.ambient import AmbientTwin
from app.simulation.dubai_grid import SCENARIOS

BASELINE_KEY = "baseline"  # simulator-registry key for the no-incident nominal view
TICK_DELAY_S = float(os.getenv("TICK_DELAY_S", "0.8"))  # pacing of streamed recovery ticks
AMBIENT_INTERVAL_S = float(os.getenv("AMBIENT_INTERVAL_S", "2.5"))  # NOMINAL-state telemetry heartbeat


# ------------------------------------------------------------------ SSE hub
class EventHub:
    """Fan-out of JSON events to every connected SSE client."""

    def __init__(self) -> None:
        self._clients: set[asyncio.Queue] = set()
        self._seq = 0

    @property
    def client_count(self) -> int:
        return len(self._clients)

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=512)
        self._clients.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._clients.discard(q)

    def make_message(self, event: str, payload: dict[str, Any]) -> dict[str, str]:
        self._seq += 1
        body = {
            "type": event,
            "seq": self._seq,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            **payload,
        }
        return {"event": event, "id": str(self._seq), "data": json.dumps(body, default=str)}

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        msg = self.make_message(event, payload)
        for q in list(self._clients):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:  # slow client: drop its oldest event
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass


hub = EventHub()


class Runtime:
    """Process-wide incident bookkeeping."""

    def __init__(self) -> None:
        self.latest_thread_id: str | None = None
        self.threads: list[str] = []  # every incident thread created since last reset
        self.replays: set[asyncio.Task] = set()
        self.options_cache: dict[str, dict[str, Any]] = {}  # thread_id -> per-lever previews
        self.preview_cache: dict[tuple, dict[str, Any]] = {}  # (thread, slider values) -> preview


rt = Runtime()
ambient = AmbientTwin()


async def _ambient_loop() -> None:
    """Live-twin heartbeat: while status is NOMINAL, push a tiny bounded telemetry jitter.

    One shared loop (not one per SSE client) keeps every browser tab showing the same numbers.
    It is idle whenever an incident exists, so it can never interfere with a crisis run.
    """
    while True:
        await asyncio.sleep(AMBIENT_INTERVAL_S)
        try:
            if rt.latest_thread_id is not None or hub.client_count == 0:
                continue  # incident in flight (or resolved/rejected) -> stay quiet
            if not ambient.ready:
                ambient.rebase(get_simulator(BASELINE_KEY).snapshot()["zones"])
            hub.publish(
                "ambient_pulse",
                {"status": "NOMINAL", "interval_s": AMBIENT_INTERVAL_S, **ambient.pulse()},
            )
        except Exception:  # noqa: BLE001 - a cosmetic heartbeat must never take the app down
            continue


# ------------------------------------------------------------------ helpers
def _config(thread_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id}}


def _thread_values(thread_id: str) -> dict[str, Any]:
    snap = get_graph().get_state(_config(thread_id))
    return dict(snap.values) if snap and snap.values else {}


def _baseline_view() -> dict[str, Any]:
    sim = get_simulator(BASELINE_KEY)  # nominal 17:00 baseline, no crisis
    snap = sim.snapshot()
    if not ambient.ready:
        ambient.rebase(snap["zones"])
    snap["zones"] = ambient.overlay(snap["zones"])  # display-only wobble; the simulator is untouched
    return {
        "thread_id": None,
        "scenario": None,
        "status": "NOMINAL",
        "requires_hotl": False,
        "hotl_approved": False,
        "awaiting_hotl": False,
        "grid_snapshot": snap,
        "zones": snap["zones"],
        "roi": snap["roi"],
        "projected_roi": None,
        "telemetry_alert": None,
        "forecast_report": None,
        "proposed_policy": None,
        "approved_policy": None,
        "rationale": "",
        "receipts": [],
    }


def state_view(thread_id: str | None, values: dict[str, Any] | None = None) -> dict[str, Any]:
    """Frontend-friendly view of a thread's state (or the nominal baseline)."""
    if thread_id is None:
        return _baseline_view()
    values = values if values is not None else _thread_values(thread_id)
    if not values:
        raise HTTPException(404, f"Unknown thread_id {thread_id!r}")
    snap = values.get("grid_snapshot") or {}
    return {
        "thread_id": thread_id,
        "scenario": values.get("scenario"),
        "status": values.get("status"),
        "requires_hotl": values.get("requires_hotl", False),
        "hotl_approved": values.get("hotl_approved", False),
        "awaiting_hotl": values.get("status") == "AWAITING_HOTL_APPROVAL",
        "grid_snapshot": snap,
        "zones": snap.get("zones", []),
        "roi": snap.get("roi"),
        "projected_roi": values.get("projected_roi"),
        "telemetry_alert": values.get("telemetry_alert"),
        "forecast_report": values.get("forecast_report"),
        "proposed_policy": values.get("proposed_policy"),
        "approved_policy": values.get("approved_policy"),
        "rationale": values.get("rationale", ""),
        "receipts": values.get("receipts", []),
    }


def _receipt_type(r: dict[str, Any]) -> str | None:
    return (r.get("payload") or {}).get("type")


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    rt.replays.add(task)
    task.add_done_callback(rt.replays.discard)


async def _replay_actuation(thread_id: str, final_view: dict[str, Any], new_receipts: list) -> None:
    """Stream the recorded actuation ticks (red -> amber -> green), then `resolved`."""
    try:
        sim = get_simulator(thread_id)
        steps = [h for h in sim.history if h["phase"] in ("actuating", "stabilized")]
        for i, step in enumerate(steps):
            hub.publish(
                "actuation_tick",
                {
                    "thread_id": thread_id,
                    "step": i,
                    "total_steps": len(steps) - 1,
                    "tick": step["tick"],
                    "phase": step["phase"],
                    "progress": step["actuation_progress"],
                    "grid_snapshot": step,
                    "zones": step["zones"],
                    "colors": {z["zone_id"]: z["color"] for z in step["zones"]},
                    "roi": step["roi"],
                },
            )
            if i < len(steps) - 1:
                await asyncio.sleep(TICK_DELAY_S)
    finally:  # always deliver the terminal state, even if replay is interrupted by an error
        hub.publish(
            "resolved",
            {
                "thread_id": thread_id,
                "status": final_view["status"],
                "state": final_view,
                "new_receipts": new_receipts,
            },
        )


def _publish_hotl_required(thread_id: str, view: dict[str, Any]) -> None:
    escalation = next(
        (r for r in reversed(view["receipts"]) if _receipt_type(r) == "hotl_escalation"), None
    )
    hub.publish(
        "hotl_required",
        {
            "thread_id": thread_id,
            "policy": view["proposed_policy"],
            "violations": (escalation or {}).get("payload", {}).get("violations", []),
            "rationale": view["rationale"],
            "projected_roi": view["projected_roi"],
            "receipt": escalation,
            "state": view,
        },
    )


# ---------------------------------------------------------------------- app
@asynccontextmanager
async def lifespan(_: FastAPI):
    get_simulator(BASELINE_KEY)  # warm the nominal baseline
    heartbeat = asyncio.create_task(_ambient_loop())
    yield
    heartbeat.cancel()
    for t in list(rt.replays):
        t.cancel()


app = FastAPI(title="Dubai Urban Command Center API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", *filter(None, os.getenv("EXTRA_CORS_ORIGINS", "").split(","))],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class SimulatePreviewRequest(BaseModel):
    """Slider values (AED / percent). Omitted fields keep the AI-proposed value."""

    salik_toll_aed: float | None = None  # <= baseline toll (6 AED) means the surge is off
    metro_headway_reduction_pct: float | None = None  # 0 = off
    cooling_load_shift_pct: float | None = None  # 0 = off


class ApprovalRequest(BaseModel):
    approved: bool
    note: str = ""
    # Granular HOTL: the exact policy the operator authorizes (a subset of the
    # proposal), e.g. {"salik_toll_aed": 6.0, "metro_headway_reduction_pct": 30,
    # "cooling_load_shift_pct": 45}. Omitted keys keep the proposed value.
    approved_policy: dict[str, float | None] | None = None


# ------------------------------------------------------------ health / keys
@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mock_llm": os.getenv("MOCK_LLM", "false").strip().lower() in ("1", "true", "yes", "on"),
        "active_thread_id": rt.latest_thread_id,
        "sse_clients": hub.client_count,
        "scenarios": sorted(SCENARIOS),
    }


@app.get("/api/keys")
async def keys() -> dict[str, Any]:
    signer = get_signer()
    return {"algorithm": "Ed25519", "encoding": "base64 (raw 32-byte public key)",
            "public_keys": signer.public_keys()}


# -------------------------------------------------------------------- state
@app.get("/api/state")
@app.get("/api/state/{thread_id}")
async def get_state(thread_id: str | None = None) -> dict[str, Any]:
    """State of ``thread_id`` (or the latest incident; nominal baseline if none)."""
    if thread_id in (None, "latest"):
        thread_id = rt.latest_thread_id
    return state_view(thread_id)


# ------------------------------------------------------------------ incidents
@app.post("/api/crisis/{scenario_name}")
async def start_crisis(scenario_name: str) -> dict[str, Any]:
    if scenario_name not in SCENARIOS:
        raise HTTPException(404, f"Unknown scenario {scenario_name!r}. Available: {sorted(SCENARIOS)}")

    values = await run_in_threadpool(run_incident, scenario_name)  # blocking (LLM/what-if sims)
    thread_id = values["thread_id"]
    rt.latest_thread_id = thread_id
    rt.threads.append(thread_id)
    view = state_view(thread_id, dict(values))

    hub.publish(
        "incident_update",
        {
            "thread_id": thread_id,
            "scenario": scenario_name,
            "status": view["status"],
            "grid_snapshot": view["grid_snapshot"],
            "zones": view["zones"],
            "telemetry_alert": view["telemetry_alert"],
            "forecast_report": view["forecast_report"],
            "proposed_policy": view["proposed_policy"],
            "rationale": view["rationale"],
            "projected_roi": view["projected_roi"],
            "new_receipts": view["receipts"],
            "receipts": view["receipts"],
        },
    )
    if view["awaiting_hotl"]:
        _publish_hotl_required(thread_id, view)
    elif view["status"] in ("RESOLVED", "ACTUATED"):  # within autonomous limits
        _spawn(_replay_actuation(thread_id, view, []))
    return {"thread_id": thread_id, "state": view}


@app.post("/api/approve/{thread_id}")
async def approve(thread_id: str, body: ApprovalRequest) -> dict[str, Any]:
    before = _thread_values(thread_id)
    if not before:
        raise HTTPException(404, f"Unknown thread_id {thread_id!r}")
    if before.get("status") != "AWAITING_HOTL_APPROVAL":
        raise HTTPException(409, f"Thread is not awaiting approval (status: {before.get('status')})")

    try:
        values = await run_in_threadpool(
            resolve_hotl, thread_id, body.approved, body.note, body.approved_policy
        )
    except ValueError as exc:  # invalid override: nothing was signed or executed
        raise HTTPException(422, str(exc)) from exc
    view = state_view(thread_id, dict(values))
    new = view["receipts"][len(before.get("receipts", [])):]
    human = [r for r in new if _receipt_type(r) == "hotl_decision"]
    rest = [r for r in new if _receipt_type(r) != "hotl_decision"]
    human_payload = (human[0].get("payload") if human else None) or {}
    rt.options_cache.pop(thread_id, None)

    # 1) the human decision lands immediately, signed by uae_pass_human
    hub.publish(
        "incident_update",
        {
            "thread_id": thread_id,
            "status": "RUNNING" if body.approved else "REJECTED",
            "decision": human_payload.get("decision", "APPROVED" if body.approved else "REJECTED"),
            "approved_levers": human_payload.get("approved_levers", []),
            "modified_levers": human_payload.get("modified_levers", []),
            "rejected_levers": human_payload.get("rejected_levers", []),
            "approved_count": human_payload.get("approved_count"),
            "total_levers": human_payload.get("total_levers"),
            "approved_policy": human_payload.get("approved_policy"),
            "note": body.note,
            "new_receipts": human,
            "receipts": view["receipts"][: len(before.get("receipts", [])) + len(human)],
        },
    )
    # 2) zone-color recovery ticks, then the terminal `resolved` event (also for REJECTED)
    if body.approved:
        _spawn(_replay_actuation(thread_id, view, rest))
    else:
        hub.publish(
            "resolved",
            {"thread_id": thread_id, "status": view["status"], "state": view, "new_receipts": rest},
        )
    return {"thread_id": thread_id, "state": view}


@app.get("/api/policy-options/{thread_id}")
async def policy_options(thread_id: str) -> dict[str, Any]:
    """Per-lever and per-combination what-if ROI for the pending approval (cached)."""
    values = _thread_values(thread_id)
    if not values:
        raise HTTPException(404, f"Unknown thread_id {thread_id!r}")
    if values.get("status") != "AWAITING_HOTL_APPROVAL":
        raise HTTPException(409, f"Thread is not awaiting approval (status: {values.get('status')})")
    if thread_id not in rt.options_cache:
        rt.options_cache[thread_id] = await run_in_threadpool(project_lever_options, thread_id)
    return rt.options_cache[thread_id]


@app.post("/api/simulate-preview/{thread_id}")
async def simulate_preview(thread_id: str, body: SimulatePreviewRequest) -> dict[str, Any]:
    """Fast what-if for the approval sliders: 5 ticks on a *copy* of the thread's simulator.

    Same keys/validation as ``approved_policy`` on ``/api/approve`` (a lever can be raised,
    lowered or switched off anywhere inside the engineering bounds). The live state is never mutated.
    """
    values = _thread_values(thread_id)
    if not values:
        raise HTTPException(404, f"Unknown thread_id {thread_id!r}")
    if values.get("status") != "AWAITING_HOTL_APPROVAL":
        raise HTTPException(409, f"Thread is not awaiting approval (status: {values.get('status')})")

    override = body.model_dump(exclude_unset=True)  # explicit null toll = "surge off"
    cache_key = (thread_id, tuple(sorted((k, None if v is None else round(float(v), 3)) for k, v in override.items())))
    cached = rt.preview_cache.get(cache_key)
    if cached is not None:
        return {**cached, "cached": True}

    t0 = time.perf_counter()
    try:
        result = await run_in_threadpool(preview_hotl_policy, thread_id, override)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    result["computed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    if len(rt.preview_cache) > 512:
        rt.preview_cache.clear()
    rt.preview_cache[cache_key] = result
    return {**result, "cached": False}


@app.post("/api/reset")
async def reset() -> dict[str, Any]:
    for t in list(rt.replays):
        t.cancel()
    rt.replays.clear()
    checkpointer = getattr(get_graph(), "checkpointer", None)
    for tid in rt.threads:
        drop_simulator(tid)
        try:
            checkpointer.delete_thread(tid)
        except Exception:  # best effort; checkpointer may not support deletion
            pass
    rt.threads.clear()
    rt.options_cache.clear()
    rt.preview_cache.clear()
    rt.latest_thread_id = None
    drop_simulator(BASELINE_KEY)

    view = state_view(None)  # recreates a fresh nominal 17:00 baseline
    hub.publish("reset", {"state": view, "grid_snapshot": view["grid_snapshot"], "zones": view["zones"]})
    return {"status": "reset", "state": view}


# -------------------------------------------------------------------- audit
@app.post("/api/verify-all")
async def verify_all(thread_id: str | None = Query(None)) -> dict[str, Any]:
    """Verify every receipt of ``thread_id`` (default: the active thread)."""
    thread_id = thread_id or rt.latest_thread_id
    receipts = _thread_values(thread_id).get("receipts", []) if thread_id else []
    results = []
    for i, r in enumerate(receipts):
        res = verify_receipt(r)
        results.append(
            {
                "index": i,
                "id": r.get("id"),
                "type": _receipt_type(r),
                **res,
            }
        )
    verified = sum(1 for r in results if r["verified"])
    return {
        "thread_id": thread_id,
        "total": len(results),
        "verified_count": verified,
        "all_valid": bool(results) and verified == len(results),
        "results": results,
    }


# ---------------------------------------------------------------------- SSE
@app.get("/api/stream")
async def stream(request: Request) -> EventSourceResponse:
    queue = hub.subscribe()

    async def events():
        try:
            yield hub.make_message("init", {"state": state_view(rt.latest_thread_id)})
            while True:
                if await request.is_disconnected():
                    break
                try:
                    yield await asyncio.wait_for(queue.get(), timeout=10)
                except asyncio.TimeoutError:
                    continue  # re-check for disconnect; sse_starlette sends keep-alive pings
        finally:
            hub.unsubscribe(queue)

    return EventSourceResponse(events(), ping=15)
