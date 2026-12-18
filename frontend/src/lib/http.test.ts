/** requestJson keeps the error messages the pages showed before it
 *  existed, and keeps the status so a page can tell 404 from a down API. */
import { afterEach, describe, expect, it, vi } from "vitest";

import { fetchLookup, fetchQueue, fetchVerdicts } from "./api";
import { getRun, planAnalysis } from "./address-api";
import { HttpError } from "./http";

function answer(status: number, body: unknown) {
  const fetchMock = vi.fn(
    async () => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe("requestJson", () => {
  it("returns the JSON body and never caches", async () => {
    const f = answer(200, { cards: [] });
    expect(await fetchQueue()).toEqual({ cards: [] });
    expect(f).toHaveBeenCalledWith("http://127.0.0.1:8811/queue", expect.objectContaining({ cache: "no-store" }));
  });

  it("names the route and status when it fails", async () => {
    answer(500, {});
    await expect(fetchVerdicts()).rejects.toThrow("GET /verdicts failed: 500");
  });

  it("uses the backend's detail where the page shows it", async () => {
    answer(404, { detail: "address not found" });
    const err = await fetchLookup("nowhere").catch((e) => e);
    expect(err).toBeInstanceOf(HttpError);
    expect(err.message).toBe("address not found");
    expect(err.status).toBe(404);
  });

  it("posts the plan as JSON", async () => {
    const f = answer(200, { location_id: 1 });
    await planAnalysis("1 Main St");
    expect(f).toHaveBeenCalledWith(
      "http://127.0.0.1:8811/analyze/plan",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ address: "1 Main St" }) }),
    );
  });

  it("refuses a 200 that is not JSON, such as a Wi-Fi login page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("<html>Sign in to Hotel Wi-Fi</html>", { status: 200, headers: { "content-type": "text/html" } })),
    );
    await expect(fetchQueue()).rejects.toThrow("GET /queue failed: the answer was not JSON");
  });

  it("gives up on a read that never answers", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new DOMException("timed out", "TimeoutError");
      }),
    );
    await expect(fetchQueue()).rejects.toThrow("GET /queue failed: no answer in 20 s");
  });

  it("says plainly when a saved run does not exist", async () => {
    answer(404, { detail: "saved run not found" });
    await expect(getRun(7)).rejects.toThrow("No saved run 7.");
  });
});
