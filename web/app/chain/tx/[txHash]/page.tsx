import ChainView from "@/components/ChainView";

export default async function ChainTxPage({ params }: { params: Promise<{ txHash: string }> }) {
  const { txHash } = await params;
  return <ChainView txHash={txHash} />;
}
