#!/usr/bin/env python3
"""Sinh dữ liệu lượt quét mô phỏng có thể tái lập và đánh giá AI A1.

Chạy từ gốc repo:
    .venv/bin/python scripts/sinh_luot_quet.py

Kết quả:
  - artifacts/scan_ai_model.joblib: IsolationForest + ngưỡng, chỉ train trên
    các lượt quét bình thường;
  - artifacts/scan_ai_eval.json: precision / recall / F1 cho từng kiểu bất thường
    (mã bị nhân bản, dò mã, quét dồn), kèm ví dụ lý do.

Dữ liệu chỉ là giả lập với tiền tố GS1 8938505, toạ độ các tỉnh/thành lớn và
seed cố định; không dùng dữ liệu thật hay API bên ngoài.
"""
from __future__ import annotations

import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import scan_ai  # noqa: E402
from core.db import Db, iso  # noqa: E402

ARTIFACTS = ROOT / "artifacts"
SEED = 20261218
OUT_JSON = ARTIFACTS / "scan_ai_eval.json"
OUT_MODEL = ARTIFACTS / "scan_ai_model.joblib"

PROVINCES = {
    "Hà Nội": (21.0278, 105.8342),
    "TP. Hồ Chí Minh": (10.8231, 106.6297),
    "Đà Nẵng": (16.0544, 108.2022),
    "Hải Phòng": (20.8449, 106.6881),
    "Cần Thơ": (10.0452, 105.7469),
}
BASE_TIME = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
SGTIN = "urn:epc:id:sgtin:8938505.001234.{serial}"


def jitter(lat: float, lon: float, rng: random.Random, amount: float = 0.04):
    return round(lat + rng.uniform(-amount, amount), 6), round(lon + rng.uniform(-amount, amount), 6)


def make_scan(code: str, at: datetime, province: str, lat: float, lon: float,
              ip: str, label: str) -> dict:
    return {
        "code": code, "sgtin": code, "result": "VALID", "scanner_gln": None,
        "at_utc": at, "province": province, "lat": lat, "lon": lon, "ip": ip,
        "label": label,
    }


