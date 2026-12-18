/** The one way every page says the backend is down: what failed, and the
 *  command that starts it. */
export function ApiError({ message }: { message: string }) {
  return (
    <div role="alert" className="rounded border border-oxide/40 bg-oxide/10 px-4 py-3 text-sm text-oxide-bright">
      Can&apos;t reach the Pluvial-AI API ({message}). Start it with{" "}
      <code className="data">uv run python -m pluvial.cli serve</code>.
    </div>
  );
}
