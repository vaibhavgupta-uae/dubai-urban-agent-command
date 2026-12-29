// Types mirroring the FastAPI backend payloads (backend/app/main.py).

export type IncidentStatus =
  | "NOMINAL"
  | "RUNNING"
  | "AWAITING_HOTL_APPROVAL"
  | "ACTUATED"
  | "RESOLVED"
  | "REJECTED";

export type ZoneStatus = "green" | "amber" | "red";

export interface Zone {
  zone_id: string;
  name: string;
  lat: number;
  lon: number;
  dewa_load_pct: number;
  salik_congestion_pct: number;
  metro_headway_min: number;
  ambient_temp_c: number;
  salik_toll_aed: number;
  stress: number;
  status: ZoneStatus;
  /** Exact hex streamed from the backend (#EF4444 -> ... -> #10B981). */
  color: string;
}

export interface BusinessRoi {
  peak_grid_penalties_avoided_aed: number;
  dynamic_toll_revenue_aed: number;
  total_aed: number;
}

export interface SocietalRoi {
  co2_avoided_tonnes: number;
  co2_from_traffic_tonnes?: number;
  co2_from_grid_tonnes?: number;
  commuter_minutes_saved: number;
  commuter_hours_saved?: number;
}

export interface RoiSummary {
  business: BusinessRoi;
  societal: SocietalRoi;
  last_tick?: unknown;
  by_zone?: unknown;
}

export interface GridSnapshot {
  tick: number;
  sim_time: string;
  phase: string;
  scenario: string | null;
  policy: unknown;
  actuation_progress: number;
  zones: Zone[];
  roi: RoiSummary;
}

export interface ProposedPolicy {
  name: string;
  dynamic_toll_peak_aed: number | null;
  metro_headway_cut_frac: number;
  cooling_load_shift_frac: number;
  min_headway_min: number;
}

export interface ProjectedRoi {
  horizon_ticks: number;
  all_zones_green: boolean;
  final_zone_status: Record<string, ZoneStatus>;
  business: BusinessRoi;
  societal: SocietalRoi;
  societal_value_aed: number;
  intervention_cost_aed: number;
  net_value_aed: number;
}

// ---- granular human-on-the-loop approval ---------------------------------
export type LeverKey = "salik_toll" | "metro_headway" | "cooling_load_shift";

/** Body field `approved_policy` of POST /api/approve/{thread_id}. Omitted keys keep the proposal. */
export interface ApprovedPolicyOverride {
  /** AED. A value at/below the baseline toll means the surge is rejected. */
  salik_toll_aed?: number | null;
  /** 0-100; 0 rejects the lever. */
  metro_headway_reduction_pct?: number;
  /** 0-100; 0 rejects the lever. */
  cooling_load_shift_pct?: number;
}

/** POST /api/simulate-preview/{thread_id}: same body as `approved_policy`; nothing is executed. */
export interface SimulatePreviewResponse {
  thread_id: string;
  projected_roi: {
    business: BusinessRoi;
    societal: SocietalRoi;
    net_value_aed: number;
    societal_value_aed: number;
    intervention_cost_aed: number;
    horizon_ticks: number;
  };
  all_zones_green: boolean;
  /** hex color each zone settles at after the 5-tick simulation */
  zone_colors: Record<string, string>;
  zone_status: Record<string, ZoneStatus>;
  active_count: number;
  active_levers: LeverKey[];
  cached?: boolean;
  computed_ms?: number;
}

export interface LeverOption {
  lever: LeverKey;
  label: string;
  unit: string;
  baseline: number;
  proposed: number;
  flagged: boolean;
}

export interface SubsetProjection {
  business: BusinessRoi;
  societal: SocietalRoi;
  all_zones_green: boolean;
  final_zone_status: Record<string, ZoneStatus>;
  net_value_aed: number;
}

/** GET /api/policy-options/{thread_id}: what-if ROI for every combination of levers. */
export interface PolicyOptions {
  thread_id: string;
  baseline_toll_aed: number;
  limits: { max_autonomous_toll_aed: number; max_autonomous_cooling_shift_pct: number };
  /** engineering envelope of each slider (AED, %, %): the human may move anywhere inside it */
  bounds?: Record<LeverKey, { min: number; max: number }>;
  levers: LeverOption[];
  /** keyed by "+"-joined lever keys in canonical order, e.g. "salik_toll+cooling_load_shift" */
  subsets: Record<string, SubsetProjection>;
}

