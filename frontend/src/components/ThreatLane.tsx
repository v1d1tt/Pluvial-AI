"use client";

import { LaneEntry, LaneState, Severity, Threat } from "@/lib/address-types";

export const THREAT_LABEL: Record<Threat, string> = {
  foundation: "Foundation",
  service_lines: "Service lines",
  subsidence: "Subsidence",
};

export const THREAT_MECHANISM: Record<Threat, string> = {
  foundation: "Shrink-swell, bedrock depth and the moisture trigger",
  service_lines: "Shrink-swell, erodibility and drainage",
  subsidence: "Erodibility, hydrologic group and karst",
};

/* `unresolved` is deliberately not styled as an absence. It is an assertive
   finding — no soil answer exists at these points — and greying it out would
   read as "we didn't get to this one". */
const SEVERITY_STYLE: Record<Severity, { dot: string; text: string; label: string }> = {
  high: { dot: "bg-oxide", text: "text-oxide-bright", label: "High" },
  elevated: { dot: "bg-ochre", text: "text-ochre", label: "Elevated" },
  low: { dot: "bg-moisture", text: "text-moisture", label: "Low" },
  unresolved: { dot: "bg-clay-light", text: "text-clay-light", label: "Unresolved" },
};

const STAGE_LABEL: Record<string, string> = {
  investigator: "Investigator building the case",
  skeptic: "Skeptic testing it",
  adjudicator: "Adjudicator ruling",
};

function EntryRow({
  entry,
  onHoverSample,
  onSelectSample,
}: {
  entry: LaneEntry;
  onHoverSample?: (id: number | null) => void;
  onSelectSample?: (id: number) => void;
}) {
  const ids = entry.sample_ids ?? (entry.sample_id != null ? [entry.sample_id] : []);

  if (entry.kind === "tool_call") {
    return (
      <li className="animate-rise flex items-baseline gap-2 py-1 text-[13.5px] text-bone-faint">
        <span aria-hidden className="text-moisture-deep">▸</span>
        <span className="data">{entry.text}</span>
        {entry.sample_id != null && <PointChip id={entry.sample_id} onSelectSample={onSelectSample} />}
      </li>
    );
  }

  if (entry.kind === "stage") {
    return (
      <li className="animate-rise pt-3 pb-1 text-[13px] font-medium text-moisture">
        {STAGE_LABEL[entry.text] ?? entry.text}
      </li>
    );
  }

  if (entry.kind === "veto") {
    return (
      <li className="animate-rise my-1.5 rounded border border-oxide/45 bg-oxide/10 p-2.5">
        <div className="flex items-center gap-2 text-[13.5px] text-oxide-bright">
          <span aria-hidden>✕</span>
          <span className="font-medium">{entry.text}</span>
        </div>
        {entry.detail && <p className="mt-1 text-[13.5px] leading-snug text-bone-dim">{entry.detail}</p>}
        {ids.length > 0 && (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {ids.map((id) => (
              <PointChip key={id} id={id} tone="veto" onSelectSample={onSelectSample} />
            ))}
          </div>
        )}
      </li>
    );
  }

  if (entry.kind === "message") {
    return (
      <li className="animate-rise my-1 border-l-2 border-ground-700 py-0.5 pl-2.5 text-[13.5px] leading-snug text-bone-dim">
        {entry.text}
      </li>
    );
  }

  if (entry.kind === "ruling") return null; // rendered as the lane's header

  const sideColor = entry.side === "skeptic" ? "border-ochre/50" : "border-moisture/50";
  return (
    <li
      className={`animate-rise my-1 border-l-2 ${sideColor} py-0.5 pl-2.5`}
      onMouseEnter={() => entry.sample_id != null && onHoverSample?.(entry.sample_id)}
      onMouseLeave={() => onHoverSample?.(null)}
    >
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="data text-[13.5px] text-bone">{entry.text}</span>
        {entry.sample_id != null ? (
          <PointChip id={entry.sample_id} onSelectSample={onSelectSample} />
        ) : (
          <span className="text-[12px] text-bone-faint">Regional</span>
        )}
      </div>
      {entry.detail && <p className="mt-0.5 text-[13.5px] leading-snug text-bone-dim">{entry.detail}</p>}
      {entry.source && (
        <p className="mt-0.5 text-[12px] text-bone-faint">Source: {entry.source}</p>
      )}
    </li>
  );
}

