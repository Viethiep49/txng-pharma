"""Thiết bị ảo: sinh khoá Ed25519, ký gói tin và phát lên MQTT.

Thiết bị thật dùng đúng giao thức này (MQTT + gói ký Ed25519 + seq chống phát lại),
nên khi thay bằng máy in/camera thật không phải sửa backend.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from core.bridge import canonical_payload


class VirtualDevice:
    def __init__(self, device_id: str, seed: str | None = None):
        self.device_id = device_id
        if seed is not None:
            key_bytes = hashlib.sha256(seed.encode("utf-8")).digest()
            self._key = Ed25519PrivateKey.from_private_bytes(key_bytes)
        else:
            self._key = Ed25519PrivateKey.generate()
        self._seq = 0

    def public_key_hex(self) -> str:
        raw = self._key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
        )
        return raw.hex()

    def build_packet(self, events: list[dict], seq: int | None = None, ts: str | None = None):
        if seq is None:
            self._seq += 1
            seq = self._seq
        payload = {
            "device_id": self.device_id,
            "pubkey": self.public_key_hex(),
            "seq": seq,
            "ts": ts or datetime.now(timezone.utc).isoformat(),
            "events": events,
        }
        signature = self._key.sign(canonical_payload(payload)).hex()
        topic = f"thuocthat/devices/{self.device_id}/events"
        body = json.dumps({"payload": payload, "signature": signature}, ensure_ascii=False)
        return topic, body

    def publish(self, client, events: list[dict], seq: int | None = None, ts: str | None = None):
        topic, body = self.build_packet(events, seq=seq, ts=ts)
        info = client.publish(topic, body, qos=1)
        info.wait_for_publish(timeout=5)
        return info
