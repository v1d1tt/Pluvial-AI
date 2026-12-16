import { AddressConsole } from "@/components/AddressConsole";

export const metadata = {
  title: "Pluvial-AI — what the ground will do to this address",
  description:
    "Enter any US address. Real ground data is fetched live from Mireye and three pairs of agents argue over it, with every claim anchored to a sampled point on the map.",
};

export default async function AddressPage({
  searchParams,
}: {
  searchParams: Promise<{ location?: string; run?: string }>;
}) {
  const { location, run } = await searchParams;
  const locationId = location ? Number(location) : undefined;
  const runId = run ? Number(run) : undefined;
  return (
    <AddressConsole
      locationId={Number.isFinite(locationId) ? locationId : undefined}
      runId={Number.isInteger(runId) ? runId : undefined}
    />
  );
}