export interface A2AReceipt {
  "@context": unknown;
  "@type": string;
  id: string;
  sender: string;
  receiver: string;
  timestamp: string;
  payload: Record<string, unknown> & { type?: string };
  payloadHash: { algorithm: string; value: string };
  proof: {
    type: string;
    created: string;
    verificationMethod: string;
    proofPurpose: string;
    proofValue: string;
  };
}

export interface StateView {
  thread_id: string | null;
  scenario: string | null;
  status: IncidentStatus;
  requires_hotl: boolean;
  hotl_approved: boolean;
  awaiting_hotl: boolean;
  grid_snapshot: GridSnapshot | Record<string, never>;
  zones: Zone[];
  roi: RoiSummary | null;
  projected_roi: ProjectedRoi | null;
  telemetry_alert: Record<string, unknown> | null;
  forecast_report: Record<string, unknown> | null;
  proposed_policy: ProposedPolicy | null;
  /** exactly what the human authorized (set after approval) */
  approved_policy?: ProposedPolicy | null;
  rationale: string;
  receipts: A2AReceipt[];
}

export interface VerifyResultItem {
  index: number;
  id: string;
  type: string | null;
  verified: boolean;
  badge: "Verified" | "Invalid";
  reason: string;
  sender: string | null;
  receiver: string | null;
  timestamp: string | null;
}

export interface VerifyAllResponse {
  thread_id: string | null;
  total: number;
  verified_count: number;
  all_valid: boolean;
  results: VerifyResultItem[];
}

export interface KeysResponse {
  algorithm: string;
  encoding: string;
  public_keys: Record<string, string>;
}

// ---- SSE payloads -------------------------------------------------------
export interface SseBase {
  type: string;
  seq: number;
  timestamp: string;
}

export interface InitEvent extends SseBase {
  state: StateView;
}

export interface IncidentUpdateEvent extends SseBase {
  thread_id: string;
  scenario?: string;
  status?: IncidentStatus;
  decision?: "APPROVED" | "PARTIAL" | "REJECTED";
  approved_levers?: LeverKey[];
  modified_levers?: LeverKey[];
  rejected_levers?: LeverKey[];
  approved_count?: number | null;
  total_levers?: number | null;
  approved_policy?: ProposedPolicy | null;
  note?: string;
  grid_snapshot?: GridSnapshot;
  zones?: Zone[];
  telemetry_alert?: Record<string, unknown> | null;
  forecast_report?: Record<string, unknown> | null;
  proposed_policy?: ProposedPolicy | null;
  rationale?: string;
  projected_roi?: ProjectedRoi | null;
  new_receipts: A2AReceipt[];
  receipts: A2AReceipt[];
}

export interface HotlRequiredEvent extends SseBase {
  thread_id: string;
  policy: ProposedPolicy;
  violations: string[];
  rationale: string;
  projected_roi: ProjectedRoi | null;
  receipt: A2AReceipt | null;
  state: StateView;
}

export interface ActuationTickEvent extends SseBase {
  thread_id: string;
  step: number;
  total_steps: number;
  tick: number;
  phase: string;
  progress: number;
  grid_snapshot: GridSnapshot;
  zones: Zone[];
  colors: Record<string, string>;
  roi: RoiSummary;
}

export interface ResolvedEvent extends SseBase {
  thread_id: string;
  status: IncidentStatus;
  state: StateView;
  new_receipts: A2AReceipt[];
}

export interface ResetEvent extends SseBase {
  state: StateView;
}

/** Cosmetic NOMINAL-state heartbeat: tiny bounded jitter around the baseline telemetry. */
export interface AmbientPulseEvent extends SseBase {
  status: "NOMINAL";
  interval_s: number;
  zones: Pick<Zone, "zone_id" | "dewa_load_pct" | "salik_congestion_pct" | "ambient_temp_c">[];
  peak_dewa_load_pct: number;
  peak_zone_id: string;
}

export const SSE_EVENT_NAMES = [
  "init",
  "ambient_pulse",
  "incident_update",
  "hotl_required",
  "actuation_tick",
  "resolved",
  "reset",
] as const;
export type SseEventName = (typeof SSE_EVENT_NAMES)[number];
