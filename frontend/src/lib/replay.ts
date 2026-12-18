/** Saved runs and the replay player.
 *
 *  A saved run is the event stream of a past live run, each event with its
 *  time offset from the start. The player hands the events back on the same
 *  schedule (faster with `speed`), and the screen feeds them to the same
 *  reducer as a live run. So a replay cannot look different from the run it
 *  recorded: there is no second code path that draws it.
 */
import { AnalysisPlan, StreamEvent } from "./address-types";

export interface SavedEvent {
  t_ms: number;
  event: StreamEvent;
}

export interface SavedRunSummary {
  run_id: number;
  location_id: number;
  label: string;
  query_text: string;
  model: string;
  started_at: string;
  duration_ms: number;
  status: "done" | "error" | "incomplete";
  lookups_spent: number;
  n_events: number;
}

export interface SavedRun extends SavedRunSummary {
  /** The plan the live screen started from. Null only for a run whose plan
   *  was made before plans were saved. */
  plan: AnalysisPlan | null;
  events: SavedEvent[];
}

export const SPEEDS = [1, 2, 4, 8] as const;

/** The least time, in ms, a person needs to take in each kind of event.
 *  A run recorded on cached replies can finish in under half a second;
 *  played on its own clock, the whole argument is over before anyone can
 *  read it. */
const READ_GAP_MS: Partial<Record<StreamEvent["type"], number>> = {
  location: 300,
  sample_planned: 80,
  stage: 400,
  point_profiled: 250,
  triage: 1500,
  tool_call: 300,
  claim: 350,
  veto: 900,
  message: 1600,
  ruling: 1800,
  done: 400,
};

/** The same events, in the same order, spaced so each one can be read.
 *  A recorded gap that is already long enough is kept as it was, so a
 *  slow live run plays on its real clock. Only gaps that are too short to
 *  read are stretched. */
export function paceForReading(events: SavedEvent[]): SavedEvent[] {
  let prevIn = 0;
  let prevOut = 0;
  return events.map(({ t_ms, event }) => {
    const gap = Math.max(t_ms - prevIn, READ_GAP_MS[event.type] ?? 0);
    prevIn = t_ms;
    prevOut += gap;
    return { t_ms: prevOut, event };
  });
}

/** Index of the first event after `from` that is not yet due at `cursorMs`. */
export function dueUntil(events: SavedEvent[], from: number, cursorMs: number): number {
  let i = from;
  while (i < events.length && events[i].t_ms <= cursorMs) i += 1;
  return i;
}

/** The player's state, as one value:
 *
 *    idle     made, not played yet
 *    playing  the timer runs
 *    paused   stopped part way; play() goes on from the same point
 *    ended    every event is out; play() starts again from the top
 */
export type ReplayStatus = "idle" | "playing" | "paused" | "ended";

export interface ReplayHandlers {
  /** Called before the first event, and again on restart: reset the screen. */
  onStart: () => void;
  onEvent: (event: StreamEvent) => void;
  onEnd: () => void;
  /** Run time reached, in ms, after each tick. */
  onTick?: (cursorMs: number) => void;
  /** Called on every status change, so the screen never has to ask. */
  onStatus?: (status: ReplayStatus) => void;
}

export class ReplayPlayer {
  private index = 0;
  private cursorMs = 0;
  private speed = 1;
  private last = 0;
  private _status: ReplayStatus = "idle";
  private timer: ReturnType<typeof setInterval> | null = null;

  constructor(
    private readonly events: SavedEvent[],
    private readonly handlers: ReplayHandlers,
    private readonly tickMs = 50,
  ) {}

  get status(): ReplayStatus {
    return this._status;
  }

  get playing(): boolean {
    return this._status === "playing";
  }

  get ended(): boolean {
    return this._status === "ended";
  }

  play(): void {
    if (this._status === "playing") return;
    if (this._status === "ended") {
      this.restart();
      return;
    }
    if (this._status === "idle") this.handlers.onStart();
    this.last = Date.now();
    this.timer = setInterval(() => this.tick(), this.tickMs);
    this.setStatus("playing");
    this.tick();
  }

  pause(): void {
    if (this._status !== "playing") return;
    this.tick();
    if (this._status !== "playing") return; // that tick reached the end
    this.stop();
    this.setStatus("paused");
  }

  setSpeed(speed: number): void {
    if (this.playing) this.tick(); // time so far counts at the old speed
    this.speed = speed;
  }

  restart(): void {
    this.stop();
    this.index = 0;
    this.cursorMs = 0;
    this._status = "idle";
    this.play();
  }

  /** Stop the timer for good, for example when the screen unmounts. */
  dispose(): void {
    this.stop();
  }

  private stop(): void {
    if (this.timer !== null) clearInterval(this.timer);
    this.timer = null;
  }

  private setStatus(status: ReplayStatus): void {
    if (status === this._status) return;
    this._status = status;
    this.handlers.onStatus?.(status);
  }

  private tick(): void {
    const now = Date.now();
    this.cursorMs += (now - this.last) * this.speed;
    this.last = now;
    const end = dueUntil(this.events, this.index, this.cursorMs);
    while (this.index < end) {
      this.handlers.onEvent(this.events[this.index].event);
      this.index += 1;
    }
    this.handlers.onTick?.(this.cursorMs);
    if (this.index >= this.events.length) {
      this.stop();
      this.setStatus("ended");
      this.handlers.onEnd();
    }
  }
}
