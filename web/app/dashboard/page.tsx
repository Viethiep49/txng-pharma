"use client";

import { useCallback, useEffect, useState } from "react";
import ConveyorChart from "@/components/ConveyorChart";
import { apiGet, errorMessage } from "@/lib/api";
import { bizStepLabel, fmtTime, shortHash } from "@/lib/format";

type Alert = { rule: string; severity?: string; message?: string; sgtin?: string; created_at_utc?: string };
type ToastEvent = { id: number; biz_step?: string; disposition?: string; event_time_utc?: string; where_name?: string; where_gln?: string; lot_number?: string; anchor_id?: number | null };
type Anchor = { id: number; merkle_root: string; tx_hash: string; event_count: number; created_at_utc: string };
type ReadyRow = { nhom: string; muc: string; diem: number; bang_chung: string };
type Dashboard = {
  counts: Record<string, number>;
  ai: { points?: { time?: string; reject_rate?: number; ewma?: number; anomaly?: boolean }[]; alerts?: { rule: string; severity?: string; rule_signal?: string; ewma_z?: number; time?: string; metrics?: { reject_rate?: number } }[] };
  alerts: Alert[]; recent_events: ToastEvent[]; anchors: Anchor[];
};

export default function DashboardPage() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [readiness, setReadiness] = useState<{ overall: number; rows: ReadyRow[] } | null>(null);
  const [live, setLive] = useState("● Đang tải…");
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const d = await apiGet<Dashboard>("/api/dashboard");
      setData(d);
      setError(null);
      setLive("● Cập nhật " + new Date().toLocaleTimeString("vi-VN", { hour12: false }));
      try {
        setReadiness(await apiGet("/api/readiness"));
      } catch {
        setReadiness(null);
      }
    } catch (e) {
      setError(errorMessage(e));
      setLive("● Mất kết nối API");
    }
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load]);

  const c = data?.counts || {};
  const alerts = data?.alerts || [];
  const aiAlerts = data?.ai?.alerts || [];

  return (
    <>
      <div className="header">
        <div>
          <div className="kicker">ThuốcThật · Trung tâm điều hành</div>
          <h1>Dây chuyền, chuỗi cung ứng &amp; cảnh báo</h1>
          <div className="muted">Dữ liệu thật từ API <span className="mono">/api/dashboard</span> · EPCIS, neo Merkle on-chain, AI phát hiện bất thường dây chuyền.</div>
        </div>
        <div className="row">
          <span className="live" style={{ color: "var(--muted)", fontSize: 12, fontWeight: 700 }}>{live}</span>
          <button className="secondary" onClick={load}>↻ Làm mới</button>
        </div>
      </div>

      {error && <div className="errbox">{error}</div>}

      <div className="kpi-grid">
        <div className="kpi"><div className="num" data-testid="k-events">{data ? c.events : "—"}</div><div className="lbl">Sự kiện EPCIS</div></div>
        <div className="kpi"><div className="num">{data ? c.units : "—"}</div><div className="lbl">Serial hộp thuốc</div></div>
        <div className="kpi ok"><div className="num">{data ? c.anchors : "—"}</div><div className="lbl">Lần neo Merkle on-chain</div></div>
        <div className="kpi warn"><div className="num">{data ? c.alerts : "—"}</div><div className="lbl">Cảnh báo đã ghi</div></div>
        <div className="kpi"><div className="num">{data ? c.recalls : "—"}</div><div className="lbl">Đợt thu hồi lô</div></div>
      </div>

      <div className="card">
        <div className="card-head">
          <h2>Bảng mức sẵn sàng tuân thủ</h2>
          <span className="badge">{readiness ? `Tổng hợp ${readiness.overall}%` : "—"}</span>
        </div>
        {readiness ? (
          <div className="table-scroll">
            <table>
              <thead><tr><th>Hạng mục</th><th>Mức</th><th>Điểm</th><th>Bằng chứng / ghi chú</th></tr></thead>
              <tbody>
                {readiness.rows.map((r) => (
                  <tr key={r.nhom}>
                    <td><b>{r.nhom}</b></td>
                    <td><span className={"badge " + (r.diem >= 100 ? "green" : r.diem >= 60 ? "amber" : "red")}>{r.muc}</span></td>
                    <td>{r.diem}%</td>
                    <td>{r.bang_chung}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <div className="empty">Đang đánh giá mức sẵn sàng…</div>}
        <div className="muted" style={{ marginTop: 8 }}>Đánh giá từ dữ liệu thật trong DB, cấu hình .env và thành phần đã cài; không phải chứng nhận tuân thủ chính thức.</div>
      </div>

      <div className="grid2">
        <div className="card">
          <div className="card-head">
            <h2>Tín hiệu dây chuyền đóng gói · AI (EWMA + Isolation Forest)</h2>
            <span className="badge">{aiAlerts.length} cảnh báo AI</span>
          </div>
          <div className="legend">
            <span><i className="dot" style={{ background: "#993022" }}></i> Tỉ lệ hộp bị loại (%)</span>
            <span><i className="dot" style={{ background: "#2f4b8f" }}></i> EWMA</span>
            <span><i className="dot" style={{ background: "#8a5a10" }}></i> Điểm bất thường</span>
            <span><i className="dot" style={{ background: "#9aa0ad" }}></i> Ngưỡng 3× nền</span>
          </div>
          {data ? <ConveyorChart ai={data.ai} /> : <div className="empty">Đang tải biểu đồ…</div>}
        </div>

        <div className="card">
          <div className="card-head"><h2>Cảnh báo gần đây</h2><span className="badge red">{alerts.length || aiAlerts.length}</span></div>
          {!alerts.length && !aiAlerts.length && <div className="empty">Chưa có cảnh báo.</div>}
          {alerts.map((a, i) => (
            <div className="alert-item" key={i}>
              <span className={"badge " + (a.severity === "high" || a.severity === "critical" ? "red" : a.severity === "medium" ? "amber" : "gray")}>{a.rule}</span>
              <div className="body">
                <div className="title">{a.message || "Cảnh báo"}</div>
                <div className="msg">{a.sgtin ? <><span className="mono">{a.sgtin}</span> · </> : null}{fmtTime(a.created_at_utc)}</div>
              </div>
            </div>
          ))}
          {!alerts.length && aiAlerts.map((a, i) => (
            <div className="alert-item" key={i}>
              <span className="badge amber">{a.rule}</span>
              <div className="body">
                <div className="title">Tín hiệu dây chuyền bất thường</div>
                <div className="msg">{a.rule_signal || ""}<br />tỉ lệ loại {a.metrics ? Number(a.metrics.reject_rate).toFixed(1) : "?"}% · EWMA {a.ewma_z ?? "?"}σ · {fmtTime(a.time)}</div>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="grid2 equal">
        <div className="card">
          <div className="card-head"><h2>Sự kiện EPCIS gần nhất</h2><span className="badge gray">12 mới nhất</span></div>
          {data?.recent_events?.length ? (
            <div className="table-scroll">
              <table>
                <thead><tr><th>Thời gian</th><th>Bước</th><th>Vị trí</th><th>Lô</th><th>Neo</th></tr></thead>
                <tbody>
                  {data.recent_events.map((e) => (
                    <tr key={e.id}>
                      <td>{fmtTime(e.event_time_utc)}</td>
                      <td>{bizStepLabel(e.biz_step)}{e.disposition && e.disposition !== "in_progress" ? <> <span className="badge gray">{e.disposition}</span></> : null}</td>
                      <td>{e.where_name || e.where_gln || "—"}</td>
                      <td>{e.lot_number || "—"}</td>
                      <td>{e.anchor_id ? <span className="badge green">#{e.anchor_id}</span> : <span className="badge gray">chờ</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <div className="empty">Chưa có sự kiện.</div>}
        </div>
        <div className="card">
          <div className="card-head"><h2>Neo blockchain (Anvil · AnchorRegistry)</h2><span className="badge green">{data?.anchors?.length || 0}</span></div>
          {data?.anchors?.length ? (
            <div className="table-scroll">
              <table>
                <thead><tr><th>#</th><th>Merkle root</th><th>TX</th><th>Sự kiện</th><th>Thời gian</th></tr></thead>
                <tbody>
                  {data.anchors.map((a) => (
                    <tr key={a.id}>
                      <td>#{a.id}</td>
                      <td className="mono">{shortHash(a.merkle_root)}</td>
                      <td className="mono">{shortHash(a.tx_hash)}</td>
                      <td>{a.event_count}</td>
                      <td>{fmtTime(a.created_at_utc)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <div className="empty">Chưa có neo.</div>}
        </div>
      </div>
    </>
  );
}
