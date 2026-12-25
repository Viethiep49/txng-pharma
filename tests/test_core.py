import json
from pathlib import Path

import pytest

from core import gs1, merkle
from core.db import Db
from core.projector import Core

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "data/seed/catalog.json"
LAB_FLOW = ROOT / "data/seed/lab_flow_pharma.json"
SN1001 = "urn:epc:id:sgtin:8938505.001234.SN1001"
SN1002 = "urn:epc:id:sgtin:8938505.001234.SN1002"
LINK1002 = "https://id.gs1.org/01/08938505012346/21/SN1002/10/LOT2611B"


@pytest.fixture()
def core():
    db = Db(":memory:")
    db.seed_catalog(str(CATALOG))
    yield Core(db)
    db.close()


def lab_doc():
    return json.loads(LAB_FLOW.read_text(encoding="utf-8"))


def test_gs1_roundtrip():
    gtin, serial, prefix = gs1.parse_sgtin_urn(SN1001)
    assert (gtin, serial, prefix) == ("08938505012346", "SN1001", "8938505")
    assert gs1.is_valid_gtin(gtin)
    assert gs1.to_sgtin_urn(gtin, serial, prefix) == SN1001
    assert gs1.parse_scan_code(LINK1002) == ("08938505012346", "SN1002")
    assert gs1.parse_scan_code("không phải mã") is None
    gln = gs1.sgln_to_gln("urn:epc:id:sgln:8938505.00001.0")
    assert gln == "893850500001" + gs1.check_digit("893850500001")


def test_lab_flow_states_trace_verify_alerts(core):
    res = core.ingest_document(lab_doc())
    assert res["accepted"] == 9
    assert res["duplicates"] == 0
    assert res["rejected"] == []

    # BR-08: nạp lại cùng tài liệu -> tất cả là trùng
    again = core.ingest_document(lab_doc())
    assert again["accepted"] == 0 and again["duplicates"] == 9

    tr = core.trace(SN1001)
    assert len(tr["journey"]) == 9
    assert "urn:epc:id:sscc:8938505.1000000011" in {s["via"] for s in tr["journey"] if s["via"]}
    assert tr["unit"]["status"] == "DISPENSED"
    assert tr["unit"]["suspect"] is True

    rules = [a["rule"] for a in core._all("SELECT rule FROM alerts")]
    assert "DOUBLE_DISPENSE" in rules
    # BR-14: không tự kết luận "giả"; verify trả SUSPECT (đang xác minh)
    assert core.verify(SN1001)["result"] == "SUSPECT"
    assert core.verify(LINK1002)["result"] == "VALID"

    lot = core.lot_units("LOT2611B")
    assert lot["total"] == 4
    assert sum(g["count"] for g in lot["by_location"]) == 4

    # chuỗi băm tuần tự và không trùng
    evs = core._all("SELECT event_hash, chain_seq, chain_hash FROM events ORDER BY id")
    assert [e["chain_seq"] for e in evs] == list(range(1, 10))
    assert len({e["chain_hash"] for e in evs}) == 9


def test_br01_duplicate_commissioning(core):
    core.ingest_document(lab_doc())
    ev = lab_doc()["epcisBody"]["eventList"][0]
    ev["eventTime"] = "2026-11-18T08:01:00.000+07:00"  # hash khác nhưng serial đã tồn tại
    res = core.ingest_raw_events([ev])
    assert res["accepted"] == 0
    assert any(r["reason"].startswith("Serial") for r in res["rejected"])
    assert any(a["rule"] == "DUPLICATE_COMMISSIONING" for a in res["alerts"])


def test_unknown_serial_and_unregistered_location(core):
    core.ingest_document(lab_doc())
    ev = lab_doc()["epcisBody"]["eventList"][5]
    ev["epcList"] = ["urn:epc:id:sgtin:8938505.001234.SN9999"]
    ev["eventTime"] = "2026-11-19T12:00:00.000+07:00"
    res = core.ingest_raw_events([ev])
    assert res["accepted"] == 0
    assert any(a["rule"] == "UNKNOWN_SERIAL" for a in res["alerts"])

    ev2 = json.loads(json.dumps(lab_doc()["epcisBody"]["eventList"][2]))
    ev2["readPoint"]["id"] = "urn:epc:id:sgln:8939999.00001.0"
    ev2["eventTime"] = "2026-11-19T13:00:00.000+07:00"
    res2 = core.ingest_raw_events([ev2])
    assert res2["accepted"] == 0
    assert any(a["rule"] == "UNREGISTERED_LOCATION" for a in res2["alerts"])


