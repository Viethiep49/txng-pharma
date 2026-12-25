import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core import ai, telegram
from core.api import create_app
from core.db import Db
from core.projector import Core
from tests.test_core import CATALOG

T0 = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
ALERT_TIME = "2026-12-18T09:00:00+00:00"


@pytest.fixture()
def core():
    db = Db(":memory:")
    db.seed_catalog(str(CATALOG))
    yield Core(db)
    db.close()


def sample_message(escalation_minutes=10):
    metrics = ai.generate_conveyor_metrics()
    out = ai.detect_conveyor_anomalies(metrics)
    msg = ai.format_telegram_alert(out["alerts"][0])
    msg["escalation_minutes"] = escalation_minutes
    return msg


def test_dry_run_alert_outbox_has_two_buttons(core, tmp_path):
    outbox = tmp_path / "outbox.json"
    msg = sample_message()
    res = telegram.dispatch_alert(core, msg, alert_time=ALERT_TIME, outbox_path=outbox, now=T0)
    assert res["dry_run"] is True and res["sent"] is False
    assert "Chưa gửi Telegram thật" in res["note"]
    incident = res["incident"]
    assert incident["status"] == "open" and incident["id"] == 1
    assert len(incident["buttons"]) == 2
    assert incident["buttons"][0]["callback_data"] == "ack:1"
    assert incident["buttons"][1]["callback_data"] == "open:1"
    assert incident["deadline_utc"] == (T0 + timedelta(minutes=10)).isoformat()
    assert len(telegram.list_incidents(core)) == 1

    entries = json.loads(outbox.read_text(encoding="utf-8"))
    assert len(entries) == 1
    e = entries[0]
    assert e["dry_run"] is True and e["kind"] == "alert" and e["incident_id"] == 1
    assert "CẢNH BÁO" in e["message"]["text"]
    assert len(e["message"]["buttons"]) == 2
    assert e["message"]["buttons"][0]["callback_data"].startswith("ack:")


def test_callback_open_and_ack_flow_and_escalation_after_deadline(core, tmp_path):
    outbox = tmp_path / "outbox.json"
    msg = sample_message(escalation_minutes=10)
    telegram.dispatch_alert(core, msg, alert_time=ALERT_TIME, outbox_path=outbox, now=T0)

    opened = telegram.handle_callback(core, "open:1", user="alice", now=T0 + timedelta(minutes=1))
    assert opened["ok"] is True and opened["action"] == "open" and opened["opened"] is True
    assert opened["incident"]["opened_at_utc"] is not None
    assert opened["incident"]["status"] == "open"

    # chưa tới hạn 10 phút -> chưa leo thang
    assert telegram.escalate_overdue(core, now=T0 + timedelta(minutes=9), outbox_path=outbox) == []
    # quá hạn, chưa ack -> leo thang
    escalated = telegram.escalate_overdue(core, now=T0 + timedelta(minutes=11), outbox_path=outbox)
    assert len(escalated) == 1
    inc = escalated[0]["incident"]
    assert inc["status"] == "escalated" and inc["escalated_at_utc"] is not None
    entries = json.loads(outbox.read_text(encoding="utf-8"))
    assert len(entries) == 2 and entries[1]["kind"] == "escalation"
    assert "LEO THANG" in entries[1]["message"]["text"]
    assert len(entries[1]["message"]["buttons"]) == 2
    # không leo thang lặp lại
    assert telegram.escalate_overdue(core, now=T0 + timedelta(minutes=20), outbox_path=outbox) == []

    # ack muộn sau leo thang vẫn được ghi nhận
    acked = telegram.handle_callback(core, "ack:1", user="bob", now=T0 + timedelta(minutes=12))
    assert acked["acknowledged"] is True and acked["late_ack"] is True
    assert acked["status"] == "acked"
    inc2 = acked["incident"]
    assert inc2["acked_by"] == "bob" and inc2["ack_at_utc"] is not None
    assert inc2["escalated_at_utc"] is not None


def test_ack_before_deadline_prevents_escalation(core, tmp_path):
    outbox = tmp_path / "outbox.json"
    telegram.dispatch_alert(core, sample_message(), alert_time=ALERT_TIME, outbox_path=outbox, now=T0)
    acked = telegram.handle_callback(core, "ack:1", user="alice", now=T0 + timedelta(minutes=3))
    assert acked["status"] == "acked" and acked["late_ack"] is False
    first_ack_time = acked["incident"]["ack_at_utc"]
    # ack lần 2 không đổi mốc ack đầu tiên
    again = telegram.handle_callback(core, "ack:1", user="alice", now=T0 + timedelta(minutes=4))
    assert again["incident"]["ack_at_utc"] == first_ack_time
    assert telegram.escalate_overdue(core, now=T0 + timedelta(minutes=30), outbox_path=outbox) == []
    assert telegram.get_incident(core, 1)["status"] == "acked"