def generate_scans():
    rng = random.Random(SEED)
    scans: list[dict] = []

    # --- 2.000 lượt quét bình thường -------------------------------------
    # 500 serial × 4 lượt + 50 serial × 3 lượt = 1950 lượt cơ sở,
    # cộng 50 lượt đầu của các cặp mã nhân bản (bình thường) = 2000 lượt.
    province_names = list(PROVINCES)
    normal_base_target = 1950
    base_rows = []
    serial_idx = 0
    for idx in range(500):
        serial_idx += 1
        serial = f"N{serial_idx:04d}"
        code = SGTIN.format(serial=serial)
        # 120 serial đầu ở Hà Nội để tạo nhóm nhà thuốc quét chung IP.
        home = "Hà Nội" if idx < 120 else rng.choice(province_names)
        clat, clon = PROVINCES[home]
        ip = f"10.20.{idx // 250}.{idx % 250 + 1}"
        t = BASE_TIME + timedelta(days=rng.uniform(0, 30), hours=rng.uniform(0, 20))
        for k in range(4):
            lat, lon = jitter(clat, clon, rng)
            base_rows.append(make_scan(code, t, home, lat, lon, ip, "normal"))
            t += timedelta(hours=rng.uniform(12, 48))
    # Bớt 50 lượt cuối để còn đúng 1950 lượt bình thường cơ sở.
    base_rows = base_rows[:normal_base_target]

    # 30 nhóm nhà thuốc bình thường: 3 serial khác nhau cùng IP, quét cách nhau
    # vài phút (ip_distinct_serials_10m = 2..3) để mô hình học đặc trưng IP có
    # biến thiên chứ không bị hằng số.
    for g in range(30):
        shared_ip = f"10.99.0.{g + 1}"
        group_start = BASE_TIME + timedelta(days=5 + g, hours=9)
        for j in range(3):
            serial = f"N{g * 3 + j + 1:04d}"
            code = SGTIN.format(serial=serial)
            candidates = [r for r in base_rows if r["code"] == code]
            if not candidates:
                continue
            row = candidates[-1]
            row["ip"] = shared_ip
            row["at_utc"] = group_start + timedelta(minutes=j * 1.5)
            row["province"] = "Hà Nội"
            row["lat"], row["lon"] = jitter(*PROVINCES["Hà Nội"], rng, 0.02)
    scans.extend(base_rows)

    # --- Mã bị nhân bản: cùng serial ở Hà Nội và TP.HCM trong ~1 giờ ---
    # Lượt đầu là bình thường (chưa thể kết luận), lượt thứ hai là bất thường.
    for i in range(50):
        code = SGTIN.format(serial=f"CLONE{i:04d}")
        t0 = BASE_TIME + timedelta(days=12 + i * 0.2, hours=rng.uniform(0, 6))
        hlat, hlon = jitter(*PROVINCES["Hà Nội"], rng, 0.02)
        scans.append(make_scan(code, t0, "Hà Nội", hlat, hlon, f"10.30.0.{i + 1}", "normal"))
        t1 = t0 + timedelta(minutes=rng.uniform(40, 58))
        slat, slon = jitter(*PROVINCES["TP. Hồ Chí Minh"], rng, 0.02)
        scans.append(make_scan(code, t1, "TP. Hồ Chí Minh", slat, slon, f"10.30.1.{i + 1}", "ma_nhan_ban"))

    # --- Dò mã: 1 IP quét 50 serial khác nhau liên tiếp trong <10 phút ---
    probe_ip = "203.0.113.66"
    probe_start = BASE_TIME + timedelta(days=18, hours=3)
    plat, plon = PROVINCES["Hà Nội"]
    for i in range(50):
        code = SGTIN.format(serial=f"PROBE{i:03d}")
        lat, lon = jitter(plat, plon, rng, 0.01)
        scans.append(make_scan(code, probe_start + timedelta(seconds=i * 10),
                               "Hà Nội", lat, lon, probe_ip, "do_ma"))

    # --- Quét dồn: một serial bị quét 40 lần trong hơn 1 giờ -------------
    burst_code = SGTIN.format(serial="BURST001")
    burst_start = BASE_TIME + timedelta(days=21, hours=8)
    blat, blon = PROVINCES["Đà Nẵng"]
    for i in range(40):
        lat, lon = jitter(blat, blon, rng, 0.005)
        scans.append(make_scan(burst_code, burst_start + timedelta(minutes=2 * i),
                               "Đà Nẵng", lat, lon, "10.40.0.1", "quet_don"))

    scans.sort(key=lambda s: (s["at_utc"], s["code"], s["label"]))
    return scans


def insert_scan(conn, scan: dict) -> int:
    cur = conn.execute(
        "INSERT INTO scans(code,sgtin,result,scanner_gln,at_utc,lat,lon,province,ip) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (scan["code"], scan["sgtin"], scan["result"], scan["scanner_gln"], iso(scan["at_utc"]),
         scan["lat"], scan["lon"], scan["province"], scan["ip"]),
    )
    return cur.lastrowid


def metrics_for(label: str, rows: list[dict]) -> dict:
    # Mỗi kiểu bất thường có luật riêng; dự đoán dương cho kiểu T khi risk
    # được gắn cờ SUSPECT_SCAN và có T trong risk['types'].
    def pred(r):
        return bool(r["flagged"] and label in r.get("types", []))
    tp = sum(1 for r in rows if r["label"] == label and pred(r))
    fn = sum(1 for r in rows if r["label"] == label and not pred(r))
    fp = sum(1 for r in rows if r["label"] != label and pred(r))
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "support": tp + fn, "tp": tp, "fp": fp, "fn": fn,
        "precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4),
    }


