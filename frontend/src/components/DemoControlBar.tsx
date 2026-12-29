"use client";

import { useEffect, useState } from "react";
import { Flame, Loader2, RotateCcw, ShieldCheck, ShieldX, X } from "lucide-react";
import type { Busy } from "@/hooks/useCommandCenter";
import type { VerifyAllResponse } from "@/lib/types";

interface Props {
  busy: Busy;
  error: string | null;
  onClearError: () => void;
  onTrigger: () => void;
  onVerifyAll: () => Promise<VerifyAllResponse | undefined>;
  onReset: () => void;
}

interface Toast {
  ok: boolean;
  title: string;
  detail?: string;
}

function Spinner() {
  return <Loader2 className="h-4 w-4 animate-spin" />;
}

export default function DemoControlBar({ busy, error, onClearError, onTrigger, onVerifyAll, onReset }: Props) {
  const [toast, setToast] = useState<Toast | null>(null);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 7000);
    return () => clearTimeout(t);
  }, [toast]);

  const verify = async () => {
    const r = await onVerifyAll();
    if (!r) return;
    if (r.total === 0) {
      setToast({ ok: false, title: "No A2A receipts to audit yet", detail: "Trigger an incident first." });
    } else if (r.all_valid) {
      setToast({
        ok: true,
        title: `${r.verified_count}/${r.total} A2A Receipts Cryptographically Verified`,
        detail: "Ed25519 signatures and SHA-256 payload hashes all check out.",
      });
    } else {
      const bad = r.results.find((x) => !x.verified);
      setToast({
        ok: false,
        title: `${r.verified_count}/${r.total} receipts verified — tampering detected`,
        detail: bad ? `#${bad.index + 1} ${bad.type ?? ""}: ${bad.reason}` : undefined,
      });
    }
  };

  const anyBusy = busy !== null;
  const btn =
    "group flex items-center gap-2 rounded-xl border px-4 py-2.5 text-xs font-bold tracking-wide transition disabled:cursor-not-allowed disabled:opacity-50";

  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-5 z-40 flex flex-col items-center gap-2 px-4">
      {(toast || error) && (
        <div
          role="status"
          className={`pointer-events-auto flex max-w-xl items-start gap-3 rounded-xl border px-4 py-3 shadow-2xl backdrop-blur animate-[fadeSlide_0.3s_ease-out] ${
            error
              ? "border-red-500/50 bg-red-950/80 text-red-100"
              : toast?.ok
                ? "border-emerald-400/50 bg-emerald-950/80 text-emerald-100 shadow-emerald-500/20"
                : "border-amber-400/50 bg-amber-950/80 text-amber-100"
          }`}
        >
          {error ? (
            <ShieldX className="mt-0.5 h-5 w-5 shrink-0 text-red-300" />
          ) : toast?.ok ? (
            <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-emerald-300" />
          ) : (
            <ShieldX className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" />
          )}
          <div className="min-w-0">
            <div className="text-sm font-bold">{error ?? toast?.title}</div>
            {!error && toast?.detail && <div className="text-xs opacity-80">{toast.detail}</div>}
          </div>
          <button
            type="button"
            aria-label="Dismiss"
            onClick={() => (error ? onClearError() : setToast(null))}
            className="ml-2 rounded p-0.5 opacity-60 hover:opacity-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      <div className="pointer-events-auto flex flex-wrap items-center justify-center gap-2 rounded-2xl border border-white/15 bg-[#0a111c]/90 p-2 shadow-[0_10px_50px_rgba(0,0,0,0.7)] backdrop-blur-md">
        <button
          type="button"
          onClick={onTrigger}
          disabled={anyBusy}
          className={`${btn} border-red-500/60 bg-red-500/15 text-red-100 hover:bg-red-500/25`}
        >
          {busy === "crisis" ? <Spinner /> : <Flame className="h-4 w-4 text-red-400" />}
          Trigger: Marina Event + 46°C Heatwave
        </button>
        <button
          type="button"
          onClick={verify}
          disabled={anyBusy}
          className={`${btn} border-emerald-500/60 bg-emerald-500/15 text-emerald-100 hover:bg-emerald-500/25`}
        >
          {busy === "verify" ? <Spinner /> : <ShieldCheck className="h-4 w-4 text-emerald-300" />}
          Verify All Ed25519 Signatures
        </button>
        <button
          type="button"
          onClick={onReset}
          disabled={anyBusy}
          className={`${btn} border-slate-500/50 bg-slate-500/10 text-slate-200 hover:bg-slate-500/20`}
        >
          {busy === "reset" ? <Spinner /> : <RotateCcw className="h-4 w-4 text-slate-300" />}
          Reset Grid to Nominal
        </button>
      </div>
    </div>
  );
}
