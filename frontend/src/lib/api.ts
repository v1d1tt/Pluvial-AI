/** The Houston evaluation surface: board, verdicts, stats and the street
 *  lookup. */
import { requestJson } from "./http";
import {
  LookupResponse,
  QueueResponse,
  Stats,
  VerdictDetail,
  VerdictListItem,
} from "./types";

export function fetchQueue(): Promise<QueueResponse> {
  return requestJson("/queue");
}

export function fetchStats(): Promise<Stats> {
  return requestJson("/stats");
}

export function fetchVerdicts(limit = 60): Promise<{ verdicts: VerdictListItem[] }> {
  return requestJson(`/verdicts?limit=${limit}`, { failure: "GET /verdicts failed" });
}

export function fetchVerdict(id: number): Promise<VerdictDetail> {
  return requestJson(`/verdicts/${id}`);
}

export function fetchLookup(address: string): Promise<LookupResponse> {
  return requestJson(`/lookup?address=${encodeURIComponent(address)}`, {
    failure: "GET /lookup failed",
    useDetail: true,
  });
}
