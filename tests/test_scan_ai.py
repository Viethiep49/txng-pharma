import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from core import scan_ai
from core.api import create_app
from core.db import Db
from core.projector import Core
from tests.test_core import CATALOG, SN1002

ROOT = Path(__file__).resolve().parent.parent
T0 = datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc)
HN = (21.0278, 105.8342)
HCM = (10.8231, 106.6297)


def fresh_core():
    db = Db(":memory:")
    db.seed_catalog(str(CATALOG))
    return db, Core(db)


def test_verify_stores_geo_ip_and_scores_normal_scan_low():
    db, core = fresh_core()
    try:
        out = core.verify(SN1002, lat=HN[0], lon=HN[1], ip="10.0.0.1", now=T0)
        risk = out["risk"]
        assert risk["verdict"] == "NORMAL" and risk["level"] == "low"
        assert risk["reasons"] == []
        assert risk["score"] <= risk["threshold"]
        row = db.conn.execute(
            "SELECT lat, lon, province, ip FROM scans ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert row["lat"] == HN[0] and row["lon"] == HN[1]
        assert row["province"] == "Hà Nội"  # suy ra từ toạ độ khi không gửi province
        assert row["ip"] == "10.0.0.1"
    finally:
        db.close()


def test_clone_same_serial_two_provinces_within_hour_is_suspect():
    db, core = fresh_core()
    try:
        first = core.verify(SN1002, lat=HN[0], lon=HN[1], province="Hà Nội",
                            ip="10.0.0.2", now=T0)
        assert first["risk"]["level"] != "high"
        second = core.verify(SN1002, lat=HCM[0], lon=HCM[1], province="TP. Hồ Chí Minh",
                             ip="10.0.0.2", now=T0 + timedelta(minutes=52))
        risk = second["risk"]
        assert risk["verdict"] == "SUSPECT_SCAN" and risk["level"] == "high"
        assert risk["score"] > risk["threshold"]
        assert "ma_nhan_ban" in risk["types"]
        assert any("Hà Nội" in r and "TP. Hồ Chí Minh" in r and "km/h" in r
                   for r in risk["reasons"])
        assert any("52 phút" in r for r in risk["reasons"])
        assert risk["features"]["province_count"] == 2
        assert risk["features"]["max_speed_kmh"] >= scan_ai.CLONE_SPEED_KMH
    finally:
        db.close()


def test_clone_geo_ignores_intervening_scan_without_coordinates():
    db, core = fresh_core()
    try:
        core.verify(SN1002, lat=HN[0], lon=HN[1], province="Hà Nội",
                    ip="10.0.0.2", now=T0)
        # Lượt quét không gửi toạ độ không được làm mất cặp Hà Nội → TP.HCM.
        core.verify(SN1002, now=T0 + timedelta(minutes=10))
        second = core.verify(SN1002, lat=HCM[0], lon=HCM[1], province="TP. Hồ Chí Minh",
                             ip="10.0.0.2", now=T0 + timedelta(minutes=52))
        risk = second["risk"]
        assert risk["verdict"] == "SUSPECT_SCAN"
        assert "ma_nhan_ban" in risk["types"]
        assert any("Hà Nội" in r and "TP. Hồ Chí Minh" in r and "52 phút" in r
                   for r in risk["reasons"])
        assert risk["features"]["max_speed_kmh"] >= scan_ai.CLONE_SPEED_KMH
    finally:
        db.close()


def test_probe_one_ip_many_serials_is_suspect_at_threshold():
    db, core = fresh_core()
    try:
        for i in range(4):
            out = core.verify(
                f"urn:epc:id:sgtin:8938505.001234.PROBE{i:02d}",
                lat=HN[0], lon=HN[1], province="Hà Nội",
                ip="203.0.113.99", now=T0 + timedelta(seconds=i * 10),
            )
            assert out["risk"]["level"] != "high"
        out = core.verify(
            "urn:epc:id:sgtin:8938505.001234.PROBE04",
            lat=HN[0], lon=HN[1], province="Hà Nội",
            ip="203.0.113.99", now=T0 + timedelta(seconds=40),
        )
        risk = out["risk"]
        assert risk["verdict"] == "SUSPECT_SCAN"
        assert "do_ma" in risk["types"]
        assert risk["score"] > risk["threshold"]
        assert risk["features"]["ip_distinct_serials_10m"] == 5
        assert any("203.0.113.99" in r and "5 serial" in r for r in risk["reasons"])
    finally:
        db.close()


def test_burst_same_serial_five_times_in_24h_is_suspect():
    db, core = fresh_core()
    try:
        code = "urn:epc:id:sgtin:8938505.001234.BURST99"
        out = None
        for i in range(5):
            out = core.verify(code, lat=HN[0], lon=HN[1], province="Hà Nội",
                              ip="10.0.0.5", now=T0 + timedelta(minutes=10 * i))
        risk = out["risk"]
        assert risk["verdict"] == "SUSPECT_SCAN"
        assert "quet_don" in risk["types"]
        assert risk["score"] > risk["threshold"]
        assert risk["features"]["scan_count"] == 5
        assert any("serial bị quét 5 lần trong 24 giờ" in r for r in risk["reasons"])
    finally:
        db.close()


def test_api_verify_accepts_geo_and_uses_forwarded_ip():
    db, core = fresh_core()
    try:
        client = TestClient(create_app(core))
        r = client.get("/api/verify", params={
            "code": SN1002, "lat": HN[0], "lon": HN[1],
            "province": "Hà Nội", "scannerGln": "8938505000010",
        }, headers={"X-Forwarded-For": "203.0.113.7, 127.0.0.1"})
        assert r.status_code == 200
        data = r.json()
        assert "risk" in data and data["risk"]["level"] in ("low", "medium", "high")
        row = db.conn.execute(
            "SELECT lat, lon, province, ip FROM scans ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert row["lat"] == HN[0] and row["lon"] == HN[1]
        assert row["province"] == "Hà Nội"
        assert row["ip"] == "203.0.113.7"
        client.close()
    finally:
        db.close()


def test_db_migrates_old_scans_table(tmp_path):
    old = tmp_path / "old.db"
    conn = sqlite3.connect(old)
    conn.execute(
        "CREATE TABLE scans (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, "
        "sgtin TEXT, result TEXT, scanner_gln TEXT, at_utc TEXT)"
    )
    conn.commit()
    conn.close()
    db = Db(str(old))
    try:
        cols = {r[1] for r in db.conn.execute("PRAGMA table_info(scans)").fetchall()}
        assert {"lat", "lon", "province", "ip"} <= cols
    finally:
        db.close()


def test_scan_ai_eval_artifact_has_good_metrics():
    data = json.loads((ROOT / "artifacts/scan_ai_eval.json").read_text(encoding="utf-8"))
    assert data["normal_scans"] == 2000
    assert data["model"]["trained_on"] == "normal_scans_only"
    by_type = data["metrics_by_type"]
    assert set(by_type) == {"ma_nhan_ban", "do_ma", "quet_don"}
    assert by_type["ma_nhan_ban"]["recall"] >= 0.9
    for m in by_type.values():
        assert m["precision"] >= 0.9 and m["recall"] >= 0.9 and m["f1"] >= 0.9
    assert set(data["samples"]) == {"ma_nhan_ban", "do_ma", "quet_don"}
