"""Cầu nối AIoT: nhận gói MQTT đã ký Ed25519, kiểm chữ ký + danh bạ thiết bị, đẩy sự kiện vào lõi.

Định dạng gói:
  topic: thuocthat/devices/<device_id>/events
  payload: {"payload": {"device_id": "...", "seq": 1, "ts": "...", "events": [<EPCIS event>...]},
            "signature": "<hex Ed25519 trên canonical JSON của payload>"}
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .db import iso, utc_now
from .projector import Core


def canonical_payload(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


class BridgeResult(dict):
    pass


class DeviceBridge:
    def __init__(self, core: Core, chain=None, max_clock_skew_minutes: int = 60):
        self.core = core
        self.chain = chain
        self.max_skew = timedelta(minutes=max_clock_skew_minutes)

    def _registry_check(self, device_id: str, pubkey_hex: str) -> dict:
        if self.chain is not None:
            return self.chain.device_status(device_id, pubkey_hex)
        row = self.core._one("SELECT * FROM devices WHERE device_id=?", (device_id,))
        if row is None:
            return {"exists": False, "active": False, "pubkey_match": False}
        return {"exists": True, "active": bool(row["active"]),
                "pubkey_match": row["pubkey_hex"] == pubkey_hex}

    def _device_metadata(self, device_id: str) -> dict:
        meta = None
        try:
            if self.chain is not None:
                key = self.chain.device_id_bytes(device_id)
                _, _, _, _, _, meta = self.chain.devices.functions.getDevice(key).call()
            else:
                row = self.core._one("SELECT metadata FROM devices WHERE device_id=?", (device_id,))
                meta = row["metadata"] if row is not None else None
        except Exception:
            meta = None
        if isinstance(meta, str) and meta.strip().startswith("{"):
            try:
                parsed = json.loads(meta)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
        return {}

    def _check_read_points(self, device_id: str, events: list) -> str | None:
        meta = self._device_metadata(device_id)
        expected = (meta.get("location_gln") or meta.get("read_point_gln") or meta.get("gln"))
        if not expected:
            return None
        expected = str(expected).replace(" ", "")
        for idx, ev in enumerate(events or []):
            if not isinstance(ev, dict):
                continue
            rp = ev.get("readPoint")
            rp_id = rp.get("id") if isinstance(rp, dict) else None
            if isinstance(rp_id, str) and rp_id.startswith("urn:epc:id:sgln:"):
                digits = "".join(ch for ch in rp_id.split(":", 3)[-1] if ch.isdigit())
                # GLN 13 số: lấy 13 chữ số đầu sau khi bỏ dấu phân cách SGLN
                gln = "".join(ch for ch in rp_id.split("urn:epc:id:sgln:", 1)[1] if ch.isdigit())
                # SGLN: company(7)+location(5)+extension(1) => GLN thường là 13 số (company+location+check)
                rp_id_norm = rp_id
            else:
                rp_id_norm = str(rp_id or "")
            candidates = {rp_id_norm, rp_id_norm.split(":", 1)[-1] if ":" in rp_id_norm else rp_id_norm}
            if isinstance(rp_id, str):
                from . import gs1
                gln = gs1.sgln_to_gln(rp_id)
                if gln:
                    candidates.add(gln)
            if expected not in candidates and not any(c.endswith(expected) for c in candidates if isinstance(c, str)):
                return f"Sự kiện #{idx} có readPoint {rp_id!r} không khớp vị trí đăng ký {expected} của thiết bị {device_id}"
        return None

    def handle_packet(self, topic: str, raw: bytes | str) -> dict:
        try:
            data = json.loads(raw)
        except Exception as exc:
            return {"ok": False, "reason": f"JSON không hợp lệ: {exc}"}
        payload = data.get("payload")
        signature = data.get("signature")
        if not isinstance(payload, dict) or not isinstance(signature, str):
            return {"ok": False, "reason": "Thiếu payload/signature"}
        device_id = payload.get("device_id")
        topic_parts = topic.split("/")
        if len(topic_parts) >= 3 and device_id != topic_parts[2]:
            return {"ok": False, "reason": "device_id không khớp topic"}

        pubkey_hex = payload.get("pubkey")
        # Trường hợp thông thường: lấy pubkey đã đăng ký theo device_id từ chain/local registry
        if self.chain is not None and device_id:
            key = self.chain.device_id_bytes(device_id)
            pub_hash, owner, active, _, _, _ = self.chain.devices.functions.getDevice(key).call()
            if owner.lower() == "0x0000000000000000000000000000000000000000":
                return {"ok": False, "reason": f"Thiết bị {device_id} chưa đăng ký trong DeviceRegistry", "device_id": device_id}
            # Lấy pubkey từ gói, kiểm hash khớp chain
            if not pubkey_hex:
                return {"ok": False, "reason": "Gói thiếu pubkey để đối chiếu DeviceRegistry", "device_id": device_id}
            expected = self.chain.pubkey_hash(pubkey_hex)
            if bytes(pub_hash) != expected:
                return {"ok": False, "reason": f"Khoá công khai không khớp DeviceRegistry cho {device_id}", "device_id": device_id}
            if not active:
                return {"ok": False, "reason": f"Thiết bị {device_id} đã bị thu hồi", "device_id": device_id}
        else:
            if not pubkey_hex:
                return {"ok": False, "reason": "Thiếu pubkey"}
            status = self._registry_check(device_id, pubkey_hex)
            if not status["exists"]:
                return {"ok": False, "reason": f"Thiết bị {device_id} chưa đăng ký", "device_id": device_id}
            if not status["active"]:
                return {"ok": False, "reason": f"Thiết bị {device_id} đã bị thu hồi", "device_id": device_id}
            if not status["pubkey_match"]:
                return {"ok": False, "reason": f"Khoá công khai không khớp cho {device_id}", "device_id": device_id}

        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex.removeprefix("0x"))).verify(
                bytes.fromhex(signature.removeprefix("0x")), canonical_payload(payload)
            )
        except (InvalidSignature, ValueError) as exc:
            return {"ok": False, "reason": f"Chữ ký Ed25519 không hợp lệ ({device_id}): {exc}", "device_id": device_id}

        # chống phát lại: seq tăng dần, timestamp không quá lệch
        seq = payload.get("seq")
        ts_raw = payload.get("ts")
        if not isinstance(seq, int) or not ts_raw:
            return {"ok": False, "reason": "Thiếu seq/ts", "device_id": device_id}
        try:
            ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
        except Exception:
            return {"ok": False, "reason": "ts sai định dạng", "device_id": device_id}
        if abs((utc_now() - ts).total_seconds()) > self.max_skew.total_seconds():
            return {"ok": False, "reason": "Gói quá cũ hoặc lệch giờ quá ngưỡng", "device_id": device_id}
        seen = self.core._one("SELECT last_seq FROM device_seen WHERE device_id=?", (device_id,))
        if seen is not None and seq <= seen["last_seq"]:
            return {"ok": False, "reason": f"Phát lại gói cũ (seq {seq} <= {seen['last_seq']})", "device_id": device_id}

        events = payload.get("events") or []
        if not isinstance(events, list):
            return {"ok": False, "reason": "events phải là mảng", "device_id": device_id}
        rp_error = self._check_read_points(device_id, events)
        if rp_error:
            return {"ok": False, "reason": rp_error, "device_id": device_id}
        # Một giao dịch duy nhất: nạp sự kiện + cập nhật seq, lỗi giữa chừng thì rollback
        try:
            result = self.core.ingest_raw_events(events, commit=False)
            self.core.db.conn.execute(
                "INSERT INTO device_seen(device_id,last_seq,last_ts) VALUES (?,?,?) "
                "ON CONFLICT(device_id) DO UPDATE SET last_seq=excluded.last_seq, last_ts=excluded.last_ts",
                (device_id, seq, iso(ts)),
            )
            self.core.db.conn.commit()
        except Exception as exc:
            try:
                self.core.db.conn.rollback()
            except Exception:
                pass
            return {"ok": False, "reason": f"Lỗi giao dịch khi nạp sự kiện: {exc}", "device_id": device_id}
        return {"ok": True, "device_id": device_id, "seq": seq, **result}
