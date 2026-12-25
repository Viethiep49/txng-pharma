"""AI chấm bất thường cho lượt quét người dân (A1).

Tẩy chay hoàn toàn API LLM: dùng IsolationForest của scikit-learn, huấn luyện
chỉ trên các lượt quét bình thường, rồi kết hợp với luật đặc trưng có ngưỡng
rõ ràng. Đặc trưng tính trên cửa sổ 24 giờ của cùng serial và cửa sổ 10 phút
của cùng IP:
  - province_count: số tỉnh/thành khác nhau;
  - max_speed_kmh: tốc độ di chuyển lớn nhất giữa hai lần quét liên tiếp;
  - scan_count: số lần quét trong 24 giờ;
  - ip_distinct_serials_10m: số serial khác nhau cùng IP quét trong 10 phút.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest

from .db import iso, parse_iso

ROOT = Path(__file__).resolve().parent.parent
MODEL_PATH = ROOT / "artifacts/scan_ai_model.joblib"
FEATURE_NAMES = ("province_count", "max_speed_kmh", "scan_count", "ip_distinct_serials_10m")

# Ngưỡng luật đặc trưng: phải vượt ngưỡng mô hình *và* ít nhất một ngưỡng này.
CLONE_SPEED_KMH = 300.0
CLONE_FAST_KMH = 500.0
PROBE_DISTINCT_SERIALS = 5
BURST_SCANS_24H = 5
TYPE_BY_RULE = {"CLONE_GEO": "ma_nhan_ban", "PROBE_IP": "do_ma", "BURST_24H": "quet_don"}

# Bảng toạ độ tâm một số tỉnh/thành lớn để suy ra province khi trình duyệt chỉ gửi lat/lon.
PROVINCE_CENTERS = {
    "Hà Nội": (21.0278, 105.8342),
    "TP. Hồ Chí Minh": (10.8231, 106.6297),
    "Đà Nẵng": (16.0544, 108.2022),
    "Hải Phòng": (20.8449, 106.6881),
    "Cần Thơ": (10.0452, 105.7469),
    "Nghệ An": (18.6796, 105.6813),
    "Thanh Hóa": (19.8067, 105.7852),
    "Thừa Thiên Huế": (16.4637, 107.5909),
    "Khánh Hòa": (12.2388, 109.1967),
    "Đồng Nai": (10.9574, 106.8427),
    "Bình Dương": (11.1667, 106.6667),
    "Quảng Ninh": (21.0064, 107.2925),
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Khoảng cách địa lý (km) giữa hai toạ độ."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlam / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def infer_province(lat: float | None, lon: float | None, max_km: float = 60.0) -> str | None:
    """Suy ra tỉnh/thành gần nhất từ toạ độ (chỉ cho các tâm đã biết)."""
    if lat is None or lon is None:
        return None
    best_name, best_km = None, None
    for name, (clat, clon) in PROVINCE_CENTERS.items():
        d = haversine_km(lat, lon, clat, clon)
        if best_km is None or d < best_km:
            best_name, best_km = name, d
    return best_name if best_km is not None and best_km <= max_km else None


def normalize_coords(lat, lon):
    try:
        if lat is None or lon is None:
            return None, None
        lat_f, lon_f = float(lat), float(lon)
        if not (-90 <= lat_f <= 90 and -180 <= lon_f <= 180):
            return None, None
        if math.isnan(lat_f) or math.isnan(lon_f):
            return None, None
        return lat_f, lon_f
    except (TypeError, ValueError):
        return None, None


def _fmt_num(v: float, digits: int = 0) -> str:
    return f"{v:,.{digits}f}".replace(",", ".")


def _elapsed_text(seconds: float) -> str:
    if seconds >= 60:
        return f"{seconds / 60:.0f} phút"
    if seconds >= 1:
        return f"{seconds:.0f} giây"
    return f"{seconds:.1f} giây"


def _rows(conn, sql, args=()):
    rows = conn.execute(sql, args).fetchall()
    out = []
    for r in rows:
        try:
            out.append(dict(r))
        except Exception:
            out.append(r)
    return out


def collect_context(conn, scan_id: int, code: str, sgtin: str | None, at_utc,
                    lat=None, lon=None, province=None, ip=None) -> dict:
    """Gom lịch sử 24h của serial và 10 phút của IP rồi tính đặc trưng."""
    at = at_utc if isinstance(at_utc, datetime) else parse_iso(str(at_utc))
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    at_s = iso(at)
    serial_key = sgtin or code
    serial_start = iso(at - timedelta(hours=24))
    ip_start = iso(at - timedelta(minutes=10))

    serial_rows = _rows(
        conn,
        "SELECT id,code,sgtin,at_utc,lat,lon,province,ip FROM scans "
        "WHERE COALESCE(sgtin,code)=? AND at_utc>=? AND at_utc<=? ORDER BY at_utc,id",
        (serial_key, serial_start, at_s),
    )
    if not any(r.get("id") == scan_id for r in serial_rows):
        missing = _rows(conn, "SELECT id,code,sgtin,at_utc,lat,lon,province,ip FROM scans WHERE id=?", (scan_id,))
        serial_rows.extend(missing)
        serial_rows.sort(key=lambda r: (r.get("at_utc") or "", r.get("id") or 0))
    # Chỉ giữ các dòng tới thời điểm hiện tại (phòng trường hợp gọi lại lịch sử).
    serial_rows = [r for r in serial_rows if (r.get("at_utc") or "") <= at_s]

    provinces = {r.get("province") for r in serial_rows if r.get("province")}
    max_speed = 0.0
    speed_detail = None
    # Chỉ ghép các lượt quét có toạ độ: lượt quét không gửi vị trí (NULL lat/lon)
    # không được làm đứt chuỗi di chuyển giữa hai lượt có toạ độ liền trước/sau.
    geotagged = []
    for r in serial_rows:
        rlat, rlon = normalize_coords(r.get("lat"), r.get("lon"))
        if rlat is not None and rlon is not None:
            geotagged.append((r, rlat, rlon))
    for (a, alat, alon), (b, blat, blon) in zip(geotagged, geotagged[1:]):
        dist = haversine_km(alat, alon, blat, blon)
        if dist < 0.001:
            continue
        dt_seconds = (parse_iso(b["at_utc"]) - parse_iso(a["at_utc"])).total_seconds()
        if dt_seconds <= 0:
            dt_seconds = 1.0
        speed = dist / (dt_seconds / 3600.0)
        if speed > max_speed:
            max_speed = speed
            speed_detail = {
                "from_province": a.get("province"),
                "to_province": b.get("province"),
                "from_at": a.get("at_utc"),
                "to_at": b.get("at_utc"),
                "distance_km": dist,
                "elapsed_seconds": dt_seconds,
                "speed_kmh": speed,
            }

    ip_distinct = 0
    if ip:
        row = conn.execute(
            "SELECT COUNT(DISTINCT COALESCE(sgtin,code)) AS n FROM scans "
            "WHERE ip=? AND at_utc>=? AND at_utc<=?",
            (ip, ip_start, at_s),
        ).fetchone()
        ip_distinct = int((row["n"] if row is not None else 0) or 0)

    features = {
        "province_count": len(provinces),
        "max_speed_kmh": round(float(max_speed), 3),
        "scan_count": len(serial_rows),
        "ip_distinct_serials_10m": ip_distinct,
    }
    return {
        "scan_id": scan_id,
        "serial_key": serial_key,
        "at_utc": at_s,
        "ip": ip,
        "features": features,
        "speed_detail": speed_detail,
    }


def _feature_vector(features: dict) -> list[float]:
    return [float(features.get(name, 0) or 0) for name in FEATURE_NAMES]


class ScanRiskModel:
    """IsolationForest + ngưỡng điểm, huấn luyện duy nhất trên mẫu bình thường."""

    def __init__(self, model: IsolationForest, threshold: float):
        self.model = model
        self.threshold = float(threshold)

    @classmethod
    def fit(cls, feature_rows: list[dict], seed: int = 20261218, quantile: float = 0.90):
        X = np.asarray([_feature_vector(r) for r in feature_rows], dtype=float)
        if len(X) == 0:
            raise ValueError("Cần ít nhất một mẫu bình thường để huấn luyện")
        iso_model = IsolationForest(n_estimators=200, contamination="auto", random_state=seed)
        iso_model.fit(X)
        raw = -iso_model.score_samples(X)
        threshold = float(np.quantile(raw, quantile))
        return cls(iso_model, threshold)

    def score(self, features: dict) -> tuple[float, bool]:
        x = np.asarray([_feature_vector(features)], dtype=float)
        score = float(-self.model.score_samples(x)[0])
        return score, bool(score > self.threshold)

    # Ngưỡng mặc định là phân vị 90% điểm mẫu bình thường: IsolationForest
    # đánh dấu vùng bất thường rộng, còn kết luận SUSPECT_SCAN luôn cần thêm
    # ít nhất một luật đặc trưng (tốc độ/tỉnh, dò IP, quét dồn) để tránh dương
    # tính giả. Cách kết hợp AND này được kiểm chứng trong artifacts/scan_ai_eval.json.

    def save(self, path: str | Path = MODEL_PATH):
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump({"model": self.model, "threshold": self.threshold, "features": FEATURE_NAMES}, p)
        return p

    @classmethod
    def load(cls, path: str | Path = MODEL_PATH):
        data = joblib.load(Path(path))
        return cls(data["model"], data["threshold"])


def default_normal_features(n: int = 2000, seed: int = 20261218) -> list[dict]:
    """Mẫu bình thường tái lập dùng khi chưa có artifact mô hình đã huấn luyện."""
    rng = np.random.default_rng(seed)
    rows = []
    for _ in range(n):
        provinces = 2 if rng.random() < 0.12 else 1
        speed = float(rng.uniform(0, 25)) if rng.random() < 0.85 else float(rng.uniform(5, 90))
        scan_count = int(rng.choice([1, 2, 3, 4], p=[0.45, 0.35, 0.15, 0.05]))
        ip_distinct = int(rng.choice([1, 2, 3], p=[0.60, 0.28, 0.12]))
        rows.append({
            "province_count": provinces,
            "max_speed_kmh": round(speed, 3),
            "scan_count": scan_count,
            "ip_distinct_serials_10m": ip_distinct,
        })
    return rows


@lru_cache(maxsize=1)
def get_default_model() -> ScanRiskModel:
    if MODEL_PATH.exists():
        try:
            return ScanRiskModel.load(MODEL_PATH)
        except Exception:
            pass
    return ScanRiskModel.fit(default_normal_features())


def score_context(context: dict, model: ScanRiskModel | None = None) -> dict:
    """Chấm điểm context đã gom; trả risk {score, level, reasons[], verdict}."""
    model = model or get_default_model()
    features = context["features"]
    score, if_anomaly = model.score(features)
    threshold = model.threshold
    reasons: list[str] = []
    rule_hits: list[str] = []

    speed = float(features.get("max_speed_kmh") or 0)
    province_count = int(features.get("province_count") or 0)
    scan_count = int(features.get("scan_count") or 0)
    ip_distinct = int(features.get("ip_distinct_serials_10m") or 0)

    if (province_count >= 2 and speed >= CLONE_SPEED_KMH) or speed >= CLONE_FAST_KMH:
        detail = context.get("speed_detail") or {}
        p1, p2 = detail.get("from_province"), detail.get("to_province")
        elapsed = _elapsed_text(float(detail.get("elapsed_seconds") or 0))
        if p1 and p2 and p1 != p2:
            reasons.append(f"quét ở {p1} và {p2} cách nhau {elapsed} ({_fmt_num(speed)} km/h)")
        else:
            dist = _fmt_num(float(detail.get("distance_km") or 0))
            reasons.append(f"di chuyển {dist} km trong {elapsed} ({_fmt_num(speed)} km/h)")
        rule_hits.append("CLONE_GEO")

    if ip_distinct >= PROBE_DISTINCT_SERIALS and context.get("ip"):
        reasons.append(f"cùng IP {context['ip']} quét {ip_distinct} serial khác nhau trong 10 phút")
        rule_hits.append("PROBE_IP")

    if scan_count >= BURST_SCANS_24H:
        reasons.append(f"serial bị quét {scan_count} lần trong 24 giờ")
        rule_hits.append("BURST_24H")

    flagged = bool(if_anomaly and rule_hits)
    if flagged:
        level = "high"
        verdict = "SUSPECT_SCAN"
    elif if_anomaly or rule_hits:
        level = "medium"
        verdict = "REVIEW"
    else:
        level = "low"
        verdict = "NORMAL"
    types = [TYPE_BY_RULE[h] for h in rule_hits if h in TYPE_BY_RULE] if flagged else []
    return {
        "score": round(score, 4),
        "level": level,
        "reasons": reasons,
        "verdict": verdict,
        "types": types,
        "threshold": round(threshold, 4),
        "features": {
            "province_count": province_count,
            "max_speed_kmh": round(speed, 3),
            "scan_count": scan_count,
            "ip_distinct_serials_10m": ip_distinct,
        },
    }


def risk_for_scan(conn, scan_id: int, code: str, sgtin: str | None, at_utc,
                  lat=None, lon=None, province=None, ip=None,
                  model: ScanRiskModel | None = None) -> dict:
    context = collect_context(conn, scan_id, code, sgtin, at_utc,
                              lat=lat, lon=lon, province=province, ip=ip)
    return score_context(context, model=model)
