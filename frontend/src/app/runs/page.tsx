import { SavedRunList } from "@/components/SavedRunList";

export const metadata = {
  title: "Saved runs — Pluvial-AI",
  description: "Every live run is saved and can be played back with no internet and no keys.",
};

export default function RunsPage() {
  return (
    <main className="flex-1 mx-auto w-full max-w-5xl px-5 sm:px-8 py-10">
      <header className="mb-8">
        <p className="eyebrow mb-3">Saved runs</p>
        <h1 className="display text-3xl sm:text-4xl text-bone">Play back a past run</h1>
        <p className="mt-3 text-sm leading-relaxed text-bone-dim">
          Every live run is saved as it streams. A saved run plays on the same screen as a live
          one, with no internet and no keys, and uses no lookups.
        </p>
      </header>
      <SavedRunList />
    </main>
  );
}
