/**
 * Client-side verification logic (WebCrypto): CBV 2.0 prehash hashing,
 * Merkle root recomputation, and eth_call anchoredAt(root) against a public RPC.
 * No server trust required.
 */
export type MerkleStep = { hash: string; pos: "left" | "right" };

export type Proof = {
  sgtin: string;
  unit_status: string;
  event_id: number;
  hash_kind: string;
  event_hash: string;
  prehash?: string | null;
  raw_json?: string | null;
  chain_hash?: string | null;
  chain_seq?: number | null;
  merkle_proof: MerkleStep[];
  root: string;
  selector: string;
  rpc_url: string;
  contract?: string;
  chain_id?: number;
  integrity?: { ok?: boolean; reason?: string; steps?: string[] };
  anchor: { tx_hash: string; event_count: number; created_at_utc: string };
  anchored_at_on_chain?: number | null;
};

const enc = new TextEncoder();

export function hexToBytes(hex: string): Uint8Array {
  const h = hex.replace(/^0x/, "");
  const out = new Uint8Array(h.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(h.substr(i * 2, 2), 16);
  return out;
}

export function bytesToHex(buf: ArrayBuffer | Uint8Array): string {
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export async function sha256(bytes: Uint8Array): Promise<Uint8Array> {
  return new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", bytes as BufferSource));
}

export async function sha256Hex(text: string): Promise<string> {
  return bytesToHex(await sha256(enc.encode(text)));
}

/** CBV 2.0 event hash from the prehash string: ni:///sha-256;<hex>?ver=CBV2.0 */
export async function cbvHashFromPrehash(prehash: string): Promise<string> {
  return "ni:///sha-256;" + (await sha256Hex(prehash)) + "?ver=CBV2.0";
}

export async function leafHash(eventHash: string): Promise<Uint8Array> {
  return sha256(enc.encode("leaf:" + eventHash));
}

export async function nodeHash(left: Uint8Array, right: Uint8Array): Promise<Uint8Array> {
  const data = new Uint8Array(5 + left.length + right.length);
  data.set(enc.encode("node:"), 0);
  data.set(left, 5);
  data.set(right, 5 + left.length);
  return sha256(data);
}

export async function recomputeRoot(eventHash: string, proof: MerkleStep[]): Promise<string> {
  let cur = await leafHash(eventHash);
  for (const step of proof) {
    const sib = hexToBytes(step.hash);
    cur = step.pos === "left" ? await nodeHash(sib, cur) : await nodeHash(cur, sib);
  }
  return "0x" + bytesToHex(cur);
}

export async function ethCall(rpcUrl: string, to: string, data: string): Promise<string> {
  const resp = await fetch(rpcUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "eth_call", params: [{ to, data }, "latest"] }),
  });
  const json = await resp.json();
  if (json.error) throw new Error(json.error.message || "RPC error");
  return json.result;
}

export async function anchoredAt(rpcUrl: string, contract: string, selector: string, root: string): Promise<number> {
  const data = selector + root.replace(/^0x/, "").padStart(64, "0");
  const raw = await ethCall(rpcUrl, contract, data);
  return Number(BigInt(raw && raw !== "0x" ? raw : "0x0"));
}

export type VerifyOutcome = {
  proof: Proof;
  integrityOk: boolean;
  cbvOk: boolean;
  cbvText: string;
  localRoot: string;
  localOk: boolean;
  anchoredAt: number;
  chainOk: boolean;
  rawPretty: string;
  overallOk: boolean;
};

export async function verifyProof(
  code: string,
  fetchImpl: typeof fetch = fetch,
  callImpl: (rpcUrl: string, contract: string, selector: string, root: string) => Promise<number> = anchoredAt,
): Promise<VerifyOutcome> {
  const resp = await fetchImpl("/api/proof?code=" + encodeURIComponent(code));
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(err.detail || "Không tìm thấy bằng chứng đã neo cho mã này");
  }
  const p: Proof = await resp.json();
  const integrityOk = !p.integrity || p.integrity.ok !== false;
  let cbvOk = true;
  let cbvText = "";
  if (p.hash_kind === "cbv" && p.prehash) {
    const got = await cbvHashFromPrehash(p.prehash);
    cbvOk = got === p.event_hash;
    cbvText = got;
  } else {
    cbvOk = integrityOk;
    cbvText = "Hash nội bộ (không có dịch vụ CBV): " + p.event_hash;
  }
  const localRoot = await recomputeRoot(p.event_hash, p.merkle_proof || []);
  const anchored = p.contract
    ? await callImpl(p.rpc_url, p.contract, p.selector, localRoot)
    : 0;
  const localOk = localRoot.toLowerCase() === p.root.toLowerCase();
  const chainOk = anchored > 0;
  let rawPretty = "";
  try {
    const obj = JSON.parse(p.raw_json || "");
    rawPretty =
      "Thời điểm: " + obj.eventTime + " · bước: " + (obj.bizStep || "") +
      " · địa điểm: " + ((obj.bizLocation && obj.bizLocation.id) || "") +
      " · sản phẩm: " + (obj.epcList ? obj.epcList.join(", ") : (obj.epcList || "")) +
      (obj.ilmd ? " · ILMD: " + JSON.stringify(obj.ilmd) : "");
  } catch {
    rawPretty = p.raw_json || "";
  }
  return {
    proof: p, integrityOk, cbvOk, cbvText, localRoot, localOk,
    anchoredAt: anchored, chainOk, rawPretty,
    overallOk: integrityOk && cbvOk && localOk && chainOk,
  };
}
