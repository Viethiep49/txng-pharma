"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/api";
import { verifyProof, type VerifyOutcome } from "@/lib/verify";

export default function VerifyPage() {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ cls: string; big: string; sub: string }>({
    cls: "idle", big: "Nhập mã để bắt đầu", sub: "Bằng chứng sẽ được tính lại ngay trên máy của bạn.",
  });
  const [out, setOut] = useState<VerifyOutcome | null>(null);

  const runVerify = useCallback(async (value: string) => {
    if (!value.trim()) return;
    setBusy(true);
    setStatus({ cls: "idle", big: "Đang kiểm chứng…", sub: "Đang lấy nhánh Merkle và đọc hợp đồng." });
    try {
      const res = await verifyProof(value.trim());
      setOut(res);
      if (!res.integrityOk) {
        setStatus({
          cls: "bad", big: "❌ Dữ liệu đã bị sửa sau khi neo",
          sub: "Máy chủ băm lại raw_json và phát hiện không khớp: " + ((res.proof.integrity?.steps || [res.proof.integrity?.reason || ""]).join("; ")),
        });
      } else if (res.overallOk) {
        setStatus({
          cls: "ok", big: "✅ Đã đối chiếu blockchain",
          sub: "Cả 3 bước đều khớp: prehash CBV, Merkle root trình duyệt tự tính, và hợp đồng đã neo root. Bản ghi không bị sửa.",
        });
      } else {
        setStatus({
          cls: "bad", big: "❌ Không khớp",
          sub: !res.cbvOk
            ? "sha256(prehash) không khớp mã băm CBV đã lưu — prehash hoặc event_hash đã bị sửa."
            : (res.localOk
              ? "Root tự tính khớp bằng chứng nhưng KHÔNG khớp root trên blockchain — dữ liệu đã bị sửa hoặc neo sai."
              : "Root tự tính từ nhánh Merkle không khớp root đã neo — bằng chứng không hợp lệ."),
        });
      }
    } catch (e) {
      setOut(null);
      setStatus({ cls: "bad", big: "⚠️ Lỗi kiểm chứng", sub: errorMessage(e) });
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    const urlCode = new URLSearchParams(window.location.search).get("code");
    if (urlCode) {
      setCode(urlCode);
      runVerify(urlCode);
    }
  }, [runVerify]);

  const p = out?.proof;
  const chainLink = p ? (
    p.chain_id === 11155111
      ? <a href={`https://sepolia.etherscan.io/tx/${p.anchor.tx_hash}`} target="_blank" rel="noopener noreferrer">Xem giao dịch trên Sepolia Etherscan ↗</a>
      : p.chain_id === 1
        ? <a href={`https://etherscan.io/tx/${p.anchor.tx_hash}`} target="_blank" rel="noopener noreferrer">Xem giao dịch trên Etherscan ↗</a>
        : <>Mạng blockchain mô phỏng cục bộ (Anvil, chainId {p.chain_id}) — <Link href={`/chain/tx/${p.anchor.tx_hash}`}>Xem giao dịch trên chain ↗</Link> <span className="mono">{p.anchor.tx_hash}</span></>
  ) : null;

  return (
    <>
      <div className="header">
        <div>
          <div className="kicker">ThuốcThật · Kiểm chứng độc lập</div>
          <h1>Tự kiểm bằng chứng trên blockchain</h1>
          <div className="muted">Trình duyệt tự kiểm 3 bước: băm lại prehash theo CBV 2.0, tính lại Merkle root, rồi tự đọc hợp đồng qua RPC công khai. Không cần tin máy chủ.</div>
        </div>
      </div>

      <div className="card">
        <div className="row">
          <input
            style={{ flex: 1, minWidth: 220 }}
            aria-label="Mã hộp thuốc cần kiểm chứng"
            placeholder="Nhập mã hộp thuốc (SGTIN URN hoặc GS1 Digital Link)"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") runVerify(code); }}
          />
          <button onClick={() => runVerify(code)} disabled={busy}>{busy ? "Đang kiểm chứng…" : "Kiểm chứng"}</button>
        </div>
      </div>

      <div className="status" data-testid="verify-status" role="status">
        <div className="big">{status.big}</div>
        <div className="muted">{status.sub}</div>
      </div>

      {out && p && (
        <>
          <div className="card">
            <div className="kv">
              <div><b>Mã:</b> {p.sgtin}</div>
              <div><b>Trạng thái hiện tại:</b> {p.unit_status}</div>
              <div><b>Sự kiện được bảo chứng:</b> #{p.event_id} · loại hash {p.hash_kind}</div>
              <div><b>Nhánh Merkle:</b> {p.merkle_proof.length} bước · batch {p.anchor.event_count} sự kiện · neo lúc {p.anchor.created_at_utc}</div>
              <div><b>Hợp đồng:</b> <span className="mono">{p.contract || "—"}</span></div>
              <div>{chainLink}</div>
            </div>
          </div>

          <div className="grid2 equal">
            <div className="card">
              <h2>1 · Băm lại prehash (CBV 2.0) <span className="tag badge">WebCrypto SHA-256</span></h2>
              <div className="mono">{(out.cbvOk ? "✅ " : "❌ ") + out.cbvText}</div>
            </div>
            <div className="card">
              <h2>2 · Trình duyệt tính lại Merkle root <span className="tag badge">WebCrypto SHA-256</span></h2>
              <div className="mono">{(out.localOk ? "✅ " : "❌ ") + out.localRoot}</div>
            </div>
            <div className="card" style={{ gridColumn: "1 / -1" }}>
              <h2>3 · Đọc hợp đồng qua RPC công khai <span className="tag badge">eth_call anchoredAt(root)</span></h2>
              <div className="mono">
                {out.chainOk
                  ? `✅ Đã neo lúc ${new Date(out.anchoredAt * 1000).toLocaleString("vi-VN")} (block time ${out.anchoredAt})`
                  : "❌ Hợp đồng chưa từng ghi nhận root này"}
              </div>
            </div>
          </div>

          <div className="card">
            <div className="muted">
              <div><b>Hash sự kiện (SHA-256):</b> <span className="mono">{p.event_hash}</span></div>
              <div><b>Prehash (chuỗi đã băm, đọc được):</b> <span className="mono">{p.prehash || "(không có — hash nội bộ)"}</span></div>
              <div><b>Dữ liệu gốc đã băm:</b> {out.rawPretty}</div>
              <div><b>Kiểm toàn vẹn raw_json:</b> {out.integrityOk ? "✅ khớp" : "❌ " + (p.integrity?.reason || "dữ liệu đã bị sửa")}</div>
              <div><b>Chain hash:</b> <span className="mono">{p.chain_hash}</span> (seq {p.chain_seq})</div>
            </div>
          </div>
        </>
      )}
    </>
  );
}
