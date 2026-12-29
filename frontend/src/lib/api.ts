import type {
  ApprovedPolicyOverride,
  KeysResponse,
  PolicyOptions,
  SimulatePreviewResponse,
  StateView,
  VerifyAllResponse,
} from "./types";

export const API_URL = (
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"
).replace(/\/$/, "");

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* non-JSON error body */
    }
    throw new Error(`${res.status} ${detail}`);
  }
  return (await res.json()) as T;
}

export const api = {
  streamUrl: `${API_URL}/api/stream`,
  getLatestState: () => request<StateView>("/api/state/latest"),
  getKeys: () => request<KeysResponse>("/api/keys"),
  getPolicyOptions: (threadId: string) =>
    request<PolicyOptions>(`/api/policy-options/${encodeURIComponent(threadId)}`),
  simulatePreview: (threadId: string, values: ApprovedPolicyOverride) =>
    request<SimulatePreviewResponse>(`/api/simulate-preview/${encodeURIComponent(threadId)}`, {
      method: "POST",
      body: JSON.stringify(values),
    }),
  triggerCrisis: (scenario: string) =>
    request<{ thread_id: string; state: StateView }>(`/api/crisis/${scenario}`, { method: "POST" }),
  /** `approvedPolicy` narrows the proposal to the levers the operator kept (omit = approve all). */
  approve: (threadId: string, approved: boolean, note: string, approvedPolicy?: ApprovedPolicyOverride | null) =>
    request<{ thread_id: string; state: StateView }>(`/api/approve/${threadId}`, {
      method: "POST",
      body: JSON.stringify({ approved, note, ...(approvedPolicy ? { approved_policy: approvedPolicy } : {}) }),
    }),
  reset: () => request<{ status: string; state: StateView }>("/api/reset", { method: "POST" }),
  verifyAll: (threadId?: string | null) =>
    request<VerifyAllResponse>(
      `/api/verify-all${threadId ? `?thread_id=${encodeURIComponent(threadId)}` : ""}`,
      { method: "POST" },
    ),
};
