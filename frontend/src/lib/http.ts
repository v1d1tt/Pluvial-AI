/** The one way the frontend talks JSON to the local backend.
 *
 *  Every call goes to API_BASE with `cache: "no-store"` (each page shows
 *  the database as it is now) and turns a non-2xx answer into an
 *  HttpError that keeps the status, so a caller can tell "not found" from
 *  "the API is down". Streams use `streamEvents` in stream.ts, on the same
 *  API_BASE. */
export const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8811";

/** A JSON read that takes longer than this is given up with a clear error,
 *  not an endless spinner. The slowest read is the plan: one geocode, which
 *  the backend itself caps at 10 s. */
export const REQUEST_TIMEOUT_MS = 20_000;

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
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      cache: "no-store",
      headers: body === undefined ? undefined : { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  } catch (e) {
    if (e instanceof DOMException && e.name === "TimeoutError") {
      throw new HttpError(`${failure}: no answer in ${REQUEST_TIMEOUT_MS / 1000} s`, 0);
    }
    throw e;
  }
  if (!res.ok) {
    const detail = useDetail ? (await res.json().catch(() => null))?.detail : undefined;
    throw new HttpError(detail ?? `${failure}: ${res.status}`, res.status);
  }
  // A captive portal or a proxy can answer 200 with its own HTML page.
  if (!(res.headers.get("content-type") ?? "").includes("application/json")) {
    throw new HttpError(`${failure}: the answer was not JSON (is something between you and the API?)`, res.status);
  }
  return res.json();
}
