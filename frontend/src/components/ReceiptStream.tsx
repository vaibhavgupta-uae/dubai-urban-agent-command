"use client";

import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, ChevronRight, Download, Fingerprint, Loader2, ShieldCheck, ShieldX } from "lucide-react";
import { api } from "@/lib/api";
import type { A2AReceipt, IncidentStatus, VerifyResultItem } from "@/lib/types";

interface Props {
  receipts: A2AReceipt[];
  verification: Record<string, VerifyResultItem>;
  threadId: string | null;
  status: IncidentStatus;
}

const AGENT_STYLE: Record<string, string> = {
  telemetry_agent: "text-sky-300 border-sky-400/30 bg-sky-400/10",
  forecasting_agent: "text-violet-300 border-violet-400/30 bg-violet-400/10",
  negotiation_agent: "text-amber-300 border-amber-400/30 bg-amber-400/10",
  guardrail_agent: "text-rose-300 border-rose-400/30 bg-rose-400/10",
  uae_pass_human: "text-emerald-300 border-emerald-400/30 bg-emerald-400/10",
};

function AgentChip({ id }: { id: string }) {
  return (
    <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${AGENT_STYLE[id] ?? "text-slate-300 border-white/10"}`}>
      {id}
    </span>
  );
}

function Badge({ item }: { item?: VerifyResultItem }) {
  if (!item) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[10px] font-semibold text-slate-400">
        <Loader2 className="h-3 w-3 animate-spin" /> Verifying
      </span>
    );
  }
  return item.verified ? (
    <span
      title={item.reason}
      className="inline-flex items-center gap-1 rounded-full border border-emerald-400/50 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-300 shadow-[0_0_12px_rgba(16,185,129,0.25)]"
    >
      <ShieldCheck className="h-3 w-3" /> Ed25519 Verified
    </span>
  ) : (
    <span
      title={item.reason}
      className="inline-flex items-center gap-1 rounded-full border border-red-400/50 bg-red-500/15 px-2 py-0.5 text-[10px] font-bold text-red-300"
    >
      <ShieldX className="h-3 w-3" /> Invalid
    </span>
  );
}

/** "2026-12-08T20:20:12.123+00:00" -> "20:20:12.123 UTC" (no Date/locale -> hydration safe) */
const clock = (iso: string) => `${iso.slice(11, 23)} UTC`;

const SUMMARY: Record<string, (p: Record<string, unknown>) => string> = {
  telemetry_alert: (p) => `${p.severity} · ${(p.breaches as unknown[] | undefined)?.length ?? 0} threshold breaches · worst zone ${p.worst_zone}`,
  forecast_report: (p) => `Cascade risk ${(Number(p.cascade_risk) * 100).toFixed(0)}% (${p.risk_level}) · ${p.horizon_minutes} min horizon`,
  policy_proposal: (p) => {
    const pol = p.policy as Record<string, number | null> | undefined;
    return pol
      ? `Toll AED ${pol.dynamic_toll_peak_aed ?? "—"} · Metro −${Math.round(Number(pol.metro_headway_cut_frac) * 100)}% · cooling shift ${Math.round(Number(pol.cooling_load_shift_frac) * 100)}%`
      : "Policy proposal";
  },
  hotl_escalation: (p) => {
    const n = (p.violations as string[] | undefined)?.length ?? 0;
    const tier = (p.risk_tier as string | undefined) ?? (n ? "ELEVATED_RISK" : "WITHIN_SAFE_BOUNDS");
    return `UAE Pass sign-off required · ${tier}${n ? ` (${n} over threshold)` : ""}`;
  },
  guardrail_clearance: () => "No intervention proposed · nothing to authorize",
  hotl_decision: (p) => {
    const rejected = (p.rejected_levers as string[] | undefined) ?? [];
    const levers =
      p.decision === "PARTIAL" || p.decision === "REJECTED"
        ? ` · ${p.approved_count ?? 0}/${p.total_levers ?? 3} levers approved${rejected.length ? ` (rejected: ${rejected.join(", ")})` : ""}`
        : "";
    return `UAE Pass decision: ${p.decision}${levers}${p.note ? ` — “${p.note}”` : ""}`;
  },
  actuation: (p) => `Policy executed over ${p.ticks_advanced} ticks · ${p.resolved ? "all zones green" : "partial recovery"}`,
  actuation_blocked: (p) => String(p.reason ?? "Actuation blocked"),
};

function ReceiptCard({
  receipt,
  index,
  item,
  open,
  onToggle,
}: {
  receipt: A2AReceipt;
  index: number;
  item?: VerifyResultItem;
  open: boolean;
  onToggle: () => void;
}) {
  const type = receipt.payload?.type ?? "receipt";
  const summary = SUMMARY[type]?.(receipt.payload) ?? "";
  return (
    <article className="rounded-lg border border-white/10 bg-[#0a1220] p-3 shadow-lg shadow-black/30 animate-[fadeSlide_0.4s_ease-out]">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
            <span className="font-mono text-[10px] text-slate-500">#{index + 1}</span>
            <AgentChip id={receipt.sender} />
            <span className="text-slate-500">→</span>
            <AgentChip id={receipt.receiver} />
          </div>
          <div className="font-mono text-[11px] font-semibold uppercase tracking-wider text-slate-200">{type}</div>
        </div>
        <Badge item={item} />
      </div>

      {summary && <p className="mt-1.5 text-[11px] leading-snug text-slate-400">{summary}</p>}
      <div className="mt-1.5 font-mono text-[10px] text-slate-500">{clock(receipt.timestamp)}</div>

      <button
        type="button"
        onClick={onToggle}
        className="mt-2 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-widest text-cyan-300/80 hover:text-cyan-200"
      >
        {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        {open ? "Hide" : "Show"} JSON-LD · hash · signature
      </button>

      {open && (
        <div className="mt-2 space-y-2">
          <div>
            <div className="text-[9px] font-semibold uppercase tracking-widest text-slate-500">
              payloadHash ({receipt.payloadHash.algorithm})
            </div>
            <div className="break-all rounded bg-black/40 p-1.5 font-mono text-[10px] text-amber-200/90">{receipt.payloadHash.value}</div>
          </div>
          <div>
            <div className="text-[9px] font-semibold uppercase tracking-widest text-slate-500">
              proofValue ({receipt.proof.type}, base64)
            </div>
            <div className="break-all rounded bg-black/40 p-1.5 font-mono text-[10px] text-emerald-200/90">{receipt.proof.proofValue}</div>
          </div>
          <div>
            <div className="text-[9px] font-semibold uppercase tracking-widest text-slate-500">verificationMethod</div>
            <div className="font-mono text-[10px] text-slate-300">{receipt.proof.verificationMethod}</div>
          </div>
          <div>
            <div className="text-[9px] font-semibold uppercase tracking-widest text-slate-500">Raw JSON-LD</div>
            <pre className="max-h-72 overflow-auto rounded bg-black/50 p-2 font-mono text-[10px] leading-relaxed text-slate-300">
              {JSON.stringify(receipt, null, 2)}
            </pre>
          </div>
        </div>
      )}
    </article>
  );
}

type ExportState = "idle" | "exporting" | "done" | "error";

export default function ReceiptStream({ receipts, verification, threadId, status }: Props) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [exportState, setExportState] = useState<ExportState>("idle");
  const scroller = useRef<HTMLDivElement>(null);
  const resetTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => () => {
    if (resetTimer.current) clearTimeout(resetTimer.current);
  }, []);

  const exportAuditLog = async () => {
    if (receipts.length === 0 || exportState === "exporting") return;
    if (resetTimer.current) clearTimeout(resetTimer.current);
    setExportState("exporting");
    try {
      // the registered Ed25519 public keys let anyone re-verify the receipts offline
      const { public_keys } = await api.getKeys();
      const bundle = {
        exported_at: new Date().toISOString(),
        thread_id: threadId,
        status,
        public_keys,
        receipts,
      };
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `dubai-urban-audit-${(threadId ?? "no-incident").replace(/[^\w.-]+/g, "_")}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setExportState("done");
    } catch {
      setExportState("error");
    }
    resetTimer.current = setTimeout(() => setExportState("idle"), 2000);
  };

  // keep the newest receipt in view (terminal-style)
  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [receipts.length]);

  const verifiedCount = receipts.filter((r) => verification[r.id]?.verified).length;

  return (
    <aside className="flex h-full min-h-0 flex-col border-l border-white/10 bg-[#070d16]">
      <div className="shrink-0 border-b border-white/10 px-4 py-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-[11px] font-bold uppercase tracking-[0.2em] text-slate-200">
            <Fingerprint className="h-4 w-4 text-emerald-300" />
            A2A Cryptographic Audit
          </div>
          <button
            type="button"
            onClick={() => void exportAuditLog()}
            disabled={receipts.length === 0 || exportState === "exporting"}
            title={receipts.length === 0 ? "No receipts to export yet" : "Download receipts + public keys as JSON"}
            className={`inline-flex shrink-0 items-center gap-1.5 rounded-md border px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${
              exportState === "done"
                ? "border-emerald-400/60 bg-emerald-500/15 text-emerald-300"
                : exportState === "error"
                  ? "border-red-400/60 bg-red-500/15 text-red-300"
                  : "border-white/15 bg-white/5 text-slate-300 enabled:hover:border-cyan-400/50 enabled:hover:text-cyan-200"
            }`}
          >
            {exportState === "exporting" ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : exportState === "done" ? (
              <Check className="h-3 w-3" />
            ) : (
              <Download className="h-3 w-3" />
            )}
            {exportState === "done" ? "Exported JSON" : exportState === "error" ? "Export failed" : "Export Audit Log"}
          </button>
        </div>
        <div className="mt-1 flex items-center justify-between text-[10px] text-slate-500">
          <span className="font-mono">{threadId ?? "no active incident"}</span>
          <span className={verifiedCount === receipts.length && receipts.length > 0 ? "text-emerald-300" : ""}>
            {verifiedCount}/{receipts.length} verified
          </span>
        </div>
      </div>

      <div ref={scroller} className="min-h-0 flex-1 space-y-2.5 overflow-y-auto px-3 py-3 pb-28">
        {receipts.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center text-center text-[11px] text-slate-600">
            <Fingerprint className="mb-2 h-6 w-6" />
            Waiting for agent receipts…
            <br />
            telemetry → forecasting → negotiation → guardrail → UAE Pass
          </div>
        ) : (
          receipts.map((r, i) => (
            <ReceiptCard
              key={r.id}
              receipt={r}
              index={i}
              item={verification[r.id]}
              open={!!expanded[r.id]}
              onToggle={() => setExpanded((e) => ({ ...e, [r.id]: !e[r.id] }))}
            />
          ))
        )}
      </div>
    </aside>
  );
}
