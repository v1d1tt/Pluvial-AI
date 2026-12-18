"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";

import { ChatComposer, ChatTurn, PendingQuote } from "@/components/ChatComposer";
import { GroundMap } from "@/components/GroundMap";
import { SampleInspector } from "@/components/SampleInspector";
import { THREAT_LABEL, ThreatLane } from "@/components/ThreatLane";
import { formatDate, formatDuration } from "@/components/SavedRunList";
import { chatConfirmPath, chatPath, fetchAnalysis, getRun, planAnalysis, runPath } from "@/lib/address-api";
import { HttpError } from "@/lib/http";
import { Threat, THREATS } from "@/lib/address-types";
import { AnalysisState, canRun, initialState, reduce, stoppedEarly } from "@/lib/analysis-state";
import { paceForReading, ReplayPlayer, ReplayStatus, SavedRun, SPEEDS } from "@/lib/replay";
import { streamEvents } from "@/lib/stream";

/* Every one of these has actually been run, and the note says what came
   back — including the ones that come back `unresolved`. Offering only the
   addresses that resolve well would make the coverage boundary look like an
   accident when a reviewer's own address hits it.

   Brenham is small-town Texas on real SSURGO soil. Bowling Green sits on
   Kentucky karst: the soil gate fires at all nine points and the rulings
   still land, because karst mapping is not SSURGO and survives the veto.
   Golden and Kingwood are the honest failure mode. */
const EXAMPLES = [
  { label: "Brenham, TX", value: "100 W Alamo St, Brenham, TX", note: "soil resolves at all 9 points" },
  { label: "Bowling Green, KY", value: "1001 College St, Bowling Green, KY", note: "karst; soil gate fires, rulings still land" },
  { label: "Golden, CO", value: "1200 Washington Ave, Golden, CO", note: "urban core; unresolved" },
  { label: "Kingwood, TX", value: "1000 Kingwood Drive, Kingwood, TX", note: "suburban but mapped Urban land" },
];

function LookupCounter({ spent, needed }: { spent: number; needed: number | null }) {
  return (
    <p className="flex items-baseline gap-1.5 text-[13px] text-bone-dim">
      <span className="data text-[15px] text-moisture tabular-nums">{spent}</span>
      {needed !== null ? <span>of {needed} lookups used</span> : <span>lookups used</span>}
    </p>
  );
}

/* The saved-run bar takes the place of the address box. The label says
   plainly that this is a recording, when it was made and with which model,
   so a replay is never mistaken for a live run. */
