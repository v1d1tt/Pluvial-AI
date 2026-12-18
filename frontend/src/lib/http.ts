/** The one way the frontend talks JSON to the local backend.
 *
 *  Every call goes to API_BASE with `cache: "no-store"` (each page shows
 *  the database as it is now) and turns a non-2xx answer into an
 *  HttpError that keeps the status, so a caller can tell "not found" from
 *  "the API is down". Streams use `streamEvents` in stream.ts, on the same
 *  API_BASE. */
export const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8811";

export class HttpError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export interface RequestOptions {
  method?: "GET" | "POST";
  /** Sent as JSON. */
  body?: unknown;
  /** The message start for a failure, before ": <status>". Default "GET <path> failed". */
  failure?: string;
  /** Use the backend's own `detail` text as the message when it sends one. */
  useDetail?: boolean;
}

export async function requestJson<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, failure = `${method} ${path} failed`, useDetail = false } = options;
  const res = await fetch(`${API_BASE}${path}`, {
    method,
    cache: "no-store",
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = useDetail ? (await res.json().catch(() => null))?.detail : undefined;
    throw new HttpError(detail ?? `${failure}: ${res.status}`, res.status);
  }
  return res.json();
}
