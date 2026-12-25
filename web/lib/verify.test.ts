import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import path from "node:path";
import {
  cbvHashFromPrehash, recomputeRoot, sha256Hex, bytesToHex, hexToBytes, leafHash, nodeHash,
} from "./verify";

const vectorPath = path.resolve(__dirname, "../../tests/vectors/cbv_hash_openepcis.json");
const vector = JSON.parse(readFileSync(vectorPath, "utf-8"));

describe("CBV 2.0 vector (OpenEPCIS)", () => {
  const results: Array<{ "sha-256": string; prehash: string }> = vector.result;
  it("has at least 5 events with prehash", () => {
    expect(results.length).toBeGreaterThanOrEqual(5);
    for (const r of results) expect(r.prehash).toBeTruthy();
  });
  for (const [i, r] of results.entries()) {
    it(`event #${i + 1}: sha256(prehash) matches OpenEPCIS sha-256`, async () => {
      const expected = r["sha-256"];
      const got = await cbvHashFromPrehash(r.prehash);
      expect(got).toBe(expected);
    });
  }
});

describe("Merkle recomputation", () => {
  it("single leaf root equals leaf hash", async () => {
    const h = "0x" + "11".repeat(32);
    const root = await recomputeRoot(h, []);
    expect(root).toBe("0x" + bytesToHex(await leafHash(h)));
  });

  it("recomputes left/right branch correctly", async () => {
    const eventHash = "0x" + "aa".repeat(32);
    const a = await leafHash(eventHash);
    const b = hexToBytes("0x" + "bb".repeat(32));
    const c = hexToBytes("0x" + "cc".repeat(32));
    const ab = await nodeHash(a, b);
    const abc = "0x" + bytesToHex(await nodeHash(ab, c));
    const proofA = [
      { hash: "bb".repeat(32), pos: "right" as const },
      { hash: "cc".repeat(32), pos: "right" as const },
    ];
    expect(await recomputeRoot(eventHash, proofA)).toBe(abc);
    const proofA2 = [
      { hash: "bb".repeat(32), pos: "left" as const },
      { hash: "cc".repeat(32), pos: "right" as const },
    ];
    const ba = await nodeHash(b, a);
    const bac = "0x" + bytesToHex(await nodeHash(ba, c));
    expect(await recomputeRoot(eventHash, proofA2)).toBe(bac);
  });

  it("empty proof still yields a leaf hash", async () => {
    const h = "0x" + "12".repeat(32);
    expect(await recomputeRoot(h, [])).toBe("0x" + bytesToHex(await leafHash(h)));
  });
});

describe("text hash helper", () => {
  it("returns 64 hex chars", async () => {
    expect(await sha256Hex("thuốc thật")).toMatch(/^[0-9a-f]{64}$/);
  });
});
