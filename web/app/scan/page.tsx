"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { BrowserQRCodeReader, type IScannerControls } from "@zxing/browser";
import { apiGet, apiPost, errorMessage } from "@/lib/api";
import { bizStepLabel, fmtTime, RESULT_CLASSES, RESULT_TITLES, shortHash } from "@/lib/format";

const JourneyMap = dynamic(() => import("@/components/JourneyMap"), { ssr: false });

const BASE_LINK = "https://id.gs1.org/01/08938505012346/21/";
const DEFAULT_CODE = BASE_LINK + "SN1002/10/LOT2611B";

type Risk = { verdict?: string; score?: number; threshold?: number; level?: string; reasons?: string[] };
type ScanResult = { result: string; message?: string; scan_count?: number; risk?: Risk | null };
type TraceUnit = {
  product_name?: string; registration_no?: string; manufacturer?: string;
  lot_number?: string; expiry_date?: string; status?: string;
  location_name?: string; location_gln?: string; sgtin?: string; digital_link?: string;
};
type JourneyStep = {
  biz_step?: string; disposition?: string; where_name?: string; where_gln?: string;
  via?: string; event_time_utc?: string; lat?: number | string | null; lon?: number | string | null;
};
type CaseUnit = {
  serial: string; product_name?: string; lot_number?: string; status?: string;
  location_name?: string; location_gln?: string; inside?: boolean;
};
type CaseData = { sscc: string; total: number; inside: number; unpacked?: boolean; units: CaseUnit[] };

function getGeo(): Promise<{ lat: number; lon: number; province?: string | null } | null> {
  return new Promise((resolve) => {
    const p = new URLSearchParams(window.location.search);
    if (p.get("lat") !== null && p.get("lon") !== null && p.get("lat") !== "" && p.get("lon") !== "") {
      const lat = Number(p.get("lat")), lon = Number(p.get("lon"));
      if (!Number.isNaN(lat) && !Number.isNaN(lon)) {
        resolve({ lat, lon, province: p.get("province") || null });
        return;
      }
    }
    if (!navigator.geolocation) { resolve(null); return; }
    let done = false;
    const timer = setTimeout(() => { if (!done) { done = true; resolve(null); } }, 2500);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        if (done) return;
        done = true; clearTimeout(timer);
        const prov = new URLSearchParams(window.location.search).get("province") || null;
        resolve({ lat: pos.coords.latitude, lon: pos.coords.longitude, province: prov });
      },
      () => { if (!done) { done = true; clearTimeout(timer); resolve(null); } },
      { timeout: 2500, maximumAge: 60000 }
    );
  });
}

