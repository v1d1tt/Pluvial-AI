/* Shown while a server page (the home stats, the queue, a case file) waits
   for the API. Plain words, same place on every page. */
export default function Loading() {
  return (
    <main className="flex-1 mx-auto w-full max-w-7xl px-5 sm:px-8 py-10">
      <p role="status" className="text-sm text-bone-dim">
        Loading…
      </p>
    </main>
  );
}
