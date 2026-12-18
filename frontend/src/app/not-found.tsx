import Link from "next/link";

export default function NotFound() {
  return (
    <main className="flex-1 mx-auto w-full max-w-3xl px-5 sm:px-8 py-20">
      <p className="eyebrow mb-3">Not found</p>
      <h1 className="display text-3xl sm:text-4xl text-bone">There is nothing at this address.</h1>
      <p className="mt-3 text-sm leading-relaxed text-bone-dim">
        The case or page you asked for does not exist, or it was removed.
      </p>
      <div className="mt-6 flex gap-3 text-sm">
        <Link href="/board" className="rounded border border-ground-700 px-4 py-2 text-bone hover:bg-ground-800">
          Go to the queue
        </Link>
        <Link href="/" className="rounded border border-ground-700 px-4 py-2 text-bone hover:bg-ground-800">
          Go to the home page
        </Link>
      </div>
    </main>
  );
}
