"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPost, errorMessage } from "@/lib/api";
import { fmtTime, RECALL_LEVELS, shortHash } from "@/lib/format";

type Lot = { lot_number: string; product_name?: string; gtin?: string; units: number };
type Recall = {
  id: number; lot_number: string; level: number; reason: string; document_no?: string;
  created_at_utc?: string; tx_hash?: string | null; affected_units?: number; block_number?: number | null;
};
type Report = {
  id: number; lot_number: string; level: number; reason: string; document_no?: string;
  created_at_utc?: string; tx_hash?: string | null; contract?: string; block_number?: number | null;
  total: number;
  by_location: { name?: string; gln: string; type?: string; count: number; by_status: Record<string, number> }[];
  units: { sgtin: string; serial: string; status: string; location_gln?: string; suspect?: boolean }[];
};

function StatusBadges({ byStatus }: { byStatus: Record<string, number> }) {
  return (
    <>
      {Object.keys(byStatus || {}).map((k) => {
        const cls = k === "RECALLED" ? "red" : k === "DISPENSED" ? "gray" : (k === "RECEIVED" || k === "VALID" ? "green" : "amber");
        return <span key={k} className={"badge " + cls} style={{ marginRight: 4 }}>{k} {byStatus[k]}</span>;
      })}
    </>
  );
}

