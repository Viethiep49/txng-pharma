"""Telegram: outbox dry-run + gửi thật/long polling khi có token.

- Không có TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID: mọi tin ghi outbox (dry-run).
- Có token: gửi thật qua Bot API bằng long polling ``getUpdates`` (không webhook),
  trả lời ``answerCallbackQuery`` và sửa tin gốc sau khi bấm nút.
- callback_data: ``ack:<incident_id>`` / ``open:<incident_id>`` (vẫn đọc được
  dữ liệu cũ dạng ``ack:<alert_time>`` để tương thích).
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import ai
from .db import iso, parse_iso, utc_now

DRY_RUN_NOTE = "Chưa gửi Telegram thật: tin cảnh báo chỉ được ghi vào outbox (dry-run)."
REAL_NOTE = "Đang gửi Telegram thật qua Bot API (long polling, không webhook)."
DEFAULT_OUTBOX = Path("artifacts/telegram_outbox.json")


def _as_dt(value) -> datetime:
    if value is None:
        return utc_now()
    if isinstance(value, datetime):
        dt = value
    else:
        dt = parse_iso(str(value))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _row_to_dict(row) -> dict:
    d = dict(row)
    try:
        d["buttons"] = json.loads(d.pop("buttons_json") or "[]")
    except Exception:
        d["buttons"] = []
    return d


def telegram_mode(dry_run: bool | None = None) -> dict:
    if dry_run is None:
        token = bool(os.environ.get("TELEGRAM_BOT_TOKEN"))
        chat = bool(os.environ.get("TELEGRAM_CHAT_ID"))
        real = token and chat
    else:
        real = not dry_run
    return {"dry_run": not real, "real": real, "sent": False,
            "note": REAL_NOTE if real else DRY_RUN_NOTE,
            "mode": "telegram" if real else "dry-run"}


def dispatch_alert(core, message: dict, *, alert_time: str | None = None, rule: str = "CONVEYOR_ANOMALY",
                   severity: str = "high", dry_run: bool = True,
                   outbox_path: str | Path = DEFAULT_OUTBOX, now=None,
                   token: str | None = None, chat_id: str | None = None) -> dict:
    """Ghi sự cố + gửi/outbox cảnh báo kèm 2 nút ``ack:<id>`` / ``open:<id>``."""
    now_dt = _as_dt(now)
    if alert_time is None:
        for b in message.get("buttons", []):
            data = str(b.get("callback_data", ""))
            if data.startswith(("ack:", "open:")):
                alert_time = data.split(":", 1)[1]
                break
    if alert_time is None:
        alert_time = iso(now_dt)
    minutes = int(message.get("escalation_minutes", 10))
    deadline = iso(now_dt + timedelta(minutes=minutes))
    cur = core.db.conn.execute(
        "INSERT INTO incidents(alert_time,rule,severity,text,buttons_json,status,deadline_utc,"
        "escalation_minutes,created_at_utc) VALUES (?,?,?,?,?,'open',?,?,?)",
        (alert_time, rule, severity, message.get("text", ""), "[]",
         deadline, minutes, iso(now_dt)),
    )
    incident_id = cur.lastrowid
    core.db.conn.commit()
    message = dict(message)
    buttons = []
    for b in message.get("buttons", []) or []:
        nb = dict(b)
        data = str(nb.get("callback_data", ""))
        prefix = data.split(":", 1)[0] if ":" in data else "ack"
        if prefix not in ("ack", "open"):
            prefix = "ack"
        nb["callback_data"] = f"{prefix}:{incident_id}"
        buttons.append(nb)
    message["buttons"] = buttons
    core.db.conn.execute(
        "UPDATE incidents SET buttons_json=? WHERE id=?",
        (json.dumps(buttons, ensure_ascii=False), incident_id),
    )
    core.db.conn.commit()
    dispatch = ai.send_telegram(message, dry_run=dry_run, outbox_path=outbox_path,
                                extra={"incident_id": incident_id, "kind": "alert", "alert_time": alert_time},
                                token=token, chat_id=chat_id)
    incident = get_incident(core, incident_id)
    real_sent = bool(dispatch.get("sent"))
    return {"incident": incident, "dispatch": dispatch, "dry_run": not real_sent, "sent": real_sent,
            "note": REAL_NOTE if real_sent else DRY_RUN_NOTE}


def get_incident(core, incident_id: int) -> dict:
    row = core._one("SELECT * FROM incidents WHERE id=?", (int(incident_id),))
    if row is None:
        raise ValueError(f"Không tìm thấy sự cố #{incident_id}")
    return _row_to_dict(row)


def list_incidents(core, limit: int = 50) -> list[dict]:
    rows = core._all("SELECT * FROM incidents ORDER BY id DESC LIMIT ?", (limit,))
    return [_row_to_dict(r) for r in rows]


def _find_incident(core, key: str):
    key = str(key).strip()
    if key.isdigit():
        row = core._one("SELECT * FROM incidents WHERE id=?", (int(key),))
        if row is not None:
            return row
    row = core._one("SELECT * FROM incidents WHERE alert_time=? ORDER BY id DESC LIMIT 1", (key,))
    if row is None:
        raise ValueError(f"Không tìm thấy sự cố cho callback '{key}'")
    return row


def _ack_text(incident: dict) -> str:
    user = incident.get("acked_by") or "người dùng"
    if not str(user).startswith("@"):
        user = "@" + str(user)
    try:
        t = _as_dt(incident.get("ack_at_utc")).astimezone(timezone(timedelta(hours=7)))
        when = t.strftime("%H:%M")
    except Exception:
        when = "—"
    return f"✅ Đã kiểm tra bởi {user} lúc {when}"


def handle_callback(core, callback_data: str, *, user: str | None = None, now=None,
                    dry_run: bool = True, outbox_path: str | Path = DEFAULT_OUTBOX) -> dict:
    """Xử lý callback ``ack:<incident_id>`` / ``open:<incident_id>``."""
    if not callback_data or ":" not in str(callback_data):
        raise ValueError("callback_data không hợp lệ (cần ack:<incident_id> hoặc open:<incident_id>)")
    action, key = str(callback_data).split(":", 1)
    action = action.strip()
    if action not in ("ack", "open"):
        raise ValueError(f"Hành động callback không hỗ trợ: {action}")
    row = _find_incident(core, key)
    now_dt = _as_dt(now)
    now_s = iso(now_dt)
    incident_id = row["id"]
    opened = visited = ack = False
    if action == "open":
        if row["opened_at_utc"] is None:
            core.db.conn.execute("UPDATE incidents SET opened_at_utc=? WHERE id=?", (now_s, incident_id))
        opened = True
    else:
        if row["ack_at_utc"] is None:
            late = row["escalated_at_utc"] is not None
            core.db.conn.execute(
                "UPDATE incidents SET ack_at_utc=?, acked_by=?, status='acked' WHERE id=?",
                (now_s, user or "dry-run-user", incident_id),
            )
            visited = late
        ack = True
    core.db.conn.commit()
    incident = get_incident(core, incident_id)
    answer_text = ("Đã ghi nhận kiểm tra" if action == "ack" else "Đang mở sự cố")
    edit_text = _ack_text(incident) if action == "ack" else None
    out = {"ok": True, "action": action, "opened": opened, "acknowledged": ack,
           "late_ack": visited, "incident": incident, "dry_run": dry_run,
           "answer_text": answer_text, "edited_message_text": edit_text,
           "note": DRY_RUN_NOTE if dry_run else REAL_NOTE}
    if action == "ack":
        out["status"] = incident["status"]
    return out


def escalate_overdue(core, *, now=None, outbox_path: str | Path = DEFAULT_OUTBOX,
                     dry_run: bool = True, token: str | None = None,
                     chat_id: str | None = None) -> list[dict]:
    """Leo thang sự cố chưa ack quá hạn; gửi thật nếu dry_run=False."""
    now_dt = _as_dt(now)
    rows = core._all(
        "SELECT * FROM incidents WHERE status='open' AND ack_at_utc IS NULL AND escalated_at_utc IS NULL"
    )
    escalated = []
    for row in rows:
        deadline = parse_iso(row["deadline_utc"])
        if now_dt < deadline:
            continue
        core.db.conn.execute(
            "UPDATE incidents SET status='escalated', escalated_at_utc=? WHERE id=?",
            (iso(now_dt), row["id"]),
        )
        try:
            buttons = json.loads(row["buttons_json"] or "[]")
        except Exception:
            buttons = []
        message = {
            "text": (
                f"🚨 LEO THANG SỰ CỐ #{row['id']} · quá {row['escalation_minutes']} phút chưa xác nhận\n"
                f"{row['text']}"
            ),
            "buttons": buttons,
            "escalation_minutes": row["escalation_minutes"],
        }
        dispatch = ai.send_telegram(message, dry_run=dry_run, outbox_path=outbox_path,
                                    extra={"incident_id": row["id"], "kind": "escalation",
                                           "alert_time": row["alert_time"]},
                                    token=token, chat_id=chat_id)
        incident = get_incident(core, row["id"])
        escalated.append({"incident": incident, "dispatch": dispatch})
    core.db.conn.commit()
    return escalated


def status_payload(core, *, outbox_path: str | Path = DEFAULT_OUTBOX,
                   dry_run: bool | None = None) -> dict:
    mode = telegram_mode(dry_run)
    return {**mode, "outbox": str(outbox_path), "incidents": list_incidents(core)}


# ---------------- Telegram Bot API thật (long polling) ----------------
def bot_api(token: str, method: str, payload: dict | None = None, timeout: float = 35.0):
    url = f"https://api.telegram.org/bot{token}/{method}"
    if payload is None:
        req = urllib.request.Request(url)
    else:
        req = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_updates(token: str, offset: int | None = None, timeout: int = 25) -> list[dict]:
    payload = {"timeout": timeout, "allowed_updates": ["callback_query", "message"]}
    if offset is not None:
        payload["offset"] = offset
    try:
        data = bot_api(token, "getUpdates", payload, timeout=timeout + 10)
    except (urllib.error.URLError, TimeoutError, OSError):
        return []
    return data.get("result", []) if data.get("ok") else []


def answer_callback_query(token: str, callback_query_id: str, text: str = "") -> dict:
    try:
        return bot_api(token, "answerCallbackQuery",
                       {"callback_query_id": callback_query_id, "text": text}, timeout=10)
    except Exception:
        return {"ok": False}


def edit_message_reply_markup(token: str, chat_id, message_id: int) -> dict:
    try:
        return bot_api(token, "editMessageReplyMarkup",
                       {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}},
                       timeout=10)
    except Exception:
        return {"ok": False}


def send_message_edit(token: str, chat_id, message_id: int, text: str) -> dict:
    """Sửa nội dung tin gốc (nếu không sửa được text thì ít nhất bỏ nút)."""
    try:
        return bot_api(token, "editMessageText",
                       {"chat_id": chat_id, "message_id": message_id, "text": text}, timeout=10)
    except Exception:
        return {"ok": False}


def process_update(core, update: dict, *, token: str | None = None, dry_run: bool = True,
                   outbox_path: str | Path = DEFAULT_OUTBOX) -> dict | None:
    """Xử lý một update callback_query; trả kết quả đã trả lời Telegram."""
    cq = update.get("callback_query")
    if not isinstance(cq, dict):
        return None
    data = cq.get("data")
    frm = cq.get("from") if isinstance(cq.get("from"), dict) else {}
    user = frm.get("username") or frm.get("id")
    try:
        out = handle_callback(core, data, user=str(user) if user else None,
                              dry_run=dry_run, outbox_path=outbox_path)
    except ValueError as exc:
        if token and cq.get("id"):
            answer_callback_query(token, cq["id"], str(exc))
        return {"ok": False, "reason": str(exc)}
    if token and cq.get("id"):
        out["telegram_answer"] = answer_callback_query(token, cq["id"], out.get("answer_text", ""))
        msg = cq.get("message") if isinstance(cq.get("message"), dict) else {}
        if msg.get("message_id") and msg.get("chat"):
            chat_id = msg["chat"].get("id")
            if out.get("edited_message_text"):
                res = send_message_edit(token, chat_id, msg["message_id"], out["edited_message_text"])
                if not res.get("ok"):
                    res = edit_message_reply_markup(token, chat_id, msg["message_id"])
                out["telegram_edit"] = res
            else:
                out["telegram_edit"] = edit_message_reply_markup(token, chat_id, msg["message_id"])
    return out


def poll_once(core, token: str, offset: int | None = None, *, dry_run: bool = False,
              outbox_path: str | Path = DEFAULT_OUTBOX, timeout: int = 25) -> tuple[int | None, list[dict]]:
    updates = get_updates(token, offset, timeout=timeout)
    results, next_offset = [], offset
    for upd in updates:
        next_offset = max(int(upd.get("update_id", 0)) + 1, next_offset or 0)
        res = process_update(core, upd, token=token, dry_run=dry_run, outbox_path=outbox_path)
        if res is not None:
            results.append(res)
    return next_offset, results
