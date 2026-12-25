import json
from pathlib import Path

from fastapi.testclient import TestClient

from core import epcis, merkle
from core.api import create_app
from core.config import load_settings
from core.db import Db, translate_sql
from core.projector import Core
from tests.test_core import CATALOG, LINK1002, lab_doc

ROOT = Path(__file__).resolve().parent.parent


def _core_with_lab(event_hash_url=None):
    db = Db(":memory:")
    db.seed_catalog(str(CATALOG))
    core = Core(db, event_hash_url=event_hash_url)
    core.ingest_document(lab_doc())
    return db, core


def test_cbv_vector_hashes_and_prehash_verify():
    vec = json.loads((ROOT / "tests/vectors/cbv_hash_openepcis.json").read_text(encoding="utf-8"))
    events = vec["doc"]["epcisBody"]["eventList"]
    results = vec["result"]
    assert len(events) >= 5 and len(results) == len(events)
    for event, result in zip(events, results):
        assert result["sha-256"].startswith("ni:///sha-256;")
        assert "?ver=CBV2.0" in result["sha-256"]
        assert result["prehash"]
        assert epcis.verify_cbv_prehash(result) is True
        # sửa prehash -> kiểm tra thất bại
        bad = dict(result, prehash=result["prehash"] + "x")
        assert epcis.verify_cbv_prehash(bad) is False


def test_cbv_event_hash_batch_and_projector_store(monkeypatch):
    vec = json.loads((ROOT / "tests/vectors/cbv_hash_openepcis.json").read_text(encoding="utf-8"))
    doc = vec["doc"]
    results = vec["result"]
    calls = []

    def fake_hash(events, url, timeout=30.0):
        calls.append((len(events), url))
        return results[:len(events)]

    monkeypatch.setattr(epcis, "hash_cbv_events", fake_hash)
    db = Db(":memory:")
    db.seed_catalog(str(CATALOG))
    core = Core(db, event_hash_url="http://eventhash.test:9000")
    out = core.ingest_document(doc)
    assert calls and calls[0][1] == "http://eventhash.test:9000"
    assert out["accepted"] >= 5
    rows = core._all("SELECT prehash, hash_kind, hash_id FROM (SELECT prehash, hash_kind, id AS hash_id FROM events ORDER BY id)")
    assert rows and all(r["hash_kind"] == "cbv" and r["prehash"] for r in rows)
    assert any(r["hash_kind"] == "cbv" for r in core._all("SELECT hash_kind FROM events"))


def test_verify_detects_raw_json_tamper_and_prehash():
    db, core = _core_with_lab()
    pending = core.unanchored_events()
    tree = merkle.build_tree([r["event_hash"] for r in pending])
    core.create_anchor_record(tree["root"], [r["id"] for r in pending], "0x" + "ab" * 32, 7, "0xAnchorFake")
    # dùng event lab đầu tiên đã lưu internal; sửa raw_json trực tiếp
    row = core._one("SELECT e.*, ee.epc FROM events e JOIN event_epcs ee ON ee.event_id=e.id "
                    "WHERE ee.epc=? LIMIT 1", ("urn:epc:id:sgtin:8938505.001234.SN1002",))
    raw = json.loads(row["raw_json"])
    raw.setdefault("ilmd", {})["itemExpirationDate"] = "2099-12-31"
    db.conn.execute("UPDATE events SET raw_json=? WHERE id=?",
                    (json.dumps(raw, ensure_ascii=False, sort_keys=True), row["id"]))
    db.conn.commit()
    app = create_app(core)
    with TestClient(app) as client:
        r = client.get("/api/proof", params={"code": LINK1002})
        assert r.status_code == 200
        proof = r.json()
        assert proof["integrity"]["ok"] is False
        assert "raw_json" in proof["integrity"]["reason"] or "Dữ liệu" in proof["integrity"]["reason"]
        page = client.get("/verify", params={"code": LINK1002}, follow_redirects=False)
        assert page.status_code == 307
        assert page.headers["location"].startswith("http://127.0.0.1:3000/verify?code=")


def test_api_key_protection_and_capture_size_limit():
    db, core = _core_with_lab()
    settings = load_settings({"API_KEY": "secret-test-key"})
    app = create_app(core, settings=settings)
    with TestClient(app) as client:
        for path, payload in (("/api/recalls", {"lot_number": "LOT2611B", "level": 2, "reason": "x"}),
                              ("/capture", {"type": "EPCISDocument"}),
                              ("/api/anchor", {}),
                              ("/api/telegram/alert", {"rule": "X", "severity": "high", "text": "x"})):
            assert client.post(path, json=payload).status_code == 401, path
            assert client.post(path, json=payload, headers={"X-Api-Key": "wrong"}).status_code == 401, path
        assert client.post("/api/recalls", json={"lot_number": "LOT2611B", "level": 2, "reason": "x"},
                           headers={"X-Api-Key": "secret-test-key"}).status_code == 200
        big = {"type": "EPCISDocument", "pad": "x" * (5 * 1024 * 1024 + 10)}
        r = client.post("/capture", content=json.dumps(big),
                        headers={"X-Api-Key": "secret-test-key", "Content-Type": "application/json"})
        assert r.status_code == 413
        # GET không cần key
        assert client.get("/api/recalls").status_code == 200


def test_chain_verify_endpoint_detects_broken_chain():
    db, core = _core_with_lab()
    ok = core.verify_chain("8938505")
    assert ok["ok"] is True and ok["checked"] >= 1
    row = core._one("SELECT id, company_id, chain_hash FROM events ORDER BY chain_seq LIMIT 1")
    # sửa chain_hash của sự kiện đầu -> chuỗi gãy
    core.db.conn.execute("UPDATE events SET chain_hash=? WHERE id=?", ("00" * 32, row["id"]))
    core.db.conn.commit()
    bad = core.verify_chain("8938505")
    assert bad["ok"] is False and bad["broken"]["event_id"] == row["id"]
    app = create_app(core)
    with TestClient(app) as client:
        r = client.get("/api/chain/verify", params={"company_id": "8938505"})
        assert r.status_code == 200 and r.json()["ok"] is False


def test_postgres_sql_translation_and_db_adapter_helpers():
    assert translate_sql("SELECT * FROM t WHERE a=? AND b=?") == "SELECT * FROM t WHERE a=%s AND b=%s"
    assert translate_sql("SELECT '?' AS q, x FROM t WHERE id=?") == "SELECT '?' AS q, x FROM t WHERE id=%s"
    assert Db(":memory:").backend == "sqlite"
