"use client";

import { useEffect, useMemo, useState } from "react";
import { BadgeCheck, Loader2, ShieldAlert, ShieldCheck, SlidersHorizontal, X } from "lucide-react";
import { api } from "@/lib/api";
import type {
  A2AReceipt,
  ApprovedPolicyOverride,
  BusinessRoi,
  HotlRequiredEvent,
  LeverKey,
  PolicyOptions,
  ProjectedRoi,
  ProposedPolicy,
  SimulatePreviewResponse,
  SocietalRoi,
  SubsetProjection,
  ZoneStatus,
} from "@/lib/types";

interface Props {
  open: boolean;
  threadId: string | null;
  policy: ProposedPolicy | null;
  rationale: string;
  projectedRoi: ProjectedRoi | null;
  receipts: A2AReceipt[];
  hotl: HotlRequiredEvent | null;
  busy: boolean;
  /** `approvedPolicy` is the exact slider values; null only when all levers match the AI proposal. */
  onApprove: (note: string, approvedPolicy: ApprovedPolicyOverride | null) => void;
  onReject: (note: string) => void;
  onLater: () => void;
}

const FALLBACK_BASE_TOLL = 6;
const FALLBACK_LIMITS = { toll: 8, cooling: 25 };
const FALLBACK_MAX = { toll: 12, metro: 40, cooling: 45 };
const PREVIEW_DEBOUNCE_MS = 150;
const EPS = 1e-6;

const fmt = (n: number, d = 0) => n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const signed = (n: number) => `${n < 0 ? "−" : "+"}AED ${fmt(Math.abs(n))}`;
const trim = (n: number) => String(+n.toFixed(1));
const humanize = (id: string) => id.split("_").map((w) => w[0]?.toUpperCase() + w.slice(1)).join(" ");

/** One of the three levers, with its slider bounds and the Negotiation Agent's proposal. */
interface LeverView {
  key: LeverKey;
  title: string;
  /** slider floor: the baseline toll (AED) or 0 (%) = lever off */
  min: number;
  /** slider cap: the engineering bound (the human may go above the AI's proposal, up to here) */
  max: number;
  /** the AI-proposed value (== min when the AI did not propose this lever) */
  proposed: number;
  proposedActive: boolean;
  step: number;
  unit: "AED" | "%";
  /** risk-tier threshold in slider units, null when the lever has none */
  limit: number | null;
}

const display = (l: LeverView, v: number) => (l.unit === "AED" ? `${v.toFixed(1)} AED` : `${Math.round(v)}%`);

function buildLevers(policy: ProposedPolicy | null, options: PolicyOptions | null): LeverView[] {
  if (!policy) return [];
  const baseToll = options?.baseline_toll_aed ?? FALLBACK_BASE_TOLL;
  const tollLimit = options?.limits.max_autonomous_toll_aed ?? FALLBACK_LIMITS.toll;
  const coolLimit = options?.limits.max_autonomous_cooling_shift_pct ?? FALLBACK_LIMITS.cooling;
  const b = options?.bounds;

  const toll = policy.dynamic_toll_peak_aed;
  const tollOn = toll != null && toll > baseToll + EPS;
  const cut = policy.metro_headway_cut_frac * 100;
  const shift = policy.cooling_load_shift_frac * 100;

  return [
    {
      key: "salik_toll",
      title: tollOn ? `Dynamic Salik Surge (${trim(baseToll)} → ${trim(toll)} AED)` : "Dynamic Salik Surge (not proposed)",
      min: b?.salik_toll.min ?? baseToll,
      max: Math.max(b?.salik_toll.max ?? FALLBACK_MAX.toll, tollOn ? toll : 0),
      proposed: tollOn ? toll : (b?.salik_toll.min ?? baseToll),
      proposedActive: tollOn,
      step: 0.5,
      unit: "AED",
      limit: tollLimit,
    },
    {
      key: "metro_headway",
      title: cut > EPS ? `RTA Metro Frequency Boost (−${trim(cut)}% Headway)` : "RTA Metro Frequency Boost (not proposed)",
      min: 0,
      max: Math.max(b?.metro_headway.max ?? FALLBACK_MAX.metro, cut),
      proposed: cut > EPS ? cut : 0,
      proposedActive: cut > EPS,
      step: 5,
      unit: "%",
      limit: null,
    },
    {
      key: "cooling_load_shift",
      title: shift > EPS ? `DEWA District Cooling Load-Shift (${trim(shift)}%)` : "DEWA District Cooling Load-Shift (not proposed)",
      min: 0,
      max: Math.max(b?.cooling_load_shift.max ?? FALLBACK_MAX.cooling, shift),
      proposed: shift > EPS ? shift : 0,
      proposedActive: shift > EPS,
      step: 5,
      unit: "%",
      limit: coolLimit,
    },
  ];
}