def main():
    ARTIFACTS.mkdir(exist_ok=True)
    scans = generate_scans()
    db = Db(":memory:")

    rows = []
    for scan in scans:
        scan_id = insert_scan(db.conn, scan)
        rows.append({"id": scan_id, "scan": scan})
    db.conn.commit()

    # Trích đặc trưng cho mọi lượt quét, dùng đúng hàm của sản phẩm.
    contexts = []
    for row in rows:
        scan = row["scan"]
        ctx = scan_ai.collect_context(
            db.conn, row["id"], scan["code"], scan["sgtin"], scan["at_utc"],
            lat=scan["lat"], lon=scan["lon"], province=scan["province"], ip=scan["ip"],
        )
        contexts.append(ctx)

    normal_features = [ctx["features"] for ctx, row in zip(contexts, rows)
                       if row["scan"]["label"] == "normal"]
    model = scan_ai.ScanRiskModel.fit(normal_features, seed=SEED, quantile=0.90)
    model.save(OUT_MODEL)

    evaluated = []
    samples = {}
    for ctx, row in zip(contexts, rows):
        risk = scan_ai.score_context(ctx, model=model)
        label = row["scan"]["label"]
        evaluated.append({
            "label": label, "flagged": risk["verdict"] == "SUSPECT_SCAN",
            "types": risk.get("types", []), "risk": risk, "features": risk["features"],
        })
        if risk["verdict"] == "SUSPECT_SCAN" and label != "normal" and label not in samples:
            samples[label] = {
                "code": row["scan"]["code"], "at_utc": row["scan"]["at_utc"].isoformat(),
                "score": risk["score"], "reasons": risk["reasons"],
            }

    normal_count = sum(1 for s in scans if s["label"] == "normal")
    anomaly_types = ["ma_nhan_ban", "do_ma", "quet_don"]
    by_type = {t: metrics_for(t, evaluated) for t in anomaly_types}
    tp_all = sum(v["tp"] for v in by_type.values())
    fp_all = sum(v["fp"] for v in by_type.values())
    fn_all = sum(v["fn"] for v in by_type.values())
    precision_all = tp_all / (tp_all + fp_all) if (tp_all + fp_all) else 0.0
    recall_all = tp_all / (tp_all + fn_all) if (tp_all + fn_all) else 0.0
    f1_all = (2 * precision_all * recall_all / (precision_all + recall_all)) if (precision_all + recall_all) else 0.0

    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "note": "Dữ liệu mô phỏng, seed cố định; nhãn bất thường theo từng lượt quét.",
        "seed": SEED,
        "normal_scans": normal_count,
        "total_scans": len(scans),
        "model": {
            "type": "IsolationForest", "n_estimators": 200,
            "trained_on": "normal_scans_only", "train_samples": len(normal_features),
            "threshold": round(model.threshold, 4), "score_quantile": 0.90,
        },
        "rule_thresholds": {
            "province_count_min_for_clone": 2, "max_speed_kmh_for_clone": scan_ai.CLONE_SPEED_KMH,
            "max_speed_kmh_fast": scan_ai.CLONE_FAST_KMH,
            "ip_distinct_serials_10m": scan_ai.PROBE_DISTINCT_SERIALS,
            "scan_count_24h": scan_ai.BURST_SCANS_24H,
        },
        "metrics_by_type": by_type,
        "overall": {
            "tp": tp_all, "fp": fp_all, "fn": fn_all,
            "precision": round(precision_all, 4), "recall": round(recall_all, 4),
            "f1": round(f1_all, 4),
        },
        "samples": samples,
    }
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Đã sinh {len(scans)} lượt quét ({normal_count} bình thường) — model lưu tại {OUT_MODEL}")
    print(f"{'Kiểu':<14} {'P':>7} {'R':>7} {'F1':>7}  TP/FP/FN")
    for name, m in by_type.items():
        print(f"{name:<14} {m['precision']:>7.3f} {m['recall']:>7.3f} {m['f1']:>7.3f}  "
              f"{m['tp']}/{m['fp']}/{m['fn']}")
    print(f"Overall: P={precision_all:.3f} R={recall_all:.3f} F1={f1_all:.3f}")
    print(f"Đã ghi đánh giá: {OUT_JSON}")


if __name__ == "__main__":
    main()
