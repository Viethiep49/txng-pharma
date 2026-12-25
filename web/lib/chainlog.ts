export const TOPIC_ROOT = "0x73017acd7b7f62d45922eea14106126ad6b11190a6f195dffa1704185250e7fa";
export const TOPIC_DEVICE = "0x5322ac385b06ef5e9610a503e480f11810f61247a8a83245de4bed3d8a96305e";
export const TOPIC_RECALL = "0x1bc295942ff9da0d79cac722d74e0ac5c3935bde3bffa42e75c4e33bdf602f69";

export type DecodedEvent =
  | { type: "RootAnchored"; id: number; root: string; submitter: string; event_count: number }
  | { type: "DeviceRegistered"; device_id: string; pub_key_hash: string; owner: string; metadata: string }
  | { type: "RecallPublished"; id: number; lot_hash: string; level: number; issuer: string; reason: string; document_no: string }
  | { type: "Không giải mã được"; error: string; raw_data: string };

function strip0x(s: string): string {
  return String(s || "").replace(/^0x/i, "");
}
export function hexToBytes(hex: string): Uint8Array {
  const h = strip0x(hex || "");
  const out = new Uint8Array(h.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(h.substr(i * 2, 2), 16);
  return out;
}
export function readUint(bytes: Uint8Array, offset: number): bigint {
  if (offset + 32 > bytes.length) throw new Error("Dữ liệu log quá ngắn");
  let n = 0n;
  for (let i = 0; i < 32; i++) n = (n << 8n) | BigInt(bytes[offset + i]);
  return n;
}
export function decodeAbiString(bytes: Uint8Array, offsetRaw: bigint | number): string {
  const offset = Number(offsetRaw);
  const len = Number(readUint(bytes, offset));
  const start = offset + 32;
  if (start + len > bytes.length) throw new Error("Chuỗi ABI vượt quá dữ liệu");
  return new TextDecoder().decode(bytes.slice(start, start + len));
}
function topicAddress(t: string): string {
  return "0x" + String(t || "").slice(-40).toLowerCase();
}
function topicHex(t: string): string {
  return "0x" + strip0x(t).toLowerCase();
}

export function decodeLog(log: { topics?: string[]; data?: string }): DecodedEvent | null {
  try {
    const topics = log.topics || [];
    if (!topics.length) return null;
    const topic0 = topicHex(topics[0]);
    const data = hexToBytes(log.data || "0x");
    if (topic0 === TOPIC_ROOT) {
      return {
        type: "RootAnchored",
        id: parseInt(topics[1], 16),
        root: "0x" + strip0x(topics[2]).slice(-64),
        submitter: topicAddress(topics[3]),
        event_count: Number(readUint(data, 0)),
      };
    }
    if (topic0 === TOPIC_DEVICE) {
      const offset = readUint(data, 0);
      return {
        type: "DeviceRegistered",
        device_id: "0x" + strip0x(topics[1]).slice(-64),
        pub_key_hash: "0x" + strip0x(topics[2]).slice(-64),
        owner: topicAddress(topics[3]),
        metadata: decodeAbiString(data, offset),
      };
    }
    if (topic0 === TOPIC_RECALL) {
      const reasonOffset = readUint(data, 32);
      const docOffset = readUint(data, 64);
      return {
        type: "RecallPublished",
        id: parseInt(topics[1], 16),
        lot_hash: "0x" + strip0x(topics[2]).slice(-64),
        level: Number(readUint(data, 0)),
        issuer: topicAddress(topics[3]),
        reason: decodeAbiString(data, reasonOffset),
        document_no: decodeAbiString(data, docOffset),
      };
    }
    return null;
  } catch (e) {
    return { type: "Không giải mã được", error: (e as Error).message, raw_data: log.data || "" };
  }
}

export function eventSummary(ev: DecodedEvent | null | undefined): string {
  if (!ev) return "";
  if (ev.type === "RootAnchored") return `#${ev.id} · eventCount ${ev.event_count} · root ${ev.root.slice(0, 12)}…`;
  if (ev.type === "DeviceRegistered") return `thiết bị ${ev.device_id.slice(0, 14)}… · ${ev.metadata}`;
  if (ev.type === "RecallPublished") return `#${ev.id} · mức ${ev.level} · ${ev.reason} · VB ${ev.document_no}`;
  return ev.error || ev.type;
}
