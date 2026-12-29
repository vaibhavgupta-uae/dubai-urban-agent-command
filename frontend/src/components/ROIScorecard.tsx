"use client";

import { Activity, Banknote, Leaf, Radio, ShieldCheck, Zap } from "lucide-react";
import { useAnimatedNumber } from "@/hooks/useAnimatedNumber";
import type { GridSnapshot, IncidentStatus, ProjectedRoi, RoiSummary, Zone } from "@/lib/types";

interface Props {
  status: IncidentStatus;
  zones: Zone[];
  roi: RoiSummary | null;
  projectedRoi: ProjectedRoi | null;
  snapshot: GridSnapshot | Record<string, never>;
  connected: boolean;
  /** latest NOMINAL heartbeat; `seq` changes on every pulse */
  ambient: { seq: number; intervalS: number } | null;
  actuating: { step: number; total: number } | null;
  onOpenApproval: () => void;
}

const fmt = (n: number, digits = 0) =>
  n.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });

const STATUS_STYLE: Record<string, { label: string; cls: string; dot: string }> = {
  NOMINAL: { label: "NOMINAL", cls: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300", dot: "bg-emerald-400" },
  RUNNING: { label: "AGENTS RUNNING", cls: "border-sky-500/40 bg-sky-500/10 text-sky-300", dot: "bg-sky-400" },
  AWAITING_HOTL_APPROVAL: {
    label: "AWAITING_HOTL_APPROVAL",
    cls: "border-amber-500/50 bg-amber-500/10 text-amber-300",
    dot: "bg-amber-400",
  },
  ACTUATED: { label: "ACTUATED", cls: "border-sky-500/40 bg-sky-500/10 text-sky-300", dot: "bg-sky-400" },
  RESOLVED: { label: "RESOLVED", cls: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300", dot: "bg-emerald-400" },
  REJECTED: { label: "REJECTED", cls: "border-red-500/50 bg-red-500/10 text-red-300", dot: "bg-red-400" },
};

function Tile({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return (
    <div className={`relative rounded-lg border border-white/10 bg-white/[0.03] px-4 py-3 ${className}`}>
      {children}
    </div>
  );
}

function Label({ icon, children }: { icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="mb-1 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-[0.18em] text-slate-400">
      {icon}
      {children}
    </div>
  );
}

export default function ROIScorecard({
  status,
  zones,
  roi,
  projectedRoi,
  snapshot,
  connected,
  ambient,
  actuating,
  onOpenApproval,
}: Props) {
  const businessTotal = useAnimatedNumber(roi?.business.total_aed ?? 0);
  const penalties = useAnimatedNumber(roi?.business.peak_grid_penalties_avoided_aed ?? 0);
  const toll = useAnimatedNumber(roi?.business.dynamic_toll_revenue_aed ?? 0);
  const co2 = useAnimatedNumber(roi?.societal.co2_avoided_tonnes ?? 0);
  const minutes = useAnimatedNumber(roi?.societal.commuter_minutes_saved ?? 0);

  const peak = zones.reduce<Zone | null>((best, z) => (!best || z.dewa_load_pct > best.dewa_load_pct ? z : best), null);
  // gentle 900ms glide so the 2.5s ambient pulses read as a live feed, not a flicker
  const peakLoad = useAnimatedNumber(peak?.dewa_load_pct ?? 0, 900);
  const peakColor = peak?.color ?? "#10B981";

  const style = STATUS_STYLE[status] ?? STATUS_STYLE.NOMINAL;
  const pillLabel = actuating ? `ACTUATING ${actuating.step}/${actuating.total}` : style.label;
  const awaiting = status === "AWAITING_HOTL_APPROVAL";
  const showProjection = awaiting && projectedRoi;
  const simTime = typeof snapshot.sim_time === "string" ? snapshot.sim_time.slice(11, 16) : "--:--";

  return (
    <header className="shrink-0 border-b border-white/10 bg-[#070d16]/90 px-5 py-3 backdrop-blur">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded border border-cyan-400/40 bg-cyan-400/10">
            <Radio className="h-4 w-4 text-cyan-300" />
          </div>
          <div>
            <h1 className="text-sm font-bold uppercase tracking-[0.22em] text-slate-100">
              Dubai Urban Command Center
            </h1>
            <p className="text-[10px] uppercase tracking-[0.2em] text-slate-500">
              DEWA · Salik/RTA · Metro · Multi-agent resilience · sim {simTime} GST
            </p>
          </div>
        </div>
        {connected ? (
          <div
            className="flex items-center gap-2 rounded-full border border-emerald-500/30 bg-emerald-500/[0.07] px-2.5 py-1 text-[10px] font-semibold uppercase tracking-widest text-emerald-300"
            title={status === "NOMINAL" ? "Ambient digital-twin telemetry pulse" : "Event-driven incident stream"}
          >
            <span className="relative flex h-2 w-2">
              {/* ping ring re-keyed on every ambient pulse so it flashes once per heartbeat */}
              <span
                key={ambient?.seq ?? 0}
                className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-60"
                style={{ animationIterationCount: ambient ? 1 : "infinite" }}
              />
              <span className="relative inline-flex h-2 w-2 animate-pulse rounded-full bg-emerald-400" />
            </span>
            {status === "NOMINAL" ? `Live stream · ${+(ambient?.intervalS ?? 2.5).toFixed(1)}s` : "Live stream"}
          </div>
        ) : (
          <div className="flex items-center gap-2 text-[10px] font-semibold uppercase tracking-widest text-red-300">
            <span className="h-2 w-2 rounded-full bg-red-500" />
            Stream offline
          </div>
        )}
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Tile>
          <Label icon={<Banknote className="h-3 w-3" />}>Business ROI</Label>
          <div className="font-mono text-2xl font-semibold tabular-nums text-emerald-300">
            AED {fmt(businessTotal)}
          </div>
          <div className="mt-0.5 text-[11px] text-slate-400">
            {fmt(penalties)} grid penalties avoided + {fmt(toll)} dynamic Salik
          </div>
          {showProjection && (
            <div className="mt-1 text-[11px] font-medium text-amber-300/90">
              Projected: AED {fmt(projectedRoi.business.total_aed)}
            </div>
          )}
        </Tile>

        <Tile>
          <Label icon={<Leaf className="h-3 w-3" />}>Societal ROI</Label>
          <div className="font-mono text-2xl font-semibold tabular-nums text-cyan-300">
            {fmt(co2, 1)} <span className="text-sm text-slate-400">t CO₂</span>
          </div>
          <div className="mt-0.5 text-[11px] text-slate-400">
            {fmt(minutes)} commuter minutes saved
          </div>
          {showProjection && (
            <div className="mt-1 text-[11px] font-medium text-amber-300/90">
              Projected: {fmt(projectedRoi.societal.co2_avoided_tonnes, 1)} t · {fmt(projectedRoi.societal.commuter_minutes_saved)} min
            </div>
          )}
        </Tile>

        <Tile>
          <Label icon={<Zap className="h-3 w-3" />}>Peak DEWA Load</Label>
          <div
            className="font-mono text-2xl font-semibold tabular-nums transition-colors duration-700"
            style={{ color: peakColor }}
          >
            {fmt(peakLoad, 1)}%
          </div>
          <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded bg-white/10">
            <div
              className="h-full rounded transition-all duration-700"
              style={{ width: `${Math.min(100, peakLoad)}%`, backgroundColor: peakColor }}
            />
          </div>
          <div className="mt-1 text-[11px] text-slate-400">{peak ? peak.name : "No telemetry"}</div>
        </Tile>

        <Tile className="flex flex-col justify-between">
          <Label icon={<Activity className="h-3 w-3" />}>System Status</Label>
          <button
            type="button"
            onClick={awaiting ? onOpenApproval : undefined}
            disabled={!awaiting}
            className={`inline-flex w-fit items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-bold tracking-wider transition-all duration-700 ${style.cls} ${
              awaiting ? "cursor-pointer animate-pulse hover:brightness-125" : "cursor-default"
            }`}
          >
            <span className={`h-2 w-2 rounded-full ${style.dot} ${status !== "NOMINAL" && status !== "RESOLVED" ? "animate-pulse" : ""}`} />
            {pillLabel}
          </button>
          <div className="mt-1 flex items-center gap-1 text-[11px] text-slate-500">
            <ShieldCheck className="h-3 w-3" />
            {awaiting ? "Click to open UAE Pass approval" : "Ed25519-signed A2A audit trail"}
          </div>
        </Tile>
      </div>
    </header>
  );
}