export default function ScanPage() {
  const [code, setCode] = useState(DEFAULT_CODE);
  const [caseCode, setCaseCode] = useState("urn:epc:id:sscc:8938505.1000000011");
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState<{ cls: string; big: string; sub: string }>({
    cls: "idle", big: "Đang kiểm tra…", sub: "Đang gọi API máy chủ.",
  });
  const [data, setData] = useState<ScanResult | null>(null);
  const [unit, setUnit] = useState<TraceUnit | null>(null);
  const [journey, setJourney] = useState<JourneyStep[]>([]);
  const [caseData, setCaseData] = useState<CaseData | null>(null);
  const [caseMsg, setCaseMsg] = useState("Nhập mã thùng SSCC để liệt kê các hộp bên trong.");
  const [scanError, setScanError] = useState<string | null>(null);
  const [cameraOn, setCameraOn] = useState(false);
  const [cameraNote, setCameraNote] = useState<string | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const controlsRef = useRef<IScannerControls | null>(null);
  const [question, setQuestion] = useState("");
  const [chatReply, setChatReply] = useState<string | null>(null);
  const [chatBusy, setChatBusy] = useState(false);

  const loadTrace = useCallback(async (c: string) => {
    try {
      const tr = await apiGet<{ unit: TraceUnit; journey: JourneyStep[] }>("/api/trace?code=" + encodeURIComponent(c));
      setUnit(tr.unit);
      setJourney(tr.journey || []);
    } catch {
      setUnit(null);
      setJourney([]);
    }
  }, []);

  const scan = useCallback(async (c?: string) => {
    const value = (c ?? "").trim();
    if (!value) return;
    setLoading(true);
    setScanError(null);
    setStatus({ cls: "idle", big: "Đang kiểm tra…", sub: "Đang gọi API máy chủ." });
    try {
      const geo = await getGeo();
      const params = new URLSearchParams({ code: value });
      if (geo) {
        if (!Number.isNaN(geo.lat)) params.set("lat", String(geo.lat));
        if (!Number.isNaN(geo.lon)) params.set("lon", String(geo.lon));
        if (geo.province) params.set("province", geo.province);
      }
      const d = await apiGet<ScanResult>("/api/verify?" + params.toString());
      setData(d);
      setStatus({ cls: RESULT_CLASSES[d.result] || "bad", big: RESULT_TITLES[d.result] || d.result, sub: d.message || "" });
      if (d.result === "NOT_FOUND" || d.result === "INVALID_CODE") {
        setUnit(null); setJourney([]);
      } else {
        await loadTrace(value);
      }
    } catch (e) {
      const msg = errorMessage(e);
      setScanError(msg);
      setStatus({ cls: "bad", big: "Lỗi kết nối", sub: msg });
    } finally {
      setLoading(false);
    }
  }, [loadTrace]);

  const scanCase = useCallback(async (c?: string) => {
    const value = (c ?? "").trim();
    if (!value) { setCaseMsg("Hãy nhập mã thùng SSCC."); setCaseData(null); return; }
    setCaseMsg("Đang tra cứu thùng…");
    try {
      const d = await apiGet<CaseData>("/api/case?code=" + encodeURIComponent(value));
      setCaseData(d);
      setCaseMsg(
        d.total
          ? `Thùng ${d.sscc} · ${d.total} hộp liên quan · ${d.inside} hộp đang ở trong thùng${d.unpacked ? " (thùng đã được tách/mở)" : ""}.`
          : `Thùng ${d.sscc} hiện chưa có hộp nào được ghi nhận.`
      );
    } catch (e) {
      setCaseData(null);
      setCaseMsg("Không tra cứu được thùng: " + errorMessage(e));
    }
  }, []);

  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    const c = p.get("code");
    const initial = c || DEFAULT_CODE;
    setCode(initial);
    scan(initial);
    scanCase();
  }, [scan, scanCase]);

  const stopCamera = useCallback(() => {
    try { controlsRef.current?.stop(); } catch {}
    controlsRef.current = null;
    setCameraOn(false);
  }, []);

  const startCamera = useCallback(async () => {
    setCameraNote(null);
    if (!navigator.mediaDevices?.getUserMedia) {
      setCameraNote("Trình duyệt không hỗ trợ camera hoặc trang không chạy trên HTTPS.");
      return;
    }
    try {
      const reader = new BrowserQRCodeReader();
      const controls = await reader.decodeFromConstraints(
        { video: { facingMode: "environment" } },
        videoRef.current!,
        (result) => {
          if (result) {
            const text = result.getText();
            stopCamera();
            setCode(text);
            scan(text);
          }
        }
      );
      controlsRef.current = controls;
      setCameraOn(true);
    } catch (e) {
      setCameraNote("Không mở được camera: " + errorMessage(e));
      setCameraOn(false);
    }
  }, [scan, stopCamera]);

  useEffect(() => stopCamera, [stopCamera]);

  const askChatbot = async () => {
    const q = question.trim();
    if (!q) return;
    setChatBusy(true);
    try {
      const out = await apiPost<{ answer?: string }>("/api/chatbot", { question: q });
      setChatReply(out.answer || JSON.stringify(out));
    } catch (e) {
      setChatReply("Lỗi: " + errorMessage(e));
    } finally {
      setChatBusy(false);
    }
  };

  const risk = data?.risk;
  const riskHigh = risk && risk.level === "high";
  const verifyHref = "/verify?code=" + encodeURIComponent(code);

  return (
    <>
      <div className="header">
        <div>
          <div className="kicker">ThuốcThật · Kiểm tra trước khi dùng</div>
          <h1>Quét mã hộp thuốc</h1>
          <div className="muted">Người dân hoặc dược sĩ quét mã GS1 Digital Link / SGTIN · gọi API thật <span className="mono">/api/verify</span> và <span className="mono">/api/trace</span>.</div>
        </div>
      </div>

      <div className="card">
        <div className="row">
          <input
            style={{ flex: 1, minWidth: 220 }}
            aria-label="Mã hộp thuốc"
            placeholder="Nhập mã hộp thuốc (SGTIN URN hoặc GS1 Digital Link)"
            value={code}
            onChange={(e) => setCode(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") scan(code); }}
          />
          <button onClick={() => scan(code)} disabled={loading}>{loading ? "Đang kiểm tra…" : "Kiểm tra mã"}</button>
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          <button className="pill" onClick={() => { const c = BASE_LINK + "SN1002/10/LOT2611B"; setCode(c); scan(c); }}>SN1002 · hộp chưa bán</button>
          <button className="pill" onClick={() => { const c = BASE_LINK + "SN1001/10/LOT2611B"; setCode(c); scan(c); }}>SN1001 · đã bán 2 lần</button>
          <button className="pill" onClick={() => { const c = BASE_LINK + "sn9999/10/LOT2611B"; setCode(c); scan(c); }}>Mã không có thật</button>
          {cameraOn
            ? <button className="secondary" type="button" onClick={stopCamera}>⏹ Tắt camera</button>
            : <button className="secondary" type="button" onClick={startCamera}>📷 Quét QR bằng camera</button>}
        </div>
        <video ref={videoRef} style={{ display: cameraOn ? "block" : "none", width: "100%", maxHeight: 300, marginTop: 10, borderRadius: 12, background: "#000" }} muted playsInline />
        {cameraNote && <div className="muted" style={{ marginTop: 8 }}>{cameraNote}</div>}
        {scanError && <div className="errbox" style={{ marginTop: 10 }}>{scanError}</div>}
      </div>

      <div className="status" data-testid="scan-status" data-result={data?.result || ""} role="status">
        <div className="big">{status.big}</div>
        <div className="muted">{status.sub}</div>
      </div>

      {riskHigh && (
        <div className="riskbox" data-testid="risk-box" role="alert">
          <div><b>⚠️ Cảnh báo: lượt quét có dấu hiệu bất thường ({risk?.verdict || "SUSPECT_SCAN"})</b></div>
          <div className="risk-meta">
            Điểm bất thường {Number(risk?.score || 0).toFixed(3)} · ngưỡng {Number(risk?.threshold || 0).toFixed(3)} · mức {risk?.level}
          </div>
          {!!risk?.reasons?.length && (
            <ul>{risk.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
          )}
        </div>
      )}

      <div className="card">
        <div className="card-head">
          <h2>Quét thùng (SSCC) → danh sách hộp bên trong</h2>
          <span className="badge gray">{caseData ? `${caseData.inside}/${caseData.total} hộp trong thùng` : "—"}</span>
        </div>
        <div className="row">
          <input
            style={{ flex: 1, minWidth: 220 }}
            aria-label="Mã thùng SSCC"
            placeholder="SSCC URN hoặc GS1 Digital Link /00/…"
            value={caseCode}
            onChange={(e) => setCaseCode(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") scanCase(caseCode); }}
          />
          <button onClick={() => scanCase(caseCode)}>Quét thùng</button>
        </div>
        <div className="muted" style={{ marginTop: 10 }}>{caseMsg}</div>
        {caseData && caseData.total > 0 && (
          <div className="table-scroll" style={{ marginTop: 8 }}>
            <table>
              <thead><tr><th>Serial</th><th>Sản phẩm</th><th>Lô</th><th>Trạng thái</th><th>Vị trí</th><th>Trong thùng</th></tr></thead>
              <tbody>
                {caseData.units.map((u) => (
                  <tr key={u.serial}>
                    <td className="mono">{u.serial}</td>
                    <td>{u.product_name || "—"}</td>
                    <td>{u.lot_number || "—"}</td>
                    <td>{u.status || "—"}</td>
                    <td>{u.location_name || u.location_gln || "—"}</td>
                    <td>{u.inside ? <span className="badge green">đang trong thùng</span> : <span className="badge gray">đã tách</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="grid2 equal">
        <div className="card">
          <div className="card-head">
            <h2>Thông tin hộp thuốc</h2>
            <span className="badge">{data ? data.result + (data.scan_count ? ` · ${data.scan_count} lượt quét` : "") : "—"}</span>
          </div>
          <div className="kv">
            {unit ? (
              <>
                <div><b>Tên thuốc:</b> {unit.product_name || "—"}</div>
                <div><b>Số đăng ký:</b> {unit.registration_no || "—"}</div>
                <div><b>Nhà sản xuất:</b> {unit.manufacturer || "—"}</div>
                <div><b>Số lô:</b> {unit.lot_number || "—"}</div>
                <div><b>Hạn dùng:</b> {unit.expiry_date || "—"}</div>
                <div><b>Trạng thái hệ thống:</b> {unit.status || "—"}</div>
                <div><b>Vị trí hiện tại:</b> {unit.location_name || unit.location_gln || "—"}</div>
                <div><b>Mã SGTIN:</b> {unit.sgtin || "—"}</div>
                <div className="mono" style={{ marginTop: 5 }}>{unit.digital_link}</div>
              </>
            ) : <div className="empty">{data && (data.result === "NOT_FOUND" || data.result === "INVALID_CODE") ? "Mã không có trong hệ thống." : "Chưa có dữ liệu."}</div>}
          </div>
          <div className="row" style={{ marginTop: 12 }}>
            <Link href={verifyHref}><button className="secondary" type="button">🔗 Kiểm chứng on-chain</button></Link>
          </div>
        </div>
        <div className="card">
          <div className="card-head">
            <h2>Hành trình truy vết</h2>
            <span className="badge gray">{journey.length} bước</span>
          </div>
          <div className="timeline">
            {!journey.length && <div className="empty">Chưa có hành trình.</div>}
            {journey.map((s, i) => (
              <div className="step" key={i}>
                <div className="idx">{i + 1}</div>
                <div>
                  <div className="name">
                    {bizStepLabel(s.biz_step)}
                    {s.disposition && s.disposition !== "in_progress" ? <> <span className="badge gray">{s.disposition}</span></> : null}
                  </div>
                  <div className="meta">
                    {s.where_name || s.where_gln || "Không rõ vị trí"}
                    {s.via ? <> · qua kiện <span className="mono">{shortHash(s.via)}</span></> : null}
                    {" · "}{fmtTime(s.event_time_utc)}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h2>Bản đồ hành trình</h2><span className="badge gray">Leaflet + OpenStreetMap</span></div>
        <JourneyMap journey={journey} />
        <div className="muted" style={{ marginTop: 6 }}>
          Bản đồ © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a> · các điểm có toạ độ minh hoạ từ danh mục cơ sở.
        </div>
      </div>

      <div className="card">
        <div className="card-head"><h2>Hỏi trợ lý tra cứu</h2><span className="badge gray">TF-IDF tại chỗ</span></div>
        <div className="row">
          <input
            style={{ flex: 1, minWidth: 220 }}
            aria-label="Câu hỏi trợ lý"
            placeholder="Ví dụ: Hộp SN1002 có hợp lệ không? Thu hồi lô thế nào?"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") askChatbot(); }}
          />
          <button onClick={askChatbot} disabled={chatBusy}>{chatBusy ? "Đang trả lời…" : "Hỏi"}</button>
        </div>
        {chatReply && <div className="txbox" style={{ marginTop: 10, whiteSpace: "pre-line" }}>{chatReply}</div>}
      </div>
    </>
  );
}
