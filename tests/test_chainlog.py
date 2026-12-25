"""Kiểm tra giải mã log sự kiện on-chain (dùng cho trang /chain)."""
from eth_abi import encode
from eth_utils import keccak

from core import chainlog


def _topic_addr(addr: str) -> str:
    return "0x" + "00" * 12 + addr.lower().replace("0x", "")


def _topic_uint(value: int) -> str:
    return "0x" + format(value, "064x")


def _topic_bytes32(hex_value: str) -> str:
    return "0x" + hex_value.replace("0x", "").rjust(64, "0")


def test_topic_hashes_match_contract_events():
    assert chainlog.TOPIC_ROOT_ANCHORED == "0x" + keccak(
        text="RootAnchored(uint256,bytes32,address,uint32)").hex()
    assert chainlog.TOPIC_DEVICE_REGISTERED == "0x" + keccak(
        text="DeviceRegistered(bytes32,bytes32,address,string)").hex()
    assert chainlog.TOPIC_RECALL_PUBLISHED == "0x" + keccak(
        text="RecallPublished(uint256,bytes32,uint8,address,string,string)").hex()


def test_decode_root_anchored():
    root = "0x" + "ab" * 32
    submitter = "0x" + "12" * 20
    log = {
        "topics": [
            chainlog.TOPIC_ROOT_ANCHORED,
            _topic_uint(7),
            root,
            _topic_addr(submitter),
        ],
        "data": "0x" + encode(["uint32"], [9]).hex(),
    }
    out = chainlog.decode_log(log)
    assert out["type"] == "RootAnchored"
    assert out["id"] == 7
    assert out["root"] == root
    assert out["submitter"] == submitter
    assert out["event_count"] == 9


def test_decode_device_registered_with_utf8_metadata():
    device_id = "0x" + "cd" * 32
    pub_key_hash = "0x" + "ef" * 32
    owner = "0x" + "34" * 20
    meta = "Máy in mã chuyền 2"
    log = {
        "topics": [
            chainlog.TOPIC_DEVICE_REGISTERED,
            device_id,
            pub_key_hash,
            _topic_addr(owner),
        ],
        "data": "0x" + encode(["string"], [meta]).hex(),
    }
    out = chainlog.decode_log(log)
    assert out["type"] == "DeviceRegistered"
    assert out["device_id"] == device_id
    assert out["pub_key_hash"] == pub_key_hash
    assert out["owner"] == owner
    assert out["metadata"] == meta


def test_decode_recall_published_with_two_strings():
    lot_hash = "0x" + "56" * 32
    issuer = "0x" + "78" * 20
    reason = "Phát hiện tạp chất trong lô"
    doc_no = "QĐ-01/2026"
    log = {
        "topics": [
            chainlog.TOPIC_RECALL_PUBLISHED,
            _topic_uint(3),
            lot_hash,
            _topic_addr(issuer),
        ],
        "data": "0x" + encode(["uint8", "string", "string"], [2, reason, doc_no]).hex(),
    }
    out = chainlog.decode_log(log)
    assert out["type"] == "RecallPublished"
    assert out["id"] == 3
    assert out["lot_hash"] == lot_hash
    assert out["issuer"] == issuer
    assert out["level"] == 2
    assert out["reason"] == reason
    assert out["document_no"] == doc_no


def test_unknown_and_empty_logs_return_none():
    assert chainlog.decode_log({"topics": [], "data": "0x"}) is None
    assert chainlog.decode_log({"topics": ["0x" + "00" * 32], "data": "0x"}) is None
