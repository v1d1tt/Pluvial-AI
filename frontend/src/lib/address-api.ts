/** Address mode: plan, the stored analysis, the run and chat stream paths,
 *  and saved runs. */
import { AnalysisPlan } from "./address-types";
import { HttpError, requestJson } from "./http";
import { SavedRun, SavedRunSummary } from "./replay";
import { StoredAnalysis } from "./analysis-state";

/** Geocode, lay out the nine sample points, and count the Mireye lookups
 *  they need (uncached points) and how many are left this month. Uses no
 *  lookup. */
export function planAnalysis(address: string): Promise<AnalysisPlan> {
  return requestJson("/analyze/plan", {
    method: "POST",
    body: { address },
    failure: "plan failed",
    useDetail: true,
  });
}

/** POST only: the backend has no GET route that fetches from Mireye. */
export function runPath(locationId: number): string {
  return `/analyze/run?location_id=${locationId}`;
}

export function fetchAnalysis(locationId: number): Promise<StoredAnalysis> {
  return requestJson(`/analyze/${locationId}`);
}

export function chatPath(): string {
  return "/chat";
}

export function chatConfirmPath(sessionId: string, pendingId: string): string {
  return `/chat/confirm?session_id=${encodeURIComponent(sessionId)}&pending_id=${encodeURIComponent(pendingId)}`;
}

/** Saved runs read only Postgres on the local backend: no keys, no internet. */
export function listRuns(): Promise<SavedRunSummary[]> {
  return requestJson("/runs");
}

export async function getRun(runId: number): Promise<SavedRun> {
  try {
    return await requestJson<SavedRun>(`/runs/${runId}`);
  } catch (e) {
    if (e instanceof HttpError && e.status === 404) throw new HttpError(`No saved run ${runId}.`, 404);
    throw e;
  }
}