/** Snap to the lever's step, but always allow reaching the exact floor, the engineering max and the AI's value. */
function snap(v: number, l: LeverView): number {
  if (l.proposedActive && Math.abs(v - l.proposed) <= l.step / 2) return l.proposed;
  if (v >= l.max - l.step / 2) return l.max;
  if (v <= l.min + l.step / 2) return l.min;
  return +(Math.round((v - l.min) / l.step) * l.step + l.min).toFixed(2);
}

/** Risk tier of the proposal as annotated in the signed guardrail receipt (never gates approval). */
function getRisk(
  hotl: HotlRequiredEvent | null,
  receipts: A2AReceipt[],
  levers: LeverView[],
): { elevated: boolean; violations: string[] } {
  const esc = [...receipts].reverse().find((r) => r.payload?.type === "hotl_escalation");
  const violations = (esc?.payload?.violations as string[] | undefined) ?? hotl?.violations;
  if (violations) {
    const tier = esc?.payload?.risk_tier as string | undefined;
    return { elevated: tier ? tier === "ELEVATED_RISK" : violations.length > 0, violations };
  }
  const derived = levers
    .filter((l) => l.proposedActive && l.limit != null && l.proposed > l.limit)
    .map((l) => `${l.title} exceeds threshold`);
  return { elevated: derived.length > 0, violations: derived };
}

function Impact({ projection, loading }: { projection?: SubsetProjection; loading: boolean }) {
  if (!projection) {
    return (
      <div className="mt-1 flex items-center gap-1.5 text-[11px] text-slate-500">
        {loading ? (
          <>
            <Loader2 className="h-3 w-3 animate-spin" /> Simulating impact…
          </>
        ) : (
          "Impact preview unavailable"
        )}
      </div>
    );
  }
  const b = projection.business.total_aed;
  return (
    <div className="mt-1.5">
      <div className="grid grid-cols-3 gap-2 text-[11px]">
        <div>
          <div className="text-[9px] uppercase tracking-widest text-slate-500">Business</div>
          <div className={`font-mono font-semibold ${b < 0 ? "text-red-300" : "text-emerald-300"}`}>{signed(b)}</div>
        </div>
        <div>
          <div className="text-[9px] uppercase tracking-widest text-slate-500">Societal</div>
          <div className="font-mono font-semibold text-cyan-300">{fmt(projection.societal.co2_avoided_tonnes, 1)} t CO₂</div>
        </div>
        <div>
          <div className="text-[9px] uppercase tracking-widest text-slate-500">Commute</div>
          <div className="font-mono font-semibold text-cyan-300">{fmt(projection.societal.commuter_minutes_saved)} min</div>
        </div>
      </div>
      <div className="mt-0.5 text-[9px] uppercase tracking-widest text-slate-600">alone, at AI-proposed intensity</div>
    </div>
  );
}

