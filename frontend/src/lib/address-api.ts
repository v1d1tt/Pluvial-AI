import { AnalysisPlan } from "./address-types";
import { API_BASE } from "./stream";

export class PlanError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

/** Geocode, lay out the nine sample points, and count the Mireye lookups
 *  they need (uncached points) and how many are left this month. Uses no
 *  lookup. */
export async function planAnalysis(address: string): Promise<AnalysisPlan> {
  const res = await fetch(`${API_BASE}/analyze/plan`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ address }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new PlanError(body?.detail ?? `plan failed: ${res.status}`, res.status);
  }
  return res.json();
}

/** POST only: the backend has no GET route that fetches from Mireye. */
export function runPath(locationId: number): string {
  return `/analyze/run?location_id=${locationId}`;
}

export async function fetchAnalysis(locationId: number) {
  const res = await fetch(`${API_BASE}/analyze/${locationId}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`GET /analyze/${locationId} failed: ${res.status}`);
  return res.json();
}

export function chatPath(): string {
  return "/chat";
}

export function chatConfirmPath(sessionId: string, pendingId: string): string {
  return `/chat/confirm?session_id=${encodeURIComponent(sessionId)}&pending_id=${encodeURIComponent(pendingId)}`;
}
