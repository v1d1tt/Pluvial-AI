/** The replay player must give the same screen as the live run.
 *
 *  The fixture is a real saved run: the Brenham address run on recorded
 *  Mireye and Gemini replies, saved by the backend recorder and read back
 *  from GET /runs/{id} (the same JSON the "Export" button saves). It is
 *  written by `WRITE_RUN_FIXTURE=1 uv run pytest tests/test_saved_runs.py`.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { AnalysisPlan, StreamEvent } from "./address-types";
import { AnalysisState, initialState, reduce } from "./analysis-state";
import { dueUntil, paceForReading, ReplayPlayer, SavedRun } from "./replay";
import { streamEvents } from "./stream";
import fixture from "./__fixtures__/saved-run-brenham.json";

const run = fixture as unknown as SavedRun;

/** The same SSE text the backend sent, cut into odd-sized chunks so frames
 *  break across reads, as they do on a real connection. */
function sseResponse(events: StreamEvent[]): Response {
  const text = events.map((e) => `event: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`).join("");
  const bytes = new TextEncoder().encode(text);
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (let i = 0; i < bytes.length; i += 97) controller.enqueue(bytes.slice(i, i + 97));
      controller.close();
    },
  });
  return new Response(body, { status: 200 });
}

/** What AddressConsole does for a live run: plan, then running, then every
 *  streamed event, then not running. */
async function liveState(plan: AnalysisPlan, events: StreamEvent[]): Promise<AnalysisState> {
  vi.stubGlobal("fetch", vi.fn(async () => sseResponse(events)));
  let state = reduce(initialState(), { kind: "plan", plan });
  state = reduce(state, { kind: "running", running: true });
  for await (const event of streamEvents("/analyze/run?location_id=1", { method: "POST" })) {
    state = reduce(state, { kind: "event", event });
  }
  return reduce(state, { kind: "running", running: false });
}

/** What the saved-run screen does: the same steps, driven by the player. */
function replayState(saved: SavedRun, speed: number): AnalysisState {
  vi.useFakeTimers();
  let state = initialState();
  let ended = false;
  const player = new ReplayPlayer(saved.events, {
    onStart: () => {
      state = reduce(initialState(), { kind: "plan", plan: saved.plan! });
      state = reduce(state, { kind: "running", running: true });
    },
    onEvent: (event) => {
      state = reduce(state, { kind: "event", event });
    },
    onEnd: () => {
      state = reduce(state, { kind: "running", running: false });
      ended = true;
    },
  });
  player.setSpeed(speed);
  player.play();
  vi.advanceTimersByTime(saved.duration_ms / speed + 1000);
  expect(ended).toBe(true);
  return state;
}

/** Lane entries get a page-wide React key (`seq`) that differs between any
 *  two folds by design. Everything else must match exactly. */
function screen(state: AnalysisState) {
  return JSON.parse(JSON.stringify(state, (k, v) => (k === "seq" ? undefined : v)));
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("saved run replay", () => {
  it("the fixture is a finished run with its plan", () => {
    expect(run.status).toBe("done");
    expect(run.plan?.location_id).toBe(run.location_id);
    expect(run.events.at(-1)?.event.type).toBe("done");
  });

  it("gives the same final screen as the live stream", async () => {
    const events = run.events.map((e) => e.event);
    const live = await liveState(run.plan!, events);
    expect(live.finished).toBe(true);
    expect(live.lanes.foundation.ruling).not.toBeNull();

    for (const speed of [1, 8]) {
      expect(screen(replayState(run, speed))).toEqual(screen(live));
    }
  });
});

describe("player controls", () => {
  const events = [0, 1000, 2000, 3000].map((t_ms, i) => ({
    t_ms,
    event: { type: "stage", lane: "system", payload: { i }, lookups_spent: 0, seq: i + 1 } as StreamEvent,
  }));

  function player() {
    vi.useFakeTimers();
    const seen: number[] = [];
    const at = { cursorMs: 0 };
    const p = new ReplayPlayer(events, {
      onTick: (cursorMs) => (at.cursorMs = cursorMs),
      onStart: () => seen.splice(0),
      onEvent: (e) => seen.push((e.payload as { i: number }).i),
      onEnd: () => undefined,
    });
    return { p, seen, at };
  }

  it("dueUntil finds the first event not yet due", () => {
    expect(dueUntil(events, 0, 0)).toBe(1);
    expect(dueUntil(events, 1, 1999)).toBe(2);
    expect(dueUntil(events, 2, 5000)).toBe(4);
  });

  it("plays on time, pauses and goes on from where it stopped", () => {
    const { p, seen, at } = player();
    p.play();
    vi.advanceTimersByTime(1130); // between two 50 ms ticks
    expect(seen).toEqual([0, 1]);
    p.pause();
    expect(at.cursorMs).toBe(1130); // the time since the last tick counts
    vi.advanceTimersByTime(5000);
    expect(seen).toEqual([0, 1]);
    p.play();
    vi.advanceTimersByTime(1000);
    expect(seen).toEqual([0, 1, 2]);
  });

  it("speed makes time pass faster", () => {
    const { p, seen } = player();
    p.setSpeed(4);
    p.play();
    vi.advanceTimersByTime(800); // 3.2 s of run time
    expect(seen).toEqual([0, 1, 2, 3]);
  });

  it("restart plays again from the first event", () => {
    const { p, seen } = player();
    p.play();
    vi.advanceTimersByTime(2100);
    expect(seen).toEqual([0, 1, 2]);
    p.restart();
    vi.advanceTimersByTime(100);
    expect(seen).toEqual([0]);
  });
});

describe("paceForReading", () => {
  it("keeps the order and the events, and spaces a fast run so it can be read", () => {
    const paced = paceForReading(run.events);
    expect(paced.map((e) => e.event)).toEqual(run.events.map((e) => e.event));
    expect(run.duration_ms).toBeLessThan(1000);
    expect(paced[paced.length - 1].t_ms).toBeGreaterThan(20_000);
    for (let i = 1; i < paced.length; i++) expect(paced[i].t_ms).toBeGreaterThanOrEqual(paced[i - 1].t_ms);
  });

  it("keeps a recorded gap that is already long enough", () => {
    const [a, b] = run.events;
    const paced = paceForReading([
      { t_ms: 0, event: a.event },
      { t_ms: 60_000, event: b.event },
    ]);
    expect(paced[1].t_ms - paced[0].t_ms).toBe(60_000);
  });
});
