"use client";

import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { api } from "@/lib/api";
import {
  SSE_EVENT_NAMES,
  type ActuationTickEvent,
  type AmbientPulseEvent,
  type ApprovedPolicyOverride,
  type HotlRequiredEvent,
  type IncidentUpdateEvent,
  type InitEvent,
  type ResetEvent,
  type ResolvedEvent,
  type SseEventName,
  type StateView,
  type VerifyAllResponse,
  type VerifyResultItem,
} from "@/lib/types";

export const EMPTY_VIEW: StateView = {
  thread_id: null,
  scenario: null,
  status: "NOMINAL",
  requires_hotl: false,
  hotl_approved: false,
  awaiting_hotl: false,
  grid_snapshot: {},
  zones: [],
  roi: null,
  projected_roi: null,
  telemetry_alert: null,
  forecast_report: null,
  proposed_policy: null,
  rationale: "",
  receipts: [],
};

type SseMessage =
  | { name: "init"; data: InitEvent }
  | { name: "ambient_pulse"; data: AmbientPulseEvent }
  | { name: "incident_update"; data: IncidentUpdateEvent }
  | { name: "hotl_required"; data: HotlRequiredEvent }
  | { name: "actuation_tick"; data: ActuationTickEvent }
  | { name: "resolved"; data: ResolvedEvent }
  | { name: "reset"; data: ResetEvent };

interface CCState {
  view: StateView;
  connected: boolean;
  /** true once the first authoritative state (init event or fetch) arrived */
  synced: boolean;
  hotl: HotlRequiredEvent | null;
  /** progress of the streamed recovery ticks, null when not actuating */
  tick: { step: number; total: number } | null;
  lastEvent: SseEventName | null;
  /** latest NOMINAL-state heartbeat (seq changes on every pulse); null until the first one */
  ambient: { seq: number; intervalS: number } | null;
}

type Action =
  | { type: "sse"; msg: SseMessage }
  | { type: "connected"; value: boolean }
  | { type: "fetched"; view: StateView }
  | { type: "force_view"; view: StateView };

const initialState: CCState = {
  view: EMPTY_VIEW,
  connected: false,
  synced: false,
  hotl: null,
  tick: null,
  lastEvent: null,
  ambient: null,
};

function reducer(s: CCState, a: Action): CCState {
  switch (a.type) {
    case "connected":
      return { ...s, connected: a.value };
    case "fetched":
      // the SSE `init` event is authoritative; only use the fetch if it came first
      return s.synced ? s : { ...s, view: a.view, synced: true };
    case "force_view":
      return { ...s, view: a.view, synced: true };
    case "sse":
      break;
  }

  const m = a.msg;
  switch (m.name) {
    case "init":
      return { ...s, view: m.data.state, synced: true, lastEvent: "init" };

    case "ambient_pulse": {
      // purely cosmetic: ignore a late pulse that raced with the start of an incident
      if (s.view.status !== "NOMINAL" || s.view.thread_id) return s;
      const byId = new Map(m.data.zones.map((z) => [z.zone_id, z]));
      const zones = s.view.zones.map((z) => {
        const p = byId.get(z.zone_id);
        return p
          ? { ...z, dewa_load_pct: p.dewa_load_pct, salik_congestion_pct: p.salik_congestion_pct, ambient_temp_c: p.ambient_temp_c }
          : z;
      });
      return { ...s, view: { ...s.view, zones }, ambient: { seq: m.data.seq, intervalS: m.data.interval_s } };
    }

    case "incident_update": {
      const d = m.data;
      const status = d.status ?? s.view.status;
      const view: StateView = {
        ...s.view,
        thread_id: d.thread_id ?? s.view.thread_id,
        scenario: d.scenario ?? s.view.scenario,
        status,
        awaiting_hotl: status === "AWAITING_HOTL_APPROVAL",
        grid_snapshot: d.grid_snapshot ?? s.view.grid_snapshot,
        zones: d.zones ?? s.view.zones,
        roi: d.grid_snapshot?.roi ?? s.view.roi,
        telemetry_alert: d.telemetry_alert ?? s.view.telemetry_alert,
        forecast_report: d.forecast_report ?? s.view.forecast_report,
        proposed_policy: d.proposed_policy ?? s.view.proposed_policy,
        rationale: d.rationale ?? s.view.rationale,
        projected_roi: d.projected_roi ?? s.view.projected_roi,
        receipts: d.receipts ?? s.view.receipts,
      };
      // a brand-new incident (new thread) clears the previous HOTL request
      const newThread = d.thread_id !== s.view.thread_id;
      return {
        ...s,
        view,
        hotl: newThread ? null : s.hotl,
        tick: newThread ? null : s.tick,
        lastEvent: "incident_update",
      };
    }

    case "hotl_required":
      return {
        ...s,
        view: m.data.state,
        hotl: m.data,
        tick: null,
        lastEvent: "hotl_required",
      };

    case "actuation_tick": {
      const d = m.data;
      return {
        ...s,
        view: {
          ...s.view,
          thread_id: d.thread_id,
          grid_snapshot: d.grid_snapshot,
          zones: d.zones,
          roi: d.roi,
          awaiting_hotl: false,
        },
        tick: { step: d.step, total: d.total_steps },
        lastEvent: "actuation_tick",
      };
    }

    case "resolved":
      return { ...s, view: m.data.state, tick: null, lastEvent: "resolved" };

    case "reset":
      return { ...s, view: m.data.state, hotl: null, tick: null, synced: true, lastEvent: "reset" };
  }
}