export default function RecallsPage() {
  const [lots, setLots] = useState<Lot[]>([]);
  const [lot, setLot] = useState("");
  const [level, setLevel] = useState(2);
  const [reason, setReason] = useState("Phát hiện tạp chất trong lô");
  const [docNo, setDocNo] = useState("QĐ-01/2026");
  const [recalls, setRecalls] = useState<Recall[]>([]);
  const [report, setReport] = useState<Report | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const showReport = useCallback(async (id: number) => {
    try {
      setReport(await apiGet<Report>(`/api/recalls/${id}/report`));
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  const loadRecalls = useCallback(async (selectId?: number) => {
    try {
      const rs = await apiGet<Recall[]>("/api/recalls");
      setRecalls(rs);
      if (rs.length) await showReport(selectId || rs[0].id);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [showReport]);

  const loadLots = useCallback(async () => {
    try {
      const ls = await apiGet<Lot[]>("/api/lots");
      setLots(ls);
      if (ls.length && !ls.some((l) => l.lot_number === lot)) setLot(ls[0].lot_number);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [lot]);

  useEffect(() => {
    loadLots();
    loadRecalls();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const createRecall = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const out = await apiPost<Recall>("/api/recalls", {
        lot_number: lot, level: Number(level), reason: reason.trim(), document_no: docNo.trim(),
      });
      setResult(
        `✅ Đã phát hành thu hồi đợt #${out.id} · lô ${out.lot_number} · ${out.affected_units} serial chuyển RECALLED` +
        (out.tx_hash ? ` · TX ${out.tx_hash} (block ${out.block_number})` : "")
      );
      await loadRecalls(out.id);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="header">
        <div>
          <div className="kicker">ThuốcThật · Ứng phó sự cố</div>
          <h1>Thu hồi lô thuốc &amp; báo cáo theo cơ sở</h1>
          <div className="muted">Phát hành lệnh thu hồi lên <span className="mono">RecallRegistry</span> (Anvil) · toàn bộ serial chuyển <b>RECALLED</b> · chặn bán tại quầy · tổng hợp theo cơ sở.</div>
        </div>
      </div>

      {error && <div className="errbox">{error}</div>}

      <div className="card">
        <div className="card-head"><h2>Phát hành lệnh thu hồi</h2><span className="badge amber">Có hiệu lực ngay</span></div>
        <div className="form-grid">
          <label>Lô thuốc
            <select value={lot} onChange={(e) => setLot(e.target.value)}>
              {!lots.length && <option value="">Chưa có lô nào</option>}
              {lots.map((l) => (
                <option key={l.lot_number} value={l.lot_number}>
                  {l.lot_number} · {l.product_name || l.gtin} · {l.units} hộp
                </option>
              ))}
            </select>
          </label>
          <label>Mức thu hồi
            <select value={level} onChange={(e) => setLevel(Number(e.target.value))}>
              <option value={1}>1 · Tự nguyện</option>
              <option value={2}>2 · Theo quyết định</option>
              <option value={3}>3 · Khẩn cấp</option>
            </select>
          </label>
          <label>Lý do
            <input value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
          <label>Số văn bản
            <input value={docNo} onChange={(e) => setDocNo(e.target.value)} />
          </label>
          <button className="danger" onClick={createRecall} disabled={busy || !lot}>{busy ? "Đang phát hành…" : "Phát hành thu hồi"}</button>
        </div>
        {result && <div className="txbox" style={{ marginTop: 12 }}>{result}</div>}
      </div>

      <div className="card">
        <div className="card-head"><h2>Đợt thu hồi đã phát hành</h2><span className="badge gray">{recalls.length} đợt</span></div>
        {!recalls.length ? <div className="empty">Chưa có đợt thu hồi nào.</div> : (
          <div className="table-scroll">
            <table>
              <thead><tr><th>#</th><th>Lô</th><th>Mức</th><th>Lý do</th><th>Văn bản</th><th>Thời gian</th><th>TX on-chain</th><th></th></tr></thead>
              <tbody>
                {recalls.map((r) => (
                  <tr key={r.id}>
                    <td>#{r.id}</td>
                    <td><b>{r.lot_number}</b></td>
                    <td><span className={"badge " + (r.level === 1 ? "amber" : "red")}>{r.level} · {RECALL_LEVELS[r.level] || ""}</span></td>
                    <td>{r.reason}</td>
                    <td>{r.document_no || "—"}</td>
                    <td>{fmtTime(r.created_at_utc)}</td>
                    <td>{r.tx_hash ? <Link className="mono" href={`/chain/tx/${r.tx_hash}`} title={r.tx_hash}>{shortHash(r.tx_hash)} ↗</Link> : "—"}</td>
                    <td><button className="secondary" onClick={() => showReport(r.id)}>Xem báo cáo</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-head">
          <h2>Báo cáo thu hồi theo cơ sở</h2>
          <span className="badge green">{report ? `${report.total} serial · ${report.by_location.length} cơ sở` : "—"}</span>
        </div>
        {!report ? <div className="empty">Chọn một đợt thu hồi để xem báo cáo theo cơ sở.</div> : (
          <>
            <div className="txbox">
              <div><b>Đợt #{report.id}</b> · lô <b>{report.lot_number}</b> · mức {report.level} ({RECALL_LEVELS[report.level] || ""}) · {report.reason}</div>
              <div>Văn bản: {report.document_no || "—"} · Thời điểm: {fmtTime(report.created_at_utc)}</div>
              <div>
                TX thu hồi: {report.tx_hash
                  ? <Link href={`/chain/tx/${report.tx_hash}`}><span className="mono">{report.tx_hash}</span> ↗</Link>
                  : <span className="mono">Chưa ghi on-chain (không cấu hình chain)</span>}
                {report.contract ? <> · Hợp đồng: <span className="mono">{report.contract}</span></> : null}
                {report.block_number ? <> · block {report.block_number}</> : null}
              </div>
              <div>Tổng serial ảnh hưởng: <b>{report.total}</b> · toàn bộ đã chuyển trạng thái <b>RECALLED</b>.</div>
            </div>
            <div className="section-title" style={{ marginTop: 14 }}>Theo cơ sở</div>
            <div className="table-scroll">
              <table>
                <thead><tr><th>Cơ sở</th><th>GLN</th><th>Loại</th><th>Số serial</th><th>Trạng thái</th></tr></thead>
                <tbody>
                  {report.by_location.map((g) => (
                    <tr key={g.gln}>
                      <td><b>{g.name || "Không rõ"}</b></td>
                      <td className="mono">{g.gln}</td>
                      <td>{g.type || "—"}</td>
                      <td>{g.count}</td>
                      <td><StatusBadges byStatus={g.by_status} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="section-title" style={{ marginTop: 14 }}>Danh sách serial trong lô</div>
            <div className="table-scroll">
              <table>
                <thead><tr><th>SGTIN</th><th>Serial</th><th>Trạng thái</th><th>Cơ sở hiện tại</th></tr></thead>
                <tbody>
                  {report.units.map((u) => (
                    <tr key={u.sgtin}>
                      <td className="mono">{u.sgtin}</td>
                      <td><b>{u.serial}</b></td>
                      <td><StatusBadges byStatus={{ [u.status]: 1 }} />{u.suspect ? <> <span className="badge amber">nghi vấn</span></> : null}</td>
                      <td className="mono">{u.location_gln || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </>
  );
}
