"use client";

import { useState } from "react";
import DemoControlBar from "@/components/DemoControlBar";
import DubaiMap from "@/components/DubaiMap";
import ReceiptStream from "@/components/ReceiptStream";
import ROIScorecard from "@/components/ROIScorecard";
import UAEPassModal from "@/components/UAEPassModal";
import { useCommandCenter } from "@/hooks/useCommandCenter";

export default function CommandCenterPage() {
  const cc = useCommandCenter();
  const { view } = cc;
  const [dismissedThread, setDismissedThread] = useState<string | null>(null);

  const awaiting = view.status === "AWAITING_HOTL_APPROVAL";
  // opens automatically on status / `hotl_required`; "review later" hides it until reopened from the status pill
  const modalOpen = awaiting && dismissedThread !== view.thread_id;
  const snapshot = view.grid_snapshot;

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[#03070d] text-slate-200">
      <ROIScorecard
        status={view.status}
        zones={view.zones}
        roi={view.roi}
        projectedRoi={view.projected_roi}
        snapshot={snapshot}
        connected={cc.connected}
        ambient={cc.ambient}
        actuating={cc.tick}
        onOpenApproval={() => setDismissedThread(null)}
      />

      <main className="grid min-h-0 flex-1 grid-cols-1 grid-rows-[minmax(320px,1fr)_minmax(260px,45vh)] lg:grid-cols-[minmax(0,1fr)_400px] lg:grid-rows-1">
        <section className="relative min-h-0 min-w-0">
          <DubaiMap
            zones={view.zones}
            tick={typeof snapshot.tick === "number" ? snapshot.tick : undefined}
            simTime={typeof snapshot.sim_time === "string" ? snapshot.sim_time : undefined}
            actuating={cc.tick}
          />
        </section>
        <ReceiptStream receipts={view.receipts} verification={cc.verification} threadId={view.thread_id} status={view.status} />
      </main>

      <DemoControlBar
        busy={cc.busy}
        error={cc.error}
        onClearError={cc.clearError}
        onTrigger={() => void cc.triggerCrisis()}
        onVerifyAll={cc.verifyAll}
        onReset={() => void cc.reset()}
      />

      <UAEPassModal
        open={modalOpen}
        threadId={view.thread_id}
        policy={view.proposed_policy}
        rationale={view.rationale}
        projectedRoi={view.projected_roi}
        receipts={view.receipts}
        hotl={cc.hotl}
        busy={cc.busy === "approve"}
        onApprove={(note, approvedPolicy) => void cc.approve(true, note, approvedPolicy)}
        onReject={(note) => void cc.approve(false, note)}
        onLater={() => setDismissedThread(view.thread_id)}
      />
    </div>
  );
}