function ReplayBar({
  run,
  status,
  cursorMs,
  durationMs,
  speed,
  onPlayPause,
  onRestart,
  onSpeed,
}: {
  run: SavedRun;
  status: ReplayStatus;
  cursorMs: number;
  durationMs: number;
  speed: number;
  onPlayPause: () => void;
  onRestart: () => void;
  onSpeed: (speed: number) => void;
}) {
  const exportRun = () => {
    const blob = new Blob([JSON.stringify(run, null, 1)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `pluvial-run-${run.run_id}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };
  const button =
    "rounded border border-ground-700 px-3 py-1.5 text-[13px] text-bone transition-colors hover:bg-ground-800";
  return (
    <div className="border-b border-ground-700 bg-ground-900/95 px-5 py-4 sm:px-8">
      <div className="mx-auto flex w-full max-w-7xl flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-[15px] text-bone">{run.label || run.query_text}</p>
          <p className="mt-1 text-[13px] text-bone-dim">
            Saved run, recorded {formatDate(run.started_at)} with {run.model}
            {run.status !== "done" && <span className="text-clay-light"> ({run.status})</span>}.
            {durationMs > run.duration_ms && (
              <> The live run took {(run.duration_ms / 1000).toFixed(1)} s; this replay is slowed down so you can follow it.</>
            )}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={onPlayPause} className={button}>
            {status === "playing" ? "Pause" : status === "ended" ? "Play again" : "Play"}
          </button>
          <button type="button" onClick={onRestart} className={button}>
            Restart
          </button>
          <div role="group" aria-label="Speed" className="flex items-center gap-1">
            {SPEEDS.map((s) => (
              <button
                key={s}
                type="button"
                aria-pressed={speed === s}
                onClick={() => onSpeed(s)}
                className={`data rounded px-2 py-1.5 text-[12px] ${speed === s ? "bg-bone text-ground-900" : "text-bone-dim hover:text-bone"}`}
              >
                {s}×
              </button>
            ))}
          </div>
          <span className="data tabular-nums text-[12px] text-bone-faint">
            {formatDuration(Math.min(cursorMs, durationMs))} / {formatDuration(durationMs)}
          </span>
          <button type="button" onClick={exportRun} className={button}>
            Export JSON
          </button>
        </div>
      </div>
    </div>
  );
}

export function AddressConsole({ locationId, runId }: { locationId?: number; runId?: number }) {
  const router = useRouter();
  const [state, dispatch] = useReducer(reduce, undefined, initialState);
  const [savedRun, setSavedRun] = useState<SavedRun | null>(null);
  const [replay, setReplay] = useState<{ status: ReplayStatus; cursorMs: number; speed: number }>({
    status: "idle",
    cursorMs: 0,
    speed: 1,
  });
  const player = useRef<ReplayPlayer | null>(null);
  const [pacedMs, setPacedMs] = useState(0);
  const [address, setAddress] = useState("");
  const [planning, setPlanning] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [expandedLane, setExpandedLane] = useState<Threat>("foundation");
  const abort = useRef<AbortController | null>(null);
  /* Each plan request gets a number; only the newest one may land. Without
     it, a slow first plan that returns after a second one would replace
     the address the person typed last. */
  const planSeq = useRef(0);

  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [quote, setQuote] = useState<PendingQuote | null>(null);
  const [chatBusy, setChatBusy] = useState(false);
  /* One session per tab. Thread state lives in the server process keyed by
     this, and dies with it — nothing about an unconfirmed quote should
     outlive the conversation that produced it. */
  const sessionId = useRef<string>(
    typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : String(Date.now()),
  );
  const turnSeq = useRef(0);
  const pushTurn = useCallback((side: ChatTurn["side"], text: string) => {
    turnSeq.current += 1;
    setTurns((t) => [...t, { id: turnSeq.current, side, text }]);
  }, []);

  const plan = state.plan;

  /* Step one. Geocodes, lays out nine points, and asks Mireye what they
     cost. Spends nothing — there is no code path from here to a fetch. */
  const doPlan = useCallback(async (value: string) => {
    const q = value.trim();
    if (!q) return;
    abort.current?.abort();
    const mine = ++planSeq.current;
    setPlanning(true);
    setPlanError(null);
    setSelected(null);
    dispatch({ kind: "reset" });
    try {
      const fresh = await planAnalysis(q);
      if (mine === planSeq.current) dispatch({ kind: "plan", plan: fresh });
    } catch (e) {
      if (mine !== planSeq.current) return;
      setPlanError(
        e instanceof HttpError && e.status === 404
          ? "No US address matched that. Try adding a city and state."
          : e instanceof Error
            ? e.message
            : "Planning failed.",
      );
    } finally {
      if (mine === planSeq.current) setPlanning(false);
    }
  }, []);

  /* Step two, and the only thing in this interface that spends money. It
     runs because someone clicked it. */
  const doRun = useCallback(async () => {
    if (!plan) return;
    const controller = new AbortController();
    abort.current = controller;
    dispatch({ kind: "started" });
    try {
      for await (const event of streamEvents(runPath(plan.location_id), {
        method: "POST",
        signal: controller.signal,
      })) {
        dispatch({ kind: "event", event });
      }
      dispatch({ kind: "ended" });
    } catch (e) {
      // Stopped here (Stop, or a new plan): the run is cut off, not failed.
      if (controller.signal.aborted) dispatch({ kind: "ended" });
      else dispatch({ kind: "error", message: e instanceof Error ? e.message : "Run failed." });
    }
  }, [plan]);

  /* Stops reading the run. Lookups already sent are spent; the server
     saves what it streamed as an incomplete run. */
  const stopRun = useCallback(() => abort.current?.abort(), []);

  /* Chat events flow through the SAME reducer as the primary run, which is
     the point: a point fetched because someone asked a question in prose
     paints on the map exactly as one fetched from the address box. */
  const consumeStream = useCallback(
    async (path: string, body?: unknown) => {
      dispatch({ kind: "stream_opened" });
      for await (const event of streamEvents(path, { method: "POST", body })) {
        if (event.lane === "chat") {
          if (event.type === "message") {
            const side = (event.payload as { side?: string; text?: string }).side;
            pushTurn(side === "system" ? "system" : "assistant", String((event.payload as { text?: string }).text ?? ""));
          } else if (event.type === "tool_call") {
            pushTurn("tool", String((event.payload as { label?: string }).label ?? "working"));
          } else if (event.type === "error") {
            pushTurn("system", String((event.payload as { message?: string }).message ?? "failed"));
          }
          if (event.type === "done") {
            const handoff = event.payload as { handoff?: string; location_id?: number };
            if (handoff.handoff === "analyze_run" && handoff.location_id != null) {
              // A confirmed new address re-enters the primary flow: a clean
              // screen, the same run route, then the page for that address,
              // so the next chat turn is about it and not the old one.
              setSelected(null);
              dispatch({ kind: "reset" });
              dispatch({ kind: "started" });
              for await (const runEvent of streamEvents(runPath(handoff.location_id), { method: "POST" })) {
                dispatch({ kind: "event", event: runEvent });
              }
              dispatch({ kind: "ended" });
              router.replace(`/address?location=${handoff.location_id}`);
            }
          }
          continue;
        }
        if (event.type === "quote") {
          setQuote(event.payload as unknown as PendingQuote);
          continue;
        }
        dispatch({ kind: "event", event });
      }
    },
    [pushTurn, router],
  );

  const sendChat = useCallback(
    async (message: string) => {
      if (!plan) return;
      pushTurn("user", message);
      setChatBusy(true);
      setQuote(null);
      try {
        await consumeStream(chatPath(), {
          session_id: sessionId.current,
          location_id: plan.location_id,
          message,
        });
      } catch (e) {
        pushTurn("system", e instanceof Error ? e.message : "Chat failed.");
      } finally {
        setChatBusy(false);
      }
    },
    [plan, consumeStream, pushTurn],
  );

  const confirmQuote = useCallback(async () => {
    if (!quote) return;
    setChatBusy(true);
    const path = chatConfirmPath(sessionId.current, quote.pending_id);
    setQuote(null);
    try {
      await consumeStream(path);
    } catch (e) {
      pushTurn("system", e instanceof Error ? e.message : "Confirm failed.");
    } finally {
      setChatBusy(false);
    }
  }, [quote, consumeStream, pushTurn]);

  /* ?location=N reopens a finished analysis. A result you cannot return to
     is not much of a result — and it is also what makes the rulings, the
     map states and the chat survive a refresh mid-demo. */
  useEffect(() => {
    if (locationId == null) return;
    let cancelled = false;
    (async () => {
      try {
        const stored = await fetchAnalysis(locationId);
        if (!cancelled) {
          dispatch({ kind: "hydrate", stored });
          setAddress(stored.location.query_text);
        }
      } catch (e) {
        if (!cancelled) setPlanError(e instanceof Error ? e.message : "Could not load that analysis.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [locationId]);

  /* ?run=N plays a saved run. The player feeds the recorded events to the
     same reducer a live run uses, on their recorded schedule. Nothing here
     calls Mireye or a model: the run comes from the local backend's
     Postgres, so it plays with the internet off. */
  useEffect(() => {
    if (runId == null) return;
    let cancelled = false;
    (async () => {
      try {
        const run = await getRun(runId);
        if (cancelled) return;
        const events = paceForReading(run.events);
        setSavedRun(run);
        setPacedMs(events.length ? events[events.length - 1].t_ms : 0);
        const p = new ReplayPlayer(events, {
          onStart: () => {
            setSelected(null);
            dispatch(run.plan ? { kind: "plan", plan: run.plan } : { kind: "reset" });
            dispatch({ kind: "started" });
          },
          onEvent: (event) => dispatch({ kind: "event", event }),
          onEnd: () => dispatch({ kind: "ended" }),
          onTick: (cursorMs) => setReplay((r) => (r.cursorMs === cursorMs ? r : { ...r, cursorMs })),
          onStatus: (status) => setReplay((r) => ({ ...r, status })),
        });
        player.current = p;
        p.play();
      } catch (e) {
        if (!cancelled) setPlanError(e instanceof Error ? e.message : "Could not load that saved run.");
      }
    })();
    return () => {
      cancelled = true;
      player.current?.dispose();
      player.current = null;
    };
  }, [runId]);

  const replayControls = useMemo(() => {
    return {
      playPause: () => {
        const p = player.current;
        if (!p) return;
        if (p.playing) p.pause();
        else p.play();
      },
      restart: () => player.current?.restart(),
      speed: (speed: number) => {
        player.current?.setSpeed(speed);
        setReplay((r) => ({ ...r, speed }));
      },
    };
  }, []);

  const selectedSample = useMemo(
    () => state.samples.find((s) => s.sample_id === selected) ?? null,
    [state.samples, selected],
  );

  /* Distances, not coordinates. Mireye returns "how far to the nearest
     school", so a ring is the honest drawing and a pin would invent a
     position that was never in the data. */
  const consequences = useMemo(() => {
    const property = state.samples.find((s) => s.role === "property");
    const profile = property?.profile;
    if (!profile) return [];
    return [
      { label: "nearest school", key: "nearest_school_distance_m" },
      { label: "nearest hospital", key: "nearest_hospital_distance_m" },
    ]
      .map(({ label, key }) => ({ label, distance_m: Number(profile[key]?.value ?? NaN) }))
      .filter((c) => Number.isFinite(c.distance_m) && c.distance_m > 0);
  }, [state.samples]);

  const fetched = state.samples.filter((s) => s.profile).length;
  const usable = state.samples.filter((s) => s.soil_usable).length;

  /* Auto-expand a lane when its cascade starts (stage changes from null
     to a value). The user can still click any lane header to switch
     manually — this just follows the action when it moves. */
  useEffect(() => {
    for (const threat of THREATS) {
      if (state.lanes[threat].stage && !state.lanes[threat].ruling) {
        setExpandedLane(threat);
        break;
      }
    }
  }, [
    state.lanes.foundation.stage,
    state.lanes.service_lines.stage,
    state.lanes.subsidence.stage,
  ]);

  return (
    <div className="flex flex-1 flex-col">
      {/* ── a saved run, or the ask ──────────────────────────────────── */}
      {savedRun && (
        <ReplayBar
          run={savedRun}
          status={replay.status}
          cursorMs={replay.cursorMs}
          durationMs={pacedMs}
          speed={replay.speed}
          onPlayPause={replayControls.playPause}
          onRestart={replayControls.restart}
          onSpeed={replayControls.speed}
        />
      )}
      {runId != null && planError && (
        <p className="mx-auto mt-3 w-full max-w-7xl px-5 text-[13px] text-oxide-bright sm:px-8">{planError}</p>
      )}
      <div hidden={runId != null} className="border-b border-ground-700 bg-ground-900/95 px-5 py-4 sm:px-8">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            doPlan(address);
          }}
          className="mx-auto flex w-full max-w-7xl flex-col gap-2.5 sm:flex-row"
        >
          <label htmlFor="address" className="sr-only">
            Any US address
          </label>
          <input
            id="address"
            type="text"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
            placeholder="Any US address, with street, city and state"
            autoComplete="street-address"
            className="flex-1 rounded border border-ground-700 bg-ground-850 px-4 py-3 text-[15px] text-bone placeholder:text-bone-faint transition-colors duration-200 focus:border-moisture focus:outline-none"
          />
          <button
            type="submit"
            disabled={planning || !address.trim()}
            className="rounded bg-bone px-5 py-3 text-[14px] font-medium text-ground-900 transition-opacity duration-200 disabled:opacity-40"
          >
            {planning ? "Planning…" : "Plan the sample"}
          </button>
        </form>

        <div className="mx-auto mt-2.5 flex w-full max-w-7xl flex-wrap items-center gap-x-3 gap-y-1.5">
          <span className="text-[13px] text-bone-faint">Try</span>
          {EXAMPLES.map((ex) => (
            <button
              key={ex.value}
              type="button"
              title={ex.note}
              onClick={() => {
                setAddress(ex.value);
                doPlan(ex.value);
              }}
              className="text-[12.5px] text-bone-dim underline decoration-ground-700 underline-offset-4 transition-colors hover:text-bone"
            >
              {ex.label}
            </button>
          ))}
        </div>

        {planError && <p className="mx-auto mt-2 w-full max-w-7xl text-[13px] text-oxide-bright">{planError}</p>}
      </div>

      {/* ── the quote gate ───────────────────────────────────────────── */}
      {plan && runId == null && canRun(state) && (
        <div className="border-b border-ground-700 bg-ground-850 px-5 py-3.5 sm:px-8">
          <div className="mx-auto flex w-full max-w-7xl flex-wrap items-center justify-between gap-3">
            <div>
              <p className="text-[13.5px] text-bone">{plan.label}</p>
              <p className="data mt-0.5 text-[12px] text-bone-faint">
                {plan.n_points} points, {plan.n_fields} fields each.{" "}
                <span className="text-clay-light">
                  {plan.lookups_needed} lookups ({plan.lookups_left} of {plan.lookups_limit} left this month)
                </span>
                . Moisture from{" "}
                {plan.station.name} ({(plan.station.distance_m / 1000).toFixed(1)} km away)
              </p>
            </div>
            <button
              type="button"
              onClick={doRun}
              className="rounded bg-moisture px-5 py-2.5 text-[14px] font-medium text-ground-900 transition-opacity duration-200 hover:opacity-90"
            >
              Use {plan.lookups_needed} lookups & run
            </button>
          </div>
        </div>
      )}

      {/* ── a live run in progress ───────────────────────────────────── */}
      {runId == null && state.phase === "running" && (
        <div className="border-b border-ground-700 bg-ground-850 px-5 py-3 sm:px-8">
          <div className="mx-auto flex w-full max-w-7xl items-center justify-between gap-3">
            <p className="text-[13.5px] text-bone-dim">Running. You can stop it; lookups already sent stay used.</p>
            <button
              type="button"
              onClick={stopRun}
              className="rounded border border-ground-700 px-4 py-2 text-[13px] text-bone transition-colors hover:bg-ground-800"
            >
              Stop
            </button>
          </div>
        </div>
      )}

      {/* ── a run that stopped before its rulings ────────────────────── */}
      {runId == null && stoppedEarly(state) && (
        <div className="border-b border-ground-700 bg-ground-850 px-5 py-3.5 sm:px-8">
          <div className="mx-auto flex w-full max-w-7xl flex-wrap items-center justify-between gap-3">
            <p className="text-[13.5px] text-bone-dim">
              {state.phase === "failed"
                ? "This run stopped with an error before the rulings."
                : state.restored && fetched === 0
                  ? "This plan was never run."
                  : "This run stopped before the rulings."}{" "}
              A plan is fetched only once. Plan the address again: points already fetched come from
              the cache and use no lookups.
            </p>
            <button
              type="button"
              onClick={() => doPlan(address || plan?.query_text || "")}
              disabled={planning}
              className="rounded bg-bone px-5 py-2.5 text-[14px] font-medium text-ground-900 transition-opacity duration-200 disabled:opacity-40"
            >
              Plan again
            </button>
          </div>
        </div>
      )}

      {/* ── map + lanes ──────────────────────────────────────────────── */}
      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
        {/* ── sticky map column ─────────────────────────────────────── */}
        <div className="relative min-h-[380px] lg:sticky lg:top-0 lg:h-[calc(100dvh-57px)]">
          <GroundMap
            center={state.center}
            samples={state.samples}
            consequences={consequences}
            selectedSampleId={selected}
            onSelectSample={setSelected}
            cells={state.cells}
            cellBounds={state.cellBounds}
          />

          <div className="pointer-events-none absolute left-3 top-3 rounded border border-ground-700 bg-ground-900/95 px-3 py-2">
            {state.restored ? (
              <p className="text-[13px] text-bone-dim">Restored from the saved analysis</p>
            ) : (
              <LookupCounter spent={state.lookupsSpent} needed={plan?.lookups_needed ?? null} />
            )}
            {state.samples.length > 0 && (
              <p className="mt-1 text-[12px] text-bone-dim">
                {fetched} of {state.samples.length} points fetched, {usable} with soil data
              </p>
            )}
          </div>

          {selectedSample && (
            <div className="absolute bottom-3 left-3 right-3 max-h-[62%] sm:right-auto sm:w-[360px]">
              <SampleInspector sample={selectedSample} onClose={() => setSelected(null)} />
            </div>
          )}

          {!plan && (
            <div className="pointer-events-none absolute inset-x-0 bottom-6 flex justify-center px-5">
              <p className="max-w-md rounded border border-ground-700 bg-ground-900/95 px-4 py-3 text-center text-[13px] leading-snug text-bone-dim">
                Type an address. Nine points are planned around it and priced first. The ground
                is fetched only when you say so.
              </p>
            </div>
          )}
        </div>

        {/* ── lanes column ──────────────────────────────────────────── */}
        <div className="flex flex-col border-t border-ground-700 lg:border-l lg:border-t-0">
          <div className="px-5 py-4" aria-live="polite">
            {state.triage ? (
              <>
                <p className="text-[14px] font-medium text-bone">Triage: {state.triage.decision}</p>
                <p className="mt-1 text-[13.5px] leading-snug text-bone-dim">{state.triage.reason}</p>
              </>
            ) : state.systemLog.length > 0 ? (
              <p className="text-[13.5px] text-bone-dim">{state.systemLog[state.systemLog.length - 1].text}</p>
            ) : (
              <p className="text-[13.5px] text-bone-faint">
                Three arguments run here, one per threat: an investigator builds the case, a
                skeptic tests it, and an adjudicator rules.
              </p>
            )}
          </div>

          {state.error && (
            <p role="alert" className="border-t border-oxide/50 bg-oxide/10 px-5 py-3 text-[13.5px] text-oxide-bright">
              {state.error}
            </p>
          )}

          {/* One lane open at a time; the open one follows the argument. */}
          <div className="border-t border-ground-700">
            {THREATS.map((threat) => (
              <ThreatLane
                key={threat}
                lane={state.lanes[threat]}
                isExpanded={expandedLane === threat}
                onToggle={() => setExpandedLane(threat)}
                onSelectSample={setSelected}
              />
            ))}
          </div>
        </div>
      </div>

      {/* ── chat + summary (full width, below the map/lanes grid) ──── */}
      <div className="border-t border-ground-700 p-3 sm:p-5 lg:px-8">
        <div className="mx-auto max-w-4xl space-y-4">
          {runId == null && (
          <ChatComposer
            turns={turns}
            quote={quote}
            busy={chatBusy}
            disabled={state.phase !== "done"}
            onSend={sendChat}
            onConfirm={confirmQuote}
            onDismissQuote={() => setQuote(null)}
          />
          )}

          {state.phase === "done" && (
            <p className="text-center text-[13px] text-bone-dim">
              {THREATS.map((t) => `${THREAT_LABEL[t]}: ${state.lanes[t].ruling?.severity ?? "no ruling"}`).join(
                ", ",
              )}
              . {state.lookupsSpent} lookups used.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

export type { AnalysisState };
