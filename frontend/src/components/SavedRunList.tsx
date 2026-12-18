"use client";

import Link from "next/link";

import { ApiError } from "@/components/ApiError";
import { useEffect, useState } from "react";

import { listRuns } from "@/lib/address-api";
import { SavedRunSummary } from "@/lib/replay";

export function formatDuration(ms: number): string {
  const s = Math.round(ms / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

const STATUS_CLASS: Record<SavedRunSummary["status"], string> = {
  done: "text-moisture",
  error: "text-oxide-bright",
  incomplete: "text-clay-light",
};

export function SavedRunList() {
  const [runs, setRuns] = useState<SavedRunSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listRuns().then(setRuns, (e) => setError(e instanceof Error ? e.message : "Could not load saved runs."));
  }, []);

  if (error) return <ApiError message={error} />;
  if (runs === null) return <p role="status" className="text-sm text-bone-dim">Loading…</p>;
  if (runs.length === 0)
    return (
      <p className="text-[13px] text-bone-dim">
        No saved runs yet. Run an address on the{" "}
        <Link href="/address" className="underline underline-offset-4">
          analyse page
        </Link>
        ; it is saved as it streams.
      </p>
    );

  return (
    <div className="overflow-x-auto rounded-lg border border-ground-700">
      <table className="w-full text-left text-[13px]">
        <thead className="bg-ground-850 text-bone-faint">
          <tr>
            <th className="px-3 py-2 font-normal">Address</th>
            <th className="px-3 py-2 font-normal">Run on</th>
            <th className="px-3 py-2 font-normal">Model</th>
            <th className="px-3 py-2 font-normal">Status</th>
            <th className="px-3 py-2 font-normal text-right">Lookups</th>
            <th className="px-3 py-2 font-normal text-right">Length</th>
            <th className="px-3 py-2" />
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.run_id} className="border-t border-ground-700">
              <td className="px-3 py-2 text-bone">{r.label || r.query_text}</td>
              <td className="data px-3 py-2 text-bone-dim">{formatDate(r.started_at)}</td>
              <td className="data px-3 py-2 text-bone-dim">{r.model}</td>
              <td className={`data px-3 py-2 ${STATUS_CLASS[r.status]}`}>{r.status}</td>
              <td className="data px-3 py-2 text-right tabular-nums text-bone-dim">{r.lookups_spent}</td>
              <td className="data px-3 py-2 text-right tabular-nums text-bone-dim">{formatDuration(r.duration_ms)}</td>
              <td className="px-3 py-2 text-right">
                <Link href={`/address?run=${r.run_id}`} className="text-bone underline underline-offset-4">
                  Play
                </Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
