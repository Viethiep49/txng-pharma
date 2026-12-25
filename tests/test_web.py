from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.config import load_settings

from core import gs1, merkle
from core.api import create_app
from core.db import Db
from core.projector import Core
from tests.test_core import CATALOG, LINK1002, lab_doc

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def web():
    db = Db(":memory:")
    db.seed_catalog(str(CATALOG))
    core = Core(db)
    core.ingest_document(lab_doc())
    pending = core.unanchored_events()
    ids = [r["id"] for r in pending]
    tree = merkle.build_tree([r["event_hash"] for r in pending])
    core.create_anchor_record(tree["root"], ids, "0x" + "ab" * 32, 7, "0xAnchorFake")
    app = create_app(core)
    with TestClient(app) as client:
        yield client, core
    db.close()


def test_pages_redirect_to_nextjs_and_assets_load_http_200(web):
    client, _ = web
    # Các trang HTML tĩnh đã được thay bằng giao diện Next.js (web/).
    expected = {
        "/": "/scan",
        "/verify": "/verify",
        "/dashboard": "/dashboard",
        "/scan": "/scan",
        "/recalls": "/recalls",
        "/telegram": "/telegram",
        "/chain": "/chain",
        "/chain/tx/0x1234": "/chain/tx/0x1234",
    }
    for path, target in expected.items():
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 307, path
        assert r.headers["location"] == "http://127.0.0.1:3000" + target, path
    # Query string (mã hộp thuốc) phải được giữ nguyên khi chuyển sang Next.js.
    r = client.get("/verify", params={"code": LINK1002}, follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"].startswith("http://127.0.0.1:3000/verify?code=")
    assert "SN1002" in r.headers["location"]

    for path in ("/assets/app.css", "/assets/app.js",
                 "/assets/vendor/leaflet/leaflet.css", "/assets/vendor/leaflet/leaflet.js",
                 "/assets/vendor/leaflet/images/marker-icon.png"):
        r = client.get(path)
        assert r.status_code == 200, path
    info = client.get("/api/chain/info").json()
    assert info["rpc_url"] == "http://127.0.0.1:8545"
    assert info["chain_id"] is None


def test_web_url_override_for_redirects():
    db = Db(":memory:")
    db.seed_catalog(str(CATALOG))
    core = Core(db)
    app = create_app(core, settings=load_settings({"WEB_URL": "https://thuocthat.example/"}))
    with TestClient(app) as client:
        r = client.get("/telegram", follow_redirects=False)
        assert r.status_code == 307
        assert r.headers["location"] == "https://thuocthat.example/telegram"
    db.close()


def test_dashboard_api_has_real_data(web):
    client, _ = web
    r = client.get("/api/dashboard")
    assert r.status_code == 200
    data = r.json()
    assert data["counts"]["events"] == 9
    assert data["counts"]["units"] == 4
    assert data["counts"]["anchors"] == 1
    assert data["counts"]["alerts"] >= 1
    assert data["counts"]["recalls"] == 0
    assert len(data["ai"]["points"]) == 98
    assert any(p["anomaly"] for p in data["ai"]["points"])
    assert data["ai"]["alerts"][0]["rule"] == "CONVEYOR_ANOMALY"
    assert data["recent_events"] and data["anchors"][0]["event_count"] == 9
    assert any(a["rule"] == "DOUBLE_DISPENSE" for a in data["alerts"])


def test_lots_and_recall_api_flow(web):
    client, core = web
    lots = client.get("/api/lots").json()
    assert len(lots) == 1 and lots[0]["lot_number"] == "LOT2611B" and lots[0]["units"] == 4

    bad = client.post("/api/recalls", json={"lot_number": "KHONG_CO", "level": 2, "reason": "x"})
    assert bad.status_code == 400
    bad2 = client.post("/api/recalls", json={"lot_number": "LOT2611B", "level": 9, "reason": "x"})
    assert bad2.status_code == 400

    r = client.post("/api/recalls", json={
        "lot_number": "LOT2611B", "level": 2, "reason": "Phát hiện tạp chất", "document_no": "QĐ-09/2026",
    })
    assert r.status_code == 200
    rec = r.json()
    assert rec["affected_units"] == 4 and rec["level"] == 2

    assert client.get("/api/recalls").json()[0]["id"] == rec["id"]
    report = client.get(f"/api/recalls/{rec['id']}/report").json()
    assert report["total"] == 4 and sum(g["count"] for g in report["by_location"]) == 4
    assert all(g["by_status"] == {"RECALLED": g["count"]} for g in report["by_location"])
    assert client.get("/api/recalls/9999/report").status_code == 404

    assert client.get("/api/verify", params={"code": LINK1002}).json()["result"] == "RECALLED"
    dash = client.get("/api/dashboard").json()
    assert dash["counts"]["recalls"] == 1
    assert any(a["rule"] in ("RECALL_PUBLISHED", "RECALLED_DISPENSE") for a in dash["alerts"])


def test_trace_has_coords_and_case_lists_units(web):
    client, _ = web
    tr = client.get("/api/trace", params={"code": LINK1002}).json()
    assert tr["journey"]
    assert any(s["lat"] is not None and s["lon"] is not None for s in tr["journey"])
    for s in tr["journey"]:
        if s["where_gln"] == "8938505000015":
            assert s["lat"] == 21.0278 and s["lon"] == 105.8342
            break
    else:
        raise AssertionError("thiếu toạ độ nhà máy trong hành trình")

    sscc = "urn:epc:id:sscc:8938505.1000000011"
    case = client.get("/api/case", params={"code": sscc})
    assert case.status_code == 200, case.text
    data = case.json()
    assert data["sscc"] == sscc and data["total"] == 4
    assert {u["serial"] for u in data["units"]} == {"SN1001", "SN1002", "SN1003", "SN1004"}
    assert data["unpacked"] is True and data["inside"] == 0

    body = "8938505" + "1000000011"
    dl = f"https://id.gs1.org/00/{body}{gs1.check_digit(body)}"
    assert client.get("/api/case", params={"code": dl}).json()["total"] == 4
    assert client.get("/api/case", params={"code": "không phải thùng"}).status_code == 400


def test_readiness_api_reports_real_checks(web):
    client, _ = web
    data = client.get("/api/readiness").json()
    assert 0 < data["overall"] <= 100
    rows = {r["nhom"]: r for r in data["rows"]}
    assert len(rows) >= 6
    assert "EPCIS 2.0 / GS1" in rows
    assert "Neo Merkle on-chain" in rows and rows["Neo Merkle on-chain"]["diem"] == 100
    assert any("Telegram" in k for k in rows)
    assert any("/" in r["bang_chung"] or r["bang_chung"] for r in data["rows"])


def test_proof_returns_public_rpc_url_not_server_rpc(web, monkeypatch):
    _, core = web
    monkeypatch.setenv("CHAIN_RPC_URL", "https://eth-sepolia.g.alchemy.com/v2/super-secret-key")
    monkeypatch.setenv("PUBLIC_RPC_URL", "https://rpc.public.example/sepolia")
    app = create_app(core)
    with TestClient(app) as client:
        r = client.get("/api/proof", params={"code": LINK1002})
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["rpc_url"] == "https://rpc.public.example/sepolia"
        assert "super-secret-key" not in r.text
    with TestClient(app) as client:
        info = client.get("/api/chain/info").json()
        assert info["rpc_url"] == "https://rpc.public.example/sepolia"
        assert "super-secret-key" not in client.get("/api/chain/info").text
