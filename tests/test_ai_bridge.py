import json
from datetime import datetime, timezone

import pytest

from core import ai
from core.bridge import DeviceBridge
from core.db import Db
from core.projector import Core
from iot.devices.sim import VirtualDevice
from tests.test_core import CATALOG, lab_doc


def test_ai_detects_injected_conveyor_anomaly():
    metrics = ai.generate_conveyor_metrics()
    out = ai.detect_conveyor_anomalies(metrics)
    assert len(out["points"]) == 98
    assert out["alerts"], "phải phát hiện được đoạn tiêm bất thường"
    assert any(p["injected"] for p in out["points"] if p["anomaly"])
    msg = ai.format_telegram_alert(out["alerts"][0])
    assert "CẢNH BÁO" in msg["text"]
    assert len(msg["buttons"]) == 2
    assert msg["escalation_minutes"] == 10


def test_ai_no_alert_on_normal_only():
    metrics = ai.generate_conveyor_metrics(n_normal=90, n_spike=0, seed=7)
    out = ai.detect_conveyor_anomalies(metrics)
    assert out["alerts"] == []


def _setup():
    db = Db(":memory:")
    db.seed_catalog(str(CATALOG))
    core = Core(db)
    dev = VirtualDevice("printer-01", seed="unit-test-device")
    db.conn.execute("INSERT INTO devices(device_id,pubkey_hex,active) VALUES (?,?,1)",
                    (dev.device_id, dev.public_key_hex()))
    db.conn.commit()
    return core, dev


def test_bridge_valid_packet_and_replay():
    core, dev = _setup()
    bridge = DeviceBridge(core, chain=None)
    events = [lab_doc()["epcisBody"]["eventList"][0]]
    topic, body = dev.build_packet(events, seq=1, ts=datetime.now(timezone.utc).isoformat())
    res = bridge.handle_packet(topic, body)
    assert res["ok"] is True and res["accepted"] == 1
    # phát lại cùng seq -> từ chối
    res2 = bridge.handle_packet(topic, body)
    assert res2["ok"] is False and "Phát lại" in res2["reason"]
    # seq mới nhưng cùng sự kiện -> lõi báo trùng
    topic3, body3 = dev.build_packet(events, seq=2, ts=datetime.now(timezone.utc).isoformat())
    res3 = bridge.handle_packet(topic3, body3)
    assert res3["ok"] is True and res3["accepted"] == 0 and res3["duplicates"] == 1


def test_bridge_bad_signature_and_unregistered_device():
    core, dev = _setup()
    bridge = DeviceBridge(core, chain=None)
    events = [lab_doc()["epcisBody"]["eventList"][0]]
    topic, body = dev.build_packet(events, seq=1, ts=datetime.now(timezone.utc).isoformat())
    data = json.loads(body)
    data["signature"] = "00" * 64
    res = bridge.handle_packet(topic, json.dumps(data))
    assert res["ok"] is False and "Chữ ký" in res["reason"]

    # thiết bị lạ (không có trong registry)
    fake = VirtualDevice("fake-printer-99", seed="fake")
    topic2, body2 = fake.build_packet(events, seq=1, ts=datetime.now(timezone.utc).isoformat())
    res2 = bridge.handle_packet(topic2, body2)
    assert res2["ok"] is False and "chưa đăng ký" in res2["reason"]

    # giả mạo pubkey: đăng ký pubkey của dev nhưng gửi gói ký bằng khoá khác
    other = VirtualDevice("printer-01", seed="other-seed")
    topic3, body3 = other.build_packet(events, seq=5, ts=datetime.now(timezone.utc).isoformat())
    res3 = bridge.handle_packet(topic3, body3)
    assert res3["ok"] is False and "không khớp" in res3["reason"]


def test_bridge_rejects_stale_timestamp():
    core, dev = _setup()
    bridge = DeviceBridge(core, chain=None)
    event = lab_doc()["epcisBody"]["eventList"][0]
    topic, body = dev.build_packet([event], seq=1, ts="2020-01-01T00:00:00+00:00")
    res = bridge.handle_packet(topic, body)
    assert res["ok"] is False and "lệch giờ" in res["reason"]