export type Busy = "crisis" | "verify" | "reset" | "approve" | null;

export function useCommandCenter() {
  const [state, dispatch] = useReducer(reducer, initialState);
  const [verification, setVerification] = useState<Record<string, VerifyResultItem>>({});
  const [busy, setBusy] = useState<Busy>(null);
  const [error, setError] = useState<string | null>(null);
  const connectedRef = useRef(false);

  useEffect(() => {
    connectedRef.current = state.connected;
  }, [state.connected]);

  // 1) initial state fetch
  useEffect(() => {
    let cancelled = false;
    api
      .getLatestState()
      .then((view) => {
        if (!cancelled) dispatch({ type: "fetched", view });
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(`Backend unreachable: ${e instanceof Error ? e.message : String(e)}`);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // 2) live SSE stream (EventSource auto-reconnects; backend re-sends `init`)
  useEffect(() => {
    const es = new EventSource(api.streamUrl);
    es.onopen = () => dispatch({ type: "connected", value: true });
    es.onerror = () => dispatch({ type: "connected", value: false });
    for (const name of SSE_EVENT_NAMES) {
      es.addEventListener(name, (ev) => {
        try {
          const data = JSON.parse((ev as MessageEvent<string>).data);
          dispatch({ type: "sse", msg: { name, data } as SseMessage });
        } catch {
          /* ignore malformed event */
        }
      });
    }
    return () => es.close();
  }, []);

  // 3) real Ed25519 verification of every receipt as it arrives
  const threadId = state.view.thread_id;
  const receiptCount = state.view.receipts.length;
  useEffect(() => {
    if (!threadId || receiptCount === 0) return;
    let cancelled = false;
    api
      .verifyAll(threadId)
      .then((r) => {
        if (cancelled) return;
        setVerification((prev) => ({ ...prev, ...Object.fromEntries(r.results.map((x) => [x.id, x])) }));
      })
      .catch(() => {
        /* badge stays in "verifying" state; the audit button reports errors */
      });
    return () => {
      cancelled = true;
    };
  }, [threadId, receiptCount]);

  const run = useCallback(async <T,>(kind: Exclude<Busy, null>, fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(kind);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return undefined;
    } finally {
      setBusy(null);
    }
  }, []);

  const triggerCrisis = useCallback(
    (scenario = "marina_surge_heatwave") =>
      run("crisis", async () => {
        const r = await api.triggerCrisis(scenario);
        // with SSE connected the events drive the UI (so animations aren't spoiled)
        if (!connectedRef.current) dispatch({ type: "force_view", view: r.state });
      }),
    [run],
  );

  const approve = useCallback(
    (approved: boolean, note: string, approvedPolicy?: ApprovedPolicyOverride | null) =>
      run("approve", async () => {
        if (!threadId) throw new Error("No active incident");
        const r = await api.approve(threadId, approved, note, approvedPolicy);
        if (!connectedRef.current) dispatch({ type: "force_view", view: r.state });
      }),
    [run, threadId],
  );

  const reset = useCallback(
    () =>
      run("reset", async () => {
        const r = await api.reset();
        setVerification({});
        if (!connectedRef.current) dispatch({ type: "force_view", view: r.state });
      }),
    [run],
  );

  const verifyAll = useCallback(
    (): Promise<VerifyAllResponse | undefined> =>
      run("verify", async () => {
        const r = await api.verifyAll(threadId);
        setVerification((prev) => ({ ...prev, ...Object.fromEntries(r.results.map((x) => [x.id, x])) }));
        return r;
      }),
    [run, threadId],
  );

  return {
    ...state,
    verification,
    busy,
    error,
    clearError: () => setError(null),
    triggerCrisis,
    approve,
    reset,
    verifyAll,
  };
}