function LeverRow({
  lever,
  checked,
  value,
  projection,
  loading,
  disabled,
  onToggle,
  onChange,
}: {
  lever: LeverView;
  checked: boolean;
  value: number;
  projection?: SubsetProjection;
  loading: boolean;
  disabled: boolean;
  onToggle: () => void;
  onChange: (v: number) => void;
}) {
  const atFloor = checked && value <= lever.min + EPS;
  // any live value that differs from the AI's proposal (lowered, raised, or added) is MODIFIED
  const moderated = checked && !atFloor && Math.abs(value - lever.proposed) > EPS;
  const flagged = lever.limit != null && value > lever.limit + EPS;
  const range = lever.max - lever.min;
  const pctOf = (v: number) => (range > 0 ? Math.min(100, Math.max(0, ((v - lever.min) / range) * 100)) : 100);
  const pct = pctOf(value);
  const unitSuffix = lever.unit === "AED" ? " AED" : "%";

  return (
    <div
      className={`rounded-lg border p-3 transition ${
        checked ? "border-emerald-500/40 bg-emerald-500/[0.06]" : "border-white/10 bg-black/30"
      }`}
    >
      <label className="flex cursor-pointer items-start gap-3">
        <input
          type="checkbox"
          checked={checked}
          onChange={onToggle}
          disabled={disabled}
          className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer accent-emerald-500"
          aria-label={lever.title}
        />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className={`text-[13px] font-semibold ${checked ? "text-slate-100" : "text-slate-400"}`}>{lever.title}</span>
            {checked ? (
              <span
                className={`rounded-full border px-2 py-0.5 text-[10px] font-bold transition-colors ${
                  flagged
                    ? "border-red-500/50 bg-red-500/15 text-red-300"
                    : "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                }`}
              >
                {flagged ? `Exceeds Threshold (>${trim(lever.limit as number)}${unitSuffix})` : "Within Safe Limit"}
              </span>
            ) : (
              <span className="rounded-full border border-slate-500/40 bg-slate-500/10 px-2 py-0.5 text-[10px] font-bold text-slate-400">
                {lever.proposedActive ? "Rejected" : "Not proposed"}
              </span>
            )}
            {moderated && (
              <span className="rounded-full border border-amber-400/60 bg-amber-400/15 px-2 py-0.5 text-[10px] font-extrabold uppercase tracking-wide text-amber-300">
                Human Moderated ({lever.proposedActive ? trim(lever.proposed) : "off"} → {trim(value)}
                {unitSuffix})
              </span>
            )}
          </div>
        </div>
      </label>

      {checked && (
        <div className="ml-7 mt-2.5">
          <div className="flex items-center gap-3">
            <div className="relative w-full">
              <input
                type="range"
                min={lever.min}
                max={lever.max}
                step="any"
                value={value}
                disabled={disabled}
                onChange={(e) => onChange(snap(Number(e.target.value), lever))}
                aria-label={`${lever.title} intensity`}
                className="h-2 w-full cursor-pointer appearance-none rounded-full accent-emerald-500 disabled:cursor-not-allowed"
                style={{
                  background: `linear-gradient(to right, ${flagged ? "#EF4444" : "#10B981"} ${pct}%, rgba(255,255,255,0.12) ${pct}%)`,
                }}
              />
              {lever.proposedActive && (
                // tick showing where the Negotiation Agent's proposal sits on the scale
                <span
                  aria-hidden
                  title={`AI proposed ${display(lever, lever.proposed)}`}
                  className="pointer-events-none absolute -top-1.5 h-5 w-0.5 -translate-x-1/2 rounded bg-amber-300/80"
                  style={{ left: `${pctOf(lever.proposed)}%` }}
                />
              )}
            </div>
            <span
              className={`w-20 shrink-0 text-right font-mono text-sm font-bold tabular-nums ${
                moderated ? "text-amber-300" : "text-slate-100"
              }`}
            >
              {display(lever, value)}
            </span>
          </div>
          <div className="mt-0.5 flex justify-between text-[9px] uppercase tracking-widest text-slate-600">
            <span>{display(lever, lever.min)} · {lever.unit === "AED" ? "baseline" : "off"}</span>
            <span>
              {lever.proposedActive ? `▮ AI proposed ${display(lever, lever.proposed)} · ` : "Not proposed by AI · "}
              max {display(lever, lever.max)}
            </span>
          </div>
          {atFloor && (
            <p className="mt-1 text-[11px] text-amber-300/90">At the floor this lever has no effect and counts as not approved.</p>
          )}
          {lever.proposedActive && <Impact projection={projection} loading={loading} />}
        </div>
      )}
    </div>
  );
}

