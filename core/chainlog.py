"""Giải mã log sự kiện của 3 hợp đồng (dùng cho test và đối chiếu trang /chain)."""
from __future__ import annotations

from eth_utils import keccak

ROOT_ANCHORED = "RootAnchored(uint256,bytes32,address,uint32)"
DEVICE_REGISTERED = "DeviceRegistered(bytes32,bytes32,address,string)"
RECALL_PUBLISHED = "RecallPublished(uint256,bytes32,uint8,address,string,string)"

TOPIC_ROOT_ANCHORED = "0x" + keccak(text=ROOT_ANCHORED).hex()
TOPIC_DEVICE_REGISTERED = "0x" + keccak(text=DEVICE_REGISTERED).hex()
TOPIC_RECALL_PUBLISHED = "0x" + keccak(text=RECALL_PUBLISHED).hex()


def _strip0x(value: str) -> str:
    return value[2:] if value.startswith("0x") else value


def _topic_hex(topic: str) -> str:
    return "0x" + _strip0x(topic).lower()


def _topic_bytes32(topic: str) -> str:
    return _topic_hex(topic)


def _topic_address(topic: str) -> str:
    return "0x" + _strip0x(topic).lower()[-40:]


def _data_bytes(log: dict) -> bytes:
    return bytes.fromhex(_strip0x(log.get("data") or "0x"))


def _word(data: bytes, index: int) -> bytes:
    start = index * 32
    chunk = data[start:start + 32]
    if len(chunk) < 32:
        raise ValueError("Log data quá ngắn")
    return chunk


def _decode_abi_string(data: bytes, offset: int) -> str:
    if offset < 0 or offset + 32 > len(data):
        raise ValueError("Offset chuỗi không hợp lệ")
    length = int.from_bytes(data[offset:offset + 32], "big")
    start = offset + 32
    end = start + length
    if end > len(data):
        raise ValueError("Độ dài chuỗi vượt quá data")
    return data[start:end].decode("utf-8")


def decode_root_anchored(log: dict) -> dict:
    topics = log.get("topics") or []
    if len(topics) < 4:
        raise ValueError("RootAnchored thiếu topic")
    data = _data_bytes(log)
    return {
        "type": "RootAnchored",
        "id": int(topics[1], 16),
        "root": _topic_bytes32(topics[2]),
        "submitter": _topic_address(topics[3]),
        "event_count": int.from_bytes(_word(data, 0), "big"),
    }


def decode_device_registered(log: dict) -> dict:
    topics = log.get("topics") or []
    if len(topics) < 4:
        raise ValueError("DeviceRegistered thiếu topic")
    data = _data_bytes(log)
    offset = int.from_bytes(_word(data, 0), "big")
    metadata = _decode_abi_string(data, offset)
    return {
        "type": "DeviceRegistered",
        "device_id": _topic_bytes32(topics[1]),
        "pub_key_hash": _topic_bytes32(topics[2]),
        "owner": _topic_address(topics[3]),
        "metadata": metadata,
    }


def decode_recall_published(log: dict) -> dict:
    topics = log.get("topics") or []
    if len(topics) < 4:
        raise ValueError("RecallPublished thiếu topic")
    data = _data_bytes(log)
    level = int.from_bytes(_word(data, 0), "big")
    reason_offset = int.from_bytes(_word(data, 1), "big")
    document_offset = int.from_bytes(_word(data, 2), "big")
    return {
        "type": "RecallPublished",
        "id": int(topics[1], 16),
        "lot_hash": _topic_bytes32(topics[2]),
        "level": level,
        "issuer": _topic_address(topics[3]),
        "reason": _decode_abi_string(data, reason_offset),
        "document_no": _decode_abi_string(data, document_offset),
    }


def decode_log(log: dict) -> dict | None:
    topics = log.get("topics") or []
    if not topics:
        return None
    topic0 = _topic_hex(topics[0])
    if topic0 == TOPIC_ROOT_ANCHORED.lower():
        return decode_root_anchored(log)
    if topic0 == TOPIC_DEVICE_REGISTERED.lower():
        return decode_device_registered(log)
    if topic0 == TOPIC_RECALL_PUBLISHED.lower():
        return decode_recall_published(log)
    return None
