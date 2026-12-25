"use client";

import { useCallback, useEffect, useState } from "react";
import { apiGet, errorMessage } from "@/lib/api";
import { fmtTime } from "@/lib/format";

type Entry = {
  kind?: string; incident_id?: number; at?: string; dry_run?: boolean;
  message?: { text?: string; buttons?: { text: string; callback_data: string }[] };
};
type Incident = {
  id: number; rule: string; severity: string; status: string; alert_time?: string;
  deadline_utc?: string; created_at_utc?: string; opened_at_utc?: string | null;
  ack_at_utc?: string | null; acked_by?: string | null; escalated_at_utc?: string | null;
};
type Outbox = {
  dry_run: boolean; real?: boolean; mode?: string; note: string; outbox: string;
  entries: Entry[]; incidents: Incident[];
};

export default function TelegramPage() {
  const [d, setD] = useState<Outbox | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setD(await apiGet<Outbox>("/api/telegram/outbox"));
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    load();
    document.title = "Cảnh báo Telegram · ThuốcThật";
  }, [load]);

  const real = !!d && d.mode === "telegram" && !d.dry_run;
  const alertEntry = d?.entries.find((e) => e.kind === "alert");
  const buttons = alertEntry?.message?.buttons?.length || 0;
  const escalated = d?.incidents.filter((i) => i.status === "escalated").length || 0;

  return (
    <>
      <div className="header">
        <div>
          <div className="kicker">ThuốcThật · Cảnh báo &amp; leo thang</div>
          <h1>Tin cảnh báo Telegram &amp; nút xác nhận</h1>
          <div className="muted">Màn hình đọc trực tiếp trạng thái gửi: có token thì tin đi Telegram thật qua long polling; không có token thì ghi outbox dry-run. Cảnh báo AI có 2 nút, xác nhận/mở sự cố và leo thang khi quá hạn.</div>
        </div>
        <button className="secondary" onClick={load}>↻ Làm mới</button>
      </div>

      {error && <div className="errbox">{error}</div>}

      <div className="dry-banner">
        {(real ? "TELEGRAM THẬT · " : "DRY-RUN · ") + (d?.note || "Đang tải trạng thái gửi…")}
      </div>

      <div className="kpi-grid">
        <div className="kpi"><div className="num" data-testid="k-entries">{d ? d.entries.length : "—"}</div><div className="lbl">Tin trong outbox</div></div>
        <div className="kpi"><div className="num">{d ? d.incidents.length : "—"}</div><div className="lbl">Sự cố đã ghi</div></div>
        <div className="kpi warn"><div className="num">{d ? escalated : "—"}</div><div className="lbl">Sự cố leo thang</div></div>
        <div className="kpi ok"><div className="num">{d ? buttons : "—"}</div><div className="lbl">Nút trên tin cảnh báo</div></div>
      </div>

      <div className="tg-layout">
        <div className="card">
          <div className="card-head">
            <h2>{real ? "Đang gửi Telegram thật" : "Outbox dry-run"} · tin cảnh báo &amp; leo thang</h2>
            <span className="badge">{real ? "ĐANG GỬI THẬT" : "DRY-RUN"}</span>
          </div>
          {!d ? <div className="muted">Đang tải…</div> : !d.entries.length ? (
            <div className="muted">Chưa có tin nào trong outbox. Hãy chạy stack/demo để sinh cảnh báo.</div>
          ) : d.entries.map((e, i) => {
            const m = e.message || {};
            const isEsc = e.kind === "escalation";
            return (
              <div className={"tg-msg" + (isEsc ? " esc" : "")} key={i}>
                <div className="tg-meta">
                  <strong>{isEsc ? "🚨 LEO THANG" : "⚠️ CẢNH BÁO"} · #{e.incident_id}</strong>
                  <span>{fmtTime(e.at)} · dry_run={String(e.dry_run)}</span>
                </div>
                <div className="tg-bubble">{m.text || ""}</div>
                <div className="tg-buttons">
                  {(m.buttons || []).map((b, j) => (
                    <span className="tg-btn" key={j} data-kind={b.callback_data}>{b.text}</span>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
        <div className="card">
          <div className="card-head">
            <h2>Sự cố &amp; xử lý callback</h2>
            <span className="badge">{real ? "TELEGRAM THẬT" : "DRY-RUN"}</span>
          </div>
          {!d ? <div className="muted">Đang tải…</div> : !d.incidents.length ? <div className="muted">Chưa có sự cố.</div> : (
            <div className="table-scroll">
              <table>
                <thead><tr><th>Sự cố</th><th>Trạng thái</th><th>Thời điểm / hạn</th><th>Tạo lúc</th></tr></thead>
                <tbody>
                  {d.incidents.map((i) => (
                    <IncidentRows key={i.id} i={i} />
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {d && <div className="muted-small" style={{ marginTop: 10 }}>Nguồn: {d.outbox}</div>}
        </div>
      </div>
    </>
  );
}

function IncidentRows({ i }: { i: Incident }) {
  return (
    <>
      <tr>
        <td><strong>#{i.id}</strong><br /><span className="muted-small">{i.rule} · {i.severity}</span></td>
        <td><span className={`status-${i.status}`}>{i.status}</span></td>
        <td>{fmtTime(i.alert_time)}<br /><span className="muted-small">hạn {fmtTime(i.deadline_utc)}</span></td>
        <td>{fmtTime(i.created_at_utc)}</td>
      </tr>
      <tr>
        <td colSpan={4} className="muted-small">
          Mở: {i.opened_at_utc ? "✅ " + fmtTime(i.opened_at_utc) : "—"} · Ack: {i.ack_at_utc ? "✅ " + fmtTime(i.ack_at_utc) + (i.acked_by ? " · " + i.acked_by : "") : "—"} · Leo thang: {i.escalated_at_utc ? "🚨 " + fmtTime(i.escalated_at_utc) : "—"}
        </td>
      </tr>
    </>
  );
}