function ModalBody({
  threadId,
  policy,
  rationale,
  projectedRoi,
  receipts,
  hotl,
  busy,
  onApprove,
  onReject,
  onLater,
}: Omit<Props, "open">) {
  const [note, setNote] = useState("");
  // ticks the operator changed; untouched levers default to "on" exactly when the AI proposed them
  const [ticks, setTicks] = useState<Partial<Record<LeverKey, boolean>>>({});
  const [values, setValues] = useState<Partial<Record<LeverKey, number>>>({});
  const [options, setOptions] = useState<PolicyOptions | null>(null);
  const [optionsLoading, setOptionsLoading] = useState(true);
  const [preview, setPreview] = useState<{ key: string; data: SimulatePreviewResponse } | null>(null);

  // static per-lever impacts + guardrail limits
  useEffect(() => {
    if (!threadId) return;
    let cancelled = false;
    api
      .getPolicyOptions(threadId)
      .then((o) => {
        if (!cancelled) setOptions(o);
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setOptionsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [threadId]);

  const levers = useMemo(() => buildLevers(policy, options), [policy, options]);
  const isTicked = (l: LeverView) => ticks[l.key] ?? l.proposedActive;
  const valueOf = (l: LeverView) => Math.min(l.max, Math.max(l.min, values[l.key] ?? l.proposed));
  /** a lever counts only if ticked AND above its floor (the floor == "off") */
  const isActive = (l: LeverView) => isTicked(l) && valueOf(l) > l.min + EPS;

  const toggle = (l: LeverView) => {
    const next = !isTicked(l);
    setTicks((t) => ({ ...t, [l.key]: next }));
    // a lever the AI left off starts at the floor: give it a sensible mid-range value when enabled
    if (next && valueOf(l) <= l.min + EPS) {
      setValues((v) => ({ ...v, [l.key]: snap(l.min + (l.max - l.min) / 2, l) }));
    }
  };

  // exact slider values -> approved_policy / simulate-preview body (unticked = baseline / 0)
  const sliderBody = useMemo(() => {
    const body: ApprovedPolicyOverride = {};
    for (const l of levers) {
      const ticked = ticks[l.key] ?? l.proposedActive;
      const v = ticked ? Math.min(l.max, Math.max(l.min, values[l.key] ?? l.proposed)) : l.min;
      if (l.key === "salik_toll") body.salik_toll_aed = v;
      if (l.key === "metro_headway") body.metro_headway_reduction_pct = v;
      if (l.key === "cooling_load_shift") body.cooling_load_shift_pct = v;
    }
    return body;
  }, [levers, ticks, values]);
  const bodyKey = JSON.stringify(sliderBody);

  // debounced (150 ms) live what-if on a copy of the simulator
  useEffect(() => {
    if (!threadId || levers.length === 0) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      api
        .simulatePreview(threadId, JSON.parse(bodyKey) as ApprovedPolicyOverride)
        .then((data) => {
          if (!cancelled) setPreview({ key: bodyKey, data });
        })
        .catch(() => {});
    }, PREVIEW_DEBOUNCE_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [threadId, levers.length, bodyKey]);

  const { elevated, violations } = getRisk(hotl, receipts, levers);
  const total = levers.length;
  const count = levers.filter(isActive).length;
  const previewFresh = preview?.key === bodyKey;
  const previewData = preview?.data ?? null;
  const negotiationRationale = rationale.split(" | Guardrail:")[0];

  // identical to the AI proposal: same levers on, same values (then approved_policy is omitted)
  const matchesProposal =
    levers.length > 0 &&
    levers.every((l) => (l.proposedActive ? isActive(l) && Math.abs(valueOf(l) - l.proposed) <= EPS : !isActive(l)));

  const approve = () => {
    if (count === 0) return;
    onApprove(note, matchesProposal ? null : sliderBody);
  };

  // what to show in the Projected Dual-ROI panel: live preview, else the static fallbacks
  let panel: { business: BusinessRoi; societal: SocietalRoi } | null = null;
  if (count > 0) {
    if (previewData) panel = previewData.projected_roi;
    else if (matchesProposal && projectedRoi) panel = projectedRoi;
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm" role="dialog" aria-modal="true">
      <div className="flex max-h-[94vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-white/15 bg-[#0b0f14] shadow-[0_0_80px_rgba(0,0,0,0.8)]">
        {/* UAE Pass style header */}
        <div className="flex items-center justify-between bg-gradient-to-r from-black via-[#111] to-[#0c1a14] px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-white/20 bg-white">
              <BadgeCheck className="h-6 w-6 text-black" />
            </div>
            <div>
              <div className="text-lg font-extrabold tracking-[0.18em] text-white">
                UAE <span className="text-emerald-400">PASS</span>
              </div>
              <div className="text-[10px] uppercase tracking-[0.2em] text-amber-300/90">
                Mandatory Human-on-the-Loop Authorization — UAE Pass Sign-Off Required
              </div>
            </div>
          </div>
          <button type="button" onClick={onLater} className="rounded p-1.5 text-slate-500 hover:bg-white/10 hover:text-slate-200" aria-label="Review later">
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 overflow-y-auto px-6 py-5">
          <div>
            <p className="text-sm font-semibold text-slate-100">Sovereign governance: no action runs without your signature</p>
            <p className="text-xs text-slate-400">
              Tick the interventions to authorize and set each intensity anywhere within safe engineering bounds — up or down from
              the AI proposal (amber tick). Any change is recorded as MODIFIED. The exact
              values are recorded in an Ed25519-signed receipt (<span className="font-mono">uae_pass_human</span>) and only those run in the simulator.
              {threadId && <span className="ml-1 font-mono text-slate-500">[{threadId}]</span>}
            </p>
          </div>

          {/* Guardrail risk tier (annotation only: sign-off is mandatory either way) */}
          <div
            className={`rounded-lg border p-3 ${
              elevated ? "border-red-500/40 bg-red-500/10" : "border-emerald-500/30 bg-emerald-500/[0.07]"
            }`}
          >
            <div
              className={`mb-1.5 flex items-center gap-2 text-xs font-bold uppercase tracking-widest ${
                elevated ? "text-red-300" : "text-emerald-300"
              }`}
            >
              {elevated ? <ShieldAlert className="h-4 w-4" /> : <ShieldCheck className="h-4 w-4" />}
              {elevated ? "Risk Tier · Elevated Risk" : "Risk Tier · Within Safe Bounds"}
            </div>
            {elevated ? (
              <ul className="space-y-1 text-[13px] text-red-100/90">
                {violations.map((v) => (
                  <li key={v}>• {v}</li>
                ))}
              </ul>
            ) : (
              <p className="text-[13px] text-emerald-100/90">
                Every proposed lever is inside the autonomous thresholds — your UAE Pass signature is still required before anything runs.
              </p>
            )}
            <p className={`mt-2 text-[10px] uppercase tracking-wider ${elevated ? "text-red-300/60" : "text-emerald-300/60"}`}>
              Thresholds: Salik toll ≤ AED 8 · cooling load shift ≤ 25%
            </p>
          </div>

          {/* Negotiation Agent proposal: toggle + intensity slider per intervention */}
          <div className="rounded-lg border border-white/10 bg-white/[0.03] p-3">
            <div className="mb-2 flex items-center justify-between text-[10px] font-bold uppercase tracking-[0.2em] text-slate-400">
              <span className="flex items-center gap-1.5">
                <SlidersHorizontal className="h-3 w-3" /> Negotiation Agent · Proposed Interventions
              </span>
              <span className="font-mono text-slate-500">{count}/{total} active</span>
            </div>
            <div className="space-y-2">
              {levers.map((l) => (
                <LeverRow
                  key={l.key}
                  lever={l}
                  checked={isTicked(l)}
                  value={valueOf(l)}
                  projection={options?.subsets[l.key]}
                  loading={optionsLoading}
                  disabled={busy}
                  onToggle={() => toggle(l)}
                  onChange={(v) => setValues((s) => ({ ...s, [l.key]: v }))}
                />
              ))}
            </div>
            {negotiationRationale && <p className="mt-3 text-[12px] leading-relaxed text-slate-300">{negotiationRationale}</p>}
          </div>

          {/* Live projected dual ROI for exactly these slider values */}
          <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/5 p-3">
            <div className="mb-2 flex items-center justify-between text-[10px] font-bold uppercase tracking-[0.2em] text-emerald-300/80">
              <span>Projected Dual-ROI · {matchesProposal ? "as proposed" : "human-moderated"}</span>
              {count > 0 && !previewFresh && <Loader2 className="h-3 w-3 animate-spin text-emerald-300/70" />}
            </div>
            {count === 0 ? (
              <p className="text-[12px] text-amber-300">No active actions — nothing would run. Use Reject Intervention to decline.</p>
            ) : panel ? (
              <div className={`transition-opacity duration-150 ${previewFresh || !previewData ? "opacity-100" : "opacity-60"}`}>
                <div className="grid grid-cols-3 gap-3 text-sm">
                  <div>
                    <div className="text-[10px] uppercase tracking-widest text-slate-500">Business ROI</div>
                    <div className="font-mono text-lg font-semibold tabular-nums text-emerald-300">AED {fmt(panel.business.total_aed)}</div>
                    <div className="text-[10px] text-slate-400">
                      {fmt(panel.business.peak_grid_penalties_avoided_aed)} penalties · {fmt(panel.business.dynamic_toll_revenue_aed)} Salik
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] uppercase tracking-widest text-slate-500">CO₂ avoided</div>
                    <div className="font-mono text-lg font-semibold tabular-nums text-cyan-300">{fmt(panel.societal.co2_avoided_tonnes, 1)} t</div>
                  </div>
                  <div>
                    <div className="text-[10px] uppercase tracking-widest text-slate-500">Commuter minutes</div>
                    <div className="font-mono text-lg font-semibold tabular-nums text-cyan-300">{fmt(panel.societal.commuter_minutes_saved)}</div>
                  </div>
                </div>
                {previewData && (
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <span className="text-[10px] uppercase tracking-widest text-slate-500">Target zones</span>
                    {Object.entries(previewData.zone_colors).map(([id, color]) => {
                      const status: ZoneStatus | undefined = previewData.zone_status[id];
                      return (
                        <span
                          key={id}
                          className="inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-black/40 px-2 py-0.5 text-[10px] font-semibold text-slate-200"
                        >
                          <span className="h-2 w-2 rounded-full transition-colors duration-300" style={{ backgroundColor: color, boxShadow: `0 0 6px ${color}` }} />
                          {humanize(id)} · {status ?? "—"}
                        </span>
                      );
                    })}
                  </div>
                )}
                {previewData && (
                  <p className="mt-2 text-[11px] text-slate-400">
                    Projected outcome:{" "}
                    <span className={previewData.all_zones_green ? "font-semibold text-emerald-300" : "font-semibold text-amber-300"}>
                      {previewData.all_zones_green ? "all zones return to green (#10B981)" : "partial recovery — some zones stay amber"}
                    </span>
                  </p>
                )}
              </div>
            ) : (
              <p className="flex items-center gap-1.5 text-[12px] text-slate-500">
                <Loader2 className="h-3 w-3 animate-spin" /> Simulating selection…
              </p>
            )}
          </div>

          {/* Operator note */}
          <div>
            <label htmlFor="op-note" className="mb-1 block text-[10px] font-bold uppercase tracking-[0.2em] text-slate-400">
              Operator note (optional)
            </label>
            <input
              id="op-note"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="e.g. Capping the toll surge at 9 AED to protect commuters"
              maxLength={240}
              className="w-full rounded-md border border-white/15 bg-black/40 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-600 focus:border-emerald-400/60 focus:outline-none"
            />
          </div>
        </div>

        <div className="flex gap-3 border-t border-white/10 bg-black/40 px-6 py-4">
          <button
            type="button"
            disabled={busy}
            onClick={() => onReject(note)}
            className={`rounded-lg border px-4 py-3 text-sm font-bold transition disabled:cursor-not-allowed disabled:opacity-50 ${
              count === 0
                ? "flex-[1.5] border-red-500/70 bg-red-500/25 text-red-100 ring-2 ring-red-500/40 hover:bg-red-500/35"
                : "flex-1 border-red-500/50 bg-red-500/10 text-red-200 hover:bg-red-500/20"
            }`}
          >
            Reject Intervention
          </button>
          <button
            type="button"
            disabled={busy || count === 0}
            onClick={approve}
            className="flex flex-[1.5] items-center justify-center gap-2 rounded-lg bg-emerald-500 px-4 py-3 text-sm font-extrabold text-black transition hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <BadgeCheck className="h-4 w-4" />}
            Approve Selected Actions ({count}/{total}) via UAE Pass
          </button>
        </div>
      </div>
    </div>
  );
}

export default function UAEPassModal({ open, ...rest }: Props) {
  if (!open) return null;
  // keyed by incident so selection, sliders and note reset for every new escalation
  return <ModalBody key={rest.threadId ?? "none"} {...rest} />;
}