def test_expired_dispense_alert(core):
    commission = json.loads(json.dumps(lab_doc()["epcisBody"]["eventList"][0]))
    commission["epcList"] = ["urn:epc:id:sgtin:8938505.001234.SN2001"]
    commission["ilmd"]["cbvmda:itemExpirationDate"] = "2020-01-01"
    commission["eventTime"] = "2019-01-01T08:00:00.000+07:00"
    r1 = core.ingest_raw_events([commission])
    assert r1["accepted"] == 1

    dispense = {
        "type": "ObjectEvent", "eventTime": "2026-11-19T10:00:00.000+07:00",
        "eventTimeZoneOffset": "+07:00", "action": "OBSERVE", "bizStep": "dispensing",
        "disposition": "dispensed",
        "epcList": ["urn:epc:id:sgtin:8938505.001234.SN2001"],
        "readPoint": {"id": "urn:epc:id:sgln:8938700.00001.0"},
        "bizLocation": {"id": "urn:epc:id:sgln:8938700.00001.0"},
    }
    r2 = core.ingest_raw_events([dispense])
    assert r2["accepted"] == 1
    assert any(a["rule"] == "EXPIRED_DISPENSE" for a in r2["alerts"])
    assert core.verify("urn:epc:id:sgtin:8938505.001234.SN2001")["result"] == "EXPIRED"


class _FakeRecallsContract:
    address = "0xRecallRegistryFake"


class _FakeChain:
    def __init__(self):
        self.recalls = _FakeRecallsContract()
        self.calls = []

    def publish_recall(self, lot_number, level, reason, document_no):
        self.calls.append((lot_number, level, reason, document_no))
        return {"tx_hash": "0x" + "11" * 32, "block_number": 9}


def test_recall_flow_blocks_dispense_and_reports_locations(core):
    core.ingest_document(lab_doc())
    chain = _FakeChain()
    rec = core.create_recall("LOT2611B", 2, "Phát hiện tạp chất", "QĐ-01/2026", chain=chain)
    assert rec["level"] == 2 and rec["affected_units"] == 4
    assert rec["tx_hash"] == "0x" + "11" * 32
    assert chain.calls == [("LOT2611B", 2, "Phát hiện tạp chất", "QĐ-01/2026")]
    assert core.list_recalls()[0]["lot_number"] == "LOT2611B"

    # toàn bộ serial trong lô -> RECALLED; quét trả RECALLED
    assert all(u["status"] == "RECALLED" for u in core._all("SELECT status FROM units WHERE lot_number='LOT2611B'"))
    assert core.verify(SN1002)["result"] == "RECALLED"
    assert core.verify(SN1001)["result"] == "RECALLED"

    # bán hàng đã thu hồi -> cảnh báo RECALLED_DISPENSE, không chuyển sang DISPENSED
    dispense = {
        "type": "ObjectEvent", "eventTime": "2026-11-23T10:00:00.000+07:00",
        "eventTimeZoneOffset": "+07:00", "action": "OBSERVE", "bizStep": "dispensing",
        "disposition": "dispensed", "epcList": [SN1002],
        "readPoint": {"id": "urn:epc:id:sgln:8938700.00001.0"},
        "bizLocation": {"id": "urn:epc:id:sgln:8938700.00001.0"},
    }
    res = core.ingest_raw_events([dispense])
    assert res["accepted"] == 1
    assert any(a["rule"] == "RECALLED_DISPENSE" for a in res["alerts"])
    assert core._one("SELECT status FROM units WHERE sgtin=?", (SN1002,))["status"] == "RECALLED"

    report = core.recall_report(rec["id"])
    assert report["lot"] == "LOT2611B" and report["total"] == 4
    assert sum(g["count"] for g in report["by_location"]) == 4
    assert all(g["by_status"] == {"RECALLED": g["count"]} for g in report["by_location"])
    assert report["tx_hash"] == rec["tx_hash"]

    with pytest.raises(ValueError):
        core.create_recall("LOT2611B", 9, "x")
    with pytest.raises(ValueError):
        core.create_recall("KHONG-TON-TAI", 1, "x")


def test_merkle_proofs_all_positions():
    hashes = [f"sha256:{i:064x}" for i in range(7)]
    tree = merkle.build_tree(hashes)
    for i, h in enumerate(hashes):
        proof = merkle.proof_for_index(hashes, i)
        assert proof["root"] == tree["root"]
        assert merkle.verify_event_hash(h, proof["proof"], tree["root"])
    bad = merkle.proof_for_index(hashes, 2)
    assert not merkle.verify_event_hash("sha256:" + "ff" * 32, bad["proof"], tree["root"])