def test_invalid_callback_raises(core):
    with pytest.raises(ValueError):
        telegram.handle_callback(core, "khong-hop-le")
    with pytest.raises(ValueError):
        telegram.handle_callback(core, "delete:" + ALERT_TIME)
    with pytest.raises(ValueError):
        telegram.handle_callback(core, "ack:khong-ton-tai")


def test_telegram_api_endpoints(core, tmp_path):
    outbox = tmp_path / "outbox.json"
    app = create_app(core, telegram_outbox=outbox)
    with TestClient(app) as client:
        r = client.post("/api/telegram/test-alert", json={
            "now": T0.isoformat(), "alert_time": ALERT_TIME, "escalation_minutes": 10,
        })
        assert r.status_code == 200
        data = r.json()
        assert data["dry_run"] is True and data["sent"] is False
        assert "Chưa gửi Telegram thật" in data["note"]
        inc = data["incident"]
        assert len(inc["buttons"]) == 2 and inc["status"] == "open"
        inc_id = inc["id"]
        assert inc["buttons"][0]["callback_data"] == f"ack:{inc_id}"

        status = client.get("/api/telegram/status").json()
        assert status["dry_run"] is True and status["sent"] is False
        assert "Chưa gửi Telegram thật" in status["note"]
        assert len(status["incidents"]) == 1

        # trang Next.js /telegram đọc API outbox dry-run; endpoint cũ chuyển hướng
        page = client.get("/telegram", follow_redirects=False)
        assert page.status_code == 307 and page.headers["location"].endswith("/telegram")
        ob = client.get("/api/telegram/outbox").json()
        assert ob["dry_run"] is True and len(ob["entries"]) == 1
        assert len(ob["entries"][0]["message"]["buttons"]) == 2

        # nút mở sự cố
        r = client.post("/api/telegram/callback", json={
            "callback_data": f"open:{inc_id}", "user": "alice",
            "now": (T0 + timedelta(minutes=1)).isoformat(),
        })
        assert r.status_code == 200 and r.json()["opened"] is True

        # chưa quá hạn
        r = client.post("/api/telegram/check-escalations", json={
            "now": (T0 + timedelta(minutes=5)).isoformat(),
        })
        assert r.status_code == 200 and r.json()["count"] == 0

        # quá hạn -> leo thang
        r = client.post("/api/telegram/check-escalations", json={
            "now": (T0 + timedelta(minutes=11)).isoformat(),
        })
        assert r.status_code == 200
        out = r.json()
        assert out["dry_run"] is True and out["count"] == 1
        assert out["escalated"][0]["incident"]["status"] == "escalated"

        # test-alert thứ 2 rồi ack kiểu callback_query của Telegram -> không leo thang
        t1 = T0 + timedelta(minutes=20)
        r2 = client.post("/api/telegram/test-alert", json={
            "now": t1.isoformat(), "alert_time": "2026-12-18T09:20:00+00:00", "escalation_minutes": 10,
        })
        assert r2.status_code == 200
        inc2 = r2.json()["incident"]["id"]
        r = client.post("/api/telegram/callback", json={
            "callback_query": {"data": f"ack:{inc2}", "from": {"username": "bob"}},
            "now": (t1 + timedelta(minutes=2)).isoformat(),
        })
        assert r.status_code == 200
        assert r.json()["status"] == "acked" and r.json()["late_ack"] is False
        r = client.post("/api/telegram/check-escalations", json={
            "now": (t1 + timedelta(minutes=30)).isoformat(),
        })
        assert r.json()["count"] == 0

        # callback lỗi -> 400; body rỗng cho escalation vẫn chạy
        assert client.post("/api/telegram/callback", json={"callback_data": "ack:khong-co"}).status_code == 400
        assert client.post("/api/telegram/callback", json={}).status_code == 400
        assert client.post("/api/telegram/check-escalations").status_code == 200

        # outbox có tin cảnh báo 2 nút và tin leo thang
        entries = json.loads(outbox.read_text(encoding="utf-8"))
        assert len(entries) >= 2
        assert entries[0]["kind"] == "alert" and len(entries[0]["message"]["buttons"]) == 2
        assert any(e["kind"] == "escalation" and len(e["message"]["buttons"]) == 2 for e in entries)
        assert all(e["dry_run"] is True for e in entries)
        ob2 = client.get("/api/telegram/outbox").json()
        assert any(e["kind"] == "escalation" for e in ob2["entries"])


def test_legacy_alert_time_callback_still_supported(core, tmp_path):
    outbox = tmp_path / "outbox.json"
    telegram.dispatch_alert(core, sample_message(), alert_time=ALERT_TIME, outbox_path=outbox, now=T0)
    acked = telegram.handle_callback(core, "ack:" + ALERT_TIME, user="legacy", now=T0 + timedelta(minutes=2))
    assert acked["ok"] is True and acked["incident"]["id"] == 1
