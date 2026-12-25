"""AI phát hiện bất thường: dây chuyền (EWMA + Isolation Forest), bộ luật cảnh báo,
soạn tin Telegram có nút xác nhận. Không gọi API LLM, chạy tại chỗ."""
from __future__ import annotations

import json
import os
import random
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from sklearn.ensemble import IsolationForest


def generate_conveyor_metrics(n_normal: int = 90, n_spike: int = 8, seed: int = 42):
    """Sinh chuỗi chỉ số dây chuyền theo phút: nền bình thường rồi tiêm bất thường."""
    rng = random.Random(seed)
    metrics = []
    t0 = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
    for i in range(n_normal):
        metrics.append({
            "minute": i,
            "time": (t0 + timedelta(minutes=i)).isoformat(),
            "reject_rate": round(max(0.0, rng.gauss(0.8, 0.25)), 3),
            "print_fail": round(max(0.0, rng.gauss(0.5, 0.2)), 3),
            "speed": round(rng.gauss(10000, 120), 1),
            "signal_lost": int(rng.random() < 0.02),
            "injected": False,
        })
    for j in range(n_spike):
        i = n_normal + j
        metrics.append({
            "minute": i,
            "time": (t0 + timedelta(minutes=i)).isoformat(),
            "reject_rate": round(rng.uniform(6.5, 8.8), 3),
            "print_fail": round(rng.uniform(4.0, 6.0), 3),
            "speed": round(rng.gauss(8600, 500), 1),
            "signal_lost": 1 if j % 2 == 0 else 0,
            "injected": True,
        })
    return metrics


def detect_conveyor_anomalies(metrics: list[dict], baseline_count: int = 80):
    """Fit IsolationForest + EWMA trên đoạn nền, chấm điểm toàn chuỗi.

    Trả {'points': [...], 'alerts': [...], 'baseline': {...}}.
    """
    feats = np.array([[m["reject_rate"], m["print_fail"], m["speed"], m["signal_lost"]] for m in metrics], dtype=float)
    baseline_feats = feats[:baseline_count]
    model = IsolationForest(n_estimators=200, contamination=0.03, random_state=42)
    model.fit(baseline_feats)
    if_scores = model.decision_function(feats)  # càng âm càng bất thường
    if_pred = model.predict(feats)              # -1 = bất thường

    alpha = 0.3
    ewma_vals, ewma = [], None
    for m in metrics:
        ewma = m["reject_rate"] if ewma is None else alpha * m["reject_rate"] + (1 - alpha) * ewma
        ewma_vals.append(ewma)
    base_ewma = np.array(ewma_vals[:baseline_count])
    base_mean, base_std = float(base_ewma.mean()), float(base_ewma.std() or 1e-6)
    base_reject_mean = float(np.mean([m["reject_rate"] for m in metrics[:baseline_count]]))

    points, alerts = [], []
    in_alert = False
    for i, m in enumerate(metrics):
        z = (ewma_vals[i] - base_mean) / base_std
        anomaly = z > 4.0 and m["reject_rate"] > 3 * base_reject_mean
        points.append({**m, "if_score": round(float(if_scores[i]), 4), "if_anomaly": bool(if_pred[i] == -1),
                       "ewma": round(float(ewma_vals[i]), 3), "ewma_z": round(float(z), 2),
                       "anomaly": bool(anomaly or (if_pred[i] == -1 and z > 2.5))})
        if anomaly and not in_alert:
            in_alert = True
            alerts.append({
                "rule": "CONVEYOR_ANOMALY",
                "severity": "high",
                "rule_signal": "EWMA vượt ngưỡng 4σ và tỉ lệ loại > 3× nền",
                "time": m["time"],
                "metrics": {k: m[k] for k in ("reject_rate", "print_fail", "speed", "signal_lost")},
                "ewma_z": round(float(z), 2),
                "if_score": round(float(if_scores[i]), 4),
                "if_anomaly": bool(if_pred[i] == -1),
                "baseline": {"reject_rate_mean": round(base_reject_mean, 3),
                             "ewma_mean": round(base_mean, 3), "ewma_std": round(base_std, 3)},
            })
        if not anomaly and z < 2.0:
            in_alert = False
    return {
        "points": points,
        "alerts": alerts,
        "baseline": {"reject_rate_mean": round(base_reject_mean, 3), "ewma_mean": round(base_mean, 3),
                     "ewma_std": round(base_std, 3)},
    }


def format_telegram_alert(alert: dict, line: str = "Chuyền 2", lot: str = "LOT2611B") -> dict:
    m = alert["metrics"]
    return {
        "text": (
            "⚠️ CẢNH BÁO DÂY CHUYỀN · MỨC CAO\n"
            f"Tỉ lệ hộp bị camera loại tăng vọt\n"
            f"{line} · lô {lot} · {alert['time'][11:16]}\n"
            f"Lý do: tỉ lệ loại {m['reject_rate']:.1f}% (nền {alert['baseline']['reject_rate_mean']:.1f}%), "
            f"EWMA vượt {alert['ewma_z']:.1f}σ.\n"
            f"Bằng chứng: print_fail {m['print_fail']:.1f}%, tốc độ {m['speed']:.0f} hộp/phút, "
            f"mất tín hiệu: {'có' if m['signal_lost'] else 'không'}.\n"
            "Đề xuất: dừng chuyền, kiểm tra đầu in và đèn chiếu."
        ),
        "buttons": [
            {"text": "✅ Xác nhận đã kiểm tra", "callback_data": "ack:" + alert["time"]},
            {"text": "🔧 Mở sự cố & xem ảnh", "callback_data": "open:" + alert["time"]},
        ],
        "escalation_minutes": 10,
    }


def send_telegram(message: dict, dry_run: bool = True, outbox_path: str | Path = "artifacts/telegram_outbox.json",
                  extra: dict | None = None, token: str | None = None, chat_id: str | None = None):
    """Gửi Telegram nếu có token/chat và dry_run=False; nếu không thì ghi outbox (dry-run).

    Khi gửi thật thất bại (mất mạng, token sai...) thì ghi outbox kèm ``error``
    để không mất cảnh báo. Trả ``message_id`` khi gửi thật thành công.
    """
    token = token if token is not None else os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = chat_id if chat_id is not None else os.environ.get("TELEGRAM_CHAT_ID")
    error = None
    if not dry_run and token and chat_id:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        body = json.dumps({
            "chat_id": chat_id, "text": message["text"],
            "reply_markup": {"inline_keyboard": [[{"text": b["text"], "callback_data": b["callback_data"]} for b in message["buttons"]]]},
        }).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok"):
                result = data.get("result") if isinstance(data.get("result"), dict) else {}
                return {"sent": True, "dry_run": False, "message_id": result.get("message_id"),
                        "response": data, "outbox": None}
            error = f"Telegram trả lỗi: {data}"
        except Exception as exc:
            error = f"Gửi Telegram thất bại: {exc}"
    p = Path(outbox_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    if p.exists():
        try:
            existing = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            existing = []
    entry = {"at": datetime.now(timezone.utc).isoformat(), "dry_run": True}
    if extra:
        entry.update(extra)
    entry["message"] = message
    if error:
        entry["error"] = error
    existing.append(entry)
    p.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    out = {"sent": False, "dry_run": True, "outbox": str(p)}
    if error:
        out["error"] = error
    return out
