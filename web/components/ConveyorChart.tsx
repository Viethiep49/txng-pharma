"use client";

type Point = { time?: string; reject_rate?: number; ewma?: number; anomaly?: boolean };
type Ai = {
  points?: Point[];
  baseline?: { reject_rate_mean?: number; ewma_mean?: number; ewma_std?: number };
  alerts?: { time?: string; rule?: string; severity?: string; rule_signal?: string; ewma_z?: number; metrics?: { reject_rate?: number } }[];
};

export default function ConveyorChart({ ai }: { ai: Ai }) {
  const pts = ai.points || [];
  const base = ai.baseline || {};
  const alerts = ai.alerts || [];
  if (!pts.length) return <div className="empty">Không có dữ liệu tín hiệu.</div>;

  const W = 700, H = 250, L = 44, R = 16, T = 14, B = 32;
  const pw = W - L - R, ph = H - T - B;
  let maxY = 10;
  for (const p of pts) maxY = Math.max(maxY, p.reject_rate || 0, p.ewma || 0);
  maxY = Math.ceil(maxY / 2) * 2;
  const x = (i: number) => L + (pts.length === 1 ? pw / 2 : (i * pw) / (pts.length - 1));
  const y = (v: number) => T + ph - (v / maxY) * ph;
  const thr = 3 * (base.reject_rate_mean || 0);
  const els: React.ReactNode[] = [];
  for (let g = 0; g <= maxY; g += 2) {
    const gy = y(g);
    els.push(<line key={`g${g}`} x1={L} y1={gy} x2={W - R} y2={gy} stroke="#e7e0d0" strokeWidth="1" />);
    els.push(<text key={`gt${g}`} x={L - 7} y={gy + 4} textAnchor="end" fontSize="10" fill="#6b7280">{g}</text>);
  }
  els.push(<line key="axis" x1={L} y1={T + ph} x2={W - R} y2={T + ph} stroke="#b9b3a3" />);
  for (let k = 0; k < pts.length; k += 14) {
    els.push(<text key={`xt${k}`} x={x(k)} y={H - 11} textAnchor="middle" fontSize="10" fill="#6b7280">{k}</text>);
  }
  els.push(<text key="xlabel" x={W / 2} y={H - 1} textAnchor="middle" fontSize="10" fill="#6b7280">phút (chỉ số đo)</text>);
  els.push(<line key="thr" x1={L} y1={y(thr)} x2={W - R} y2={y(thr)} stroke="#9aa0ad" strokeWidth="1.4" strokeDasharray="5 4" />);
  els.push(<line key="mean" x1={L} y1={y(base.reject_rate_mean || 0)} x2={W - R} y2={y(base.reject_rate_mean || 0)} stroke="#c9b98f" strokeWidth="1" strokeDasharray="2 4" />);
  els.push(<polyline key="rej" points={pts.map((p, i) => `${x(i)},${y(p.reject_rate || 0)}`).join(" ")} fill="none" stroke="#993022" strokeWidth="1.6" opacity="0.75" />);
  els.push(<polyline key="ewma" points={pts.map((p, i) => `${x(i)},${y(p.ewma || 0)}`).join(" ")} fill="none" stroke="#2f4b8f" strokeWidth="2.2" />);
  pts.forEach((p, i) => {
    if (p.anomaly) {
      els.push(<circle key={`a${i}`} cx={x(i)} cy={y(p.reject_rate || 0)} r="5.5" fill="#fff" stroke="#8a5a10" strokeWidth="2.4" />);
      els.push(<circle key={`ai${i}`} cx={x(i)} cy={y(p.reject_rate || 0)} r="2.4" fill="#8a5a10" />);
    } else if (i % 2 === 0) {
      els.push(<circle key={`c${i}`} cx={x(i)} cy={y(p.reject_rate || 0)} r="1.8" fill="#993022" opacity="0.65" />);
    }
  });
  if (alerts.length) {
    const idx = pts.findIndex((p) => p.time === alerts[0].time);
    if (idx >= 0) {
      els.push(<line key="al" x1={x(idx)} y1={T} x2={x(idx)} y2={T + ph} stroke="#8a5a10" strokeWidth="1.2" strokeDasharray="3 3" />);
      els.push(<text key="alt" x={x(idx) + 5} y={T + 11} fontSize="10" fontWeight="700" fill="#8a5a10">bắt đầu cảnh báo</text>);
    }
  }
  const anomalies = pts.filter((p) => p.anomaly).length;
  return (
    <>
      <div className="chart-wrap" data-testid="ai-chart">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Biểu đồ tín hiệu dây chuyền">{els}</svg>
      </div>
      <div className="muted" style={{ marginTop: 8 }}>
        Nền: tỉ lệ loại trung bình {(base.reject_rate_mean || 0).toFixed(2)}% · EWMA {(base.ewma_mean || 0).toFixed(2)} ± {(base.ewma_std || 0).toFixed(2)}
        {" "}· {pts.length} điểm đo · {anomalies} điểm bất thường. <em>Số liệu dây chuyền mô phỏng.</em>
      </div>
    </>
  );
}