function PointChip({
  id,
  tone = "cited",
  onSelectSample,
}: {
  id: number;
  tone?: "cited" | "veto";
  onSelectSample?: (id: number) => void;
}) {
  const cls =
    tone === "veto"
      ? "border-oxide/50 text-oxide-bright"
      : "border-moisture/50 text-moisture";
  return (
    <button
      type="button"
      onClick={() => onSelectSample?.(id)}
      className={`data rounded border ${cls} px-1.5 py-px text-[11.5px] transition-colors hover:bg-ground-750`}
      title="Show this point's raw Mireye values"
    >
      Point {id}
    </button>
  );
}

export function ThreatLane({
  lane,
  isExpanded = true,
  onToggle,
  onHoverSample,
  onSelectSample,
}: {
  lane: LaneState;
  isExpanded?: boolean;
  onToggle?: () => void;
  onHoverSample?: (id: number | null) => void;
  onSelectSample?: (id: number) => void;
}) {
  const severity = lane.ruling ? SEVERITY_STYLE[lane.ruling.severity] : null;
  const bodyId = `lane-${lane.threat}`;

  /* An accordion, not a set of scroll boxes. The open lane shows the whole
     argument at its natural height and the page scrolls; a closed lane
     shows its ruling in two lines. Nothing is cut off inside a box. */
  return (
    <section className="border-b border-ground-700 last:border-b-0">
      <h3>
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={isExpanded}
          aria-controls={bodyId}
          className="flex w-full items-center gap-3 px-5 py-4 text-left transition-colors hover:bg-ground-850"
        >
          <span
            aria-hidden
            className={`text-[11px] text-bone-faint transition-transform duration-200 ${isExpanded ? "rotate-90" : ""}`}
          >
            ▶
          </span>
          <span className="flex-1">
            <span className="display block text-[17px] text-bone">{THREAT_LABEL[lane.threat]}</span>
            <span className="mt-0.5 block text-[13px] text-bone-faint">{THREAT_MECHANISM[lane.threat]}</span>
          </span>
          {severity ? (
            <span className={`flex items-center gap-1.5 text-[14px] font-medium ${severity.text}`}>
              <span className={`h-2 w-2 rounded-full ${severity.dot}`} aria-hidden />
              {severity.label}
            </span>
          ) : lane.stage ? (
            <span className="text-[13px] text-moisture">{STAGE_LABEL[lane.stage] ?? lane.stage}</span>
          ) : (
            <span className="text-[13px] text-bone-faint">Waiting</span>
          )}
        </button>
      </h3>

      {!isExpanded && lane.ruling && (
        <div className="px-5 pb-4 pl-[46px]">
          <p className="line-clamp-2 text-[13.5px] leading-snug text-bone-dim">{lane.ruling.explanation}</p>
        </div>
      )}

      <div id={bodyId} hidden={!isExpanded} className="px-5 pb-5 pl-[46px]">
        {lane.ruling && (
          <div className="mb-4 border-l-2 border-ground-700 pl-3.5">
            <p className="text-[14.5px] leading-relaxed text-bone">{lane.ruling.explanation}</p>

            {lane.ruling.unknowns.length > 0 && (
              <div className="mt-3">
                <p className="text-[13px] font-medium text-bone-dim">What is unknown</p>
                <ul className="mt-1 space-y-1">
                  {lane.ruling.unknowns.map((u, i) => (
                    <li key={i} className="text-[13.5px] leading-snug text-clay-light">
                      {u}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {lane.ruling.rejected_counter_argument && (
              <div className="mt-3">
                <p className="text-[13px] font-medium text-bone-dim">Counter-argument it rejected</p>
                <p className="mt-1 text-[13.5px] leading-snug text-bone-dim">
                  {lane.ruling.rejected_counter_argument}
                </p>
              </div>
            )}

            {lane.ruling.invalidation_condition && (
              <div className="mt-3">
                <p className="text-[13px] font-medium text-bone-dim">Reopens if</p>
                <p className="mt-1 text-[13.5px] leading-snug text-moisture">
                  {lane.ruling.invalidation_condition.plain_english}
                </p>
              </div>
            )}
          </div>
        )}

        {lane.entries.length === 0 ? (
          <p className="text-[13.5px] text-bone-faint">Waiting for the ground data.</p>
        ) : (
          <ul aria-label={`How the ${THREAT_LABEL[lane.threat].toLowerCase()} case was argued`}>
            {lane.entries.map((entry) => (
              <EntryRow
                key={entry.seq}
                entry={entry}
                onHoverSample={onHoverSample}
                onSelectSample={onSelectSample}
              />
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
