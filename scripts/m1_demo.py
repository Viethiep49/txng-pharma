#!/usr/bin/env python3
"""Demo end-to-end: thiết bị ảo -> MQTT -> cầu nối ký Ed25519 -> lõi EPCIS/nghiệp vụ
-> Merkle root -> Anvil AnchorRegistry/DeviceRegistry -> /api/verify + /verify
-> AI dây chuyền (EWMA + Isolation Forest) -> tin Telegram (dry-run nếu không có token).

Chạy từ gốc repo:  .venv/bin/python scripts/m1_demo.py
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from web3 import Web3  # noqa: E402

from core import ai, merkle, telegram as tg  # noqa: E402
from core.anchor import anchor_pending  # noqa: E402
from core.api import create_app  # noqa: E402
from core.chain import ChainClient  # noqa: E402
from core.config import load_deployment, save_deployment  # noqa: E402
from core.db import Db  # noqa: E402
from core.projector import Core  # noqa: E402
from iot.bridge.mqtt_bridge import make_mqtt_client, start_mqtt_bridge  # noqa: E402
from iot.devices.sim import VirtualDevice  # noqa: E402

ARTIFACTS = ROOT / "artifacts"
SEED_CATALOG = ROOT / "data/seed/catalog.json"
LAB_FLOW = ROOT / "data/seed/lab_flow_pharma.json"
# Khoá tài khoản #0 mặc định, công khai của Anvil: chỉ dùng cho chain cục bộ.
ANVIL_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
ANVIL_PORT = 8545
MQTT_PORT = 1884


def find_bin(name: str, extra=()):
    for cand in [shutil.which(name), *extra]:
        if cand and Path(cand).exists():
            return str(cand)
    raise FileNotFoundError(f"Không tìm thấy {name}. Cài Foundry/Mosquitto trước.")


def wait_port(port: int, timeout: float = 15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.15)
    return False


def deploy_contracts(forge: str, rpc_url: str, private_key: str | None = None,
                     network: str | None = None):
    """Triển khai 3 hợp đồng, ghi deployments/<chainId>.json và trả thông tin file."""
    env = dict(os.environ)
    env["PATH"] = f"{Path(forge).parent}:{env.get('PATH', '')}"
    key = private_key or ANVIL_KEY
    w3 = Web3(Web3.HTTPProvider(rpc_url))
    chain_id = int(w3.eth.chain_id)
    out = {}
    for name in ("AnchorRegistry", "DeviceRegistry", "RecallRegistry"):
        cmd = [forge, "create", "--broadcast", "--json", "--rpc-url", rpc_url,
               "--private-key", key, f"src/{name}.sol:{name}"]
        res = subprocess.run(cmd, cwd=ROOT / "contracts", env=env, capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise RuntimeError(f"forge create {name} lỗi:\n{res.stdout}\n{res.stderr}")
        info = json.loads(res.stdout)
        tx_hash = info["transactionHash"]
        receipt = w3.eth.get_transaction_receipt(tx_hash)
        block_num = int(receipt["blockNumber"])
        block = w3.eth.get_block(block_num)
        out[name] = {
            "address": info["deployedTo"],
            "tx_hash": tx_hash,
            "block": block_num,
            "deployed_at": datetime.fromtimestamp(int(block["timestamp"]), tz=timezone.utc).isoformat(),
        }
    path = save_deployment(chain_id, out, network=network or ("anvil" if chain_id == 31337 else None))
    return {"chain_id": chain_id, "deployments_file": str(path), "contracts": out}


def main():
    ARTIFACTS.mkdir(exist_ok=True)
    forge = find_bin("forge", [os.path.expanduser("~/.foundry/bin/forge")])
    anvil = find_bin("anvil", [os.path.expanduser("~/.foundry/bin/anvil")])
    mosquitto = find_bin("mosquitto", ["/opt/homebrew/sbin/mosquitto", "/opt/homebrew/bin/mosquitto"])

    procs = []
    bridge = None
    dev_client = None
    summary = {"started_at": datetime.now(timezone.utc).isoformat()}
    try:
        # 0. DB sạch + seed danh mục
        db_path = ARTIFACTS / "m1.db"
        if db_path.exists():
            db_path.unlink()
        db = Db(str(db_path))
        db.seed_catalog(str(SEED_CATALOG))
        core = Core(db)

        # 1. Anvil
        if not wait_port(ANVIL_PORT, timeout=1.0):
            p = subprocess.Popen([anvil, "--port", str(ANVIL_PORT), "--silent"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            procs.append(p)
            if not wait_port(ANVIL_PORT, timeout=20):
                raise RuntimeError("Anvil không khởi động được")
        rpc_url = f"http://127.0.0.1:{ANVIL_PORT}"

        # 2. Deploy hợp đồng, đọc lại địa chỉ từ deployments/<chainId>.json
        dep = deploy_contracts(forge, rpc_url)
        contracts = load_deployment(dep["chain_id"], path=dep["deployments_file"])["contracts"]
        summary["contracts"] = contracts
        summary["deployments_file"] = dep["deployments_file"]
        chain = ChainClient(rpc_url, ANVIL_KEY, contracts["AnchorRegistry"]["address"],
                            contracts["DeviceRegistry"]["address"], contracts["RecallRegistry"]["address"])

        # 3. Thiết bị ảo + đăng ký khoá trên DeviceRegistry
        printer = VirtualDevice("printer-01", seed="thuocthat-demo-printer-01")
        packer = VirtualDevice("packing-01", seed="thuocthat-demo-packing-01")
        camera = VirtualDevice("camera-01", seed="thuocthat-demo-camera-01")
        distributor = VirtualDevice("distributor-01", seed="thuocthat-demo-distributor-01")
        pharmacy_c = VirtualDevice("pharmacy-01", seed="thuocthat-demo-pharmacy-01")
        pharmacy_d = VirtualDevice("pharmacy-02", seed="thuocthat-demo-pharmacy-02")
        fake = VirtualDevice("fake-printer-99", seed="thuocthat-demo-fake")
        devices = {}
        for dev, meta in (
            (printer, json.dumps({"name": "Máy in mã chuyền 2", "location_gln": "8938505000015"}, ensure_ascii=False)),
            (packer, json.dumps({"name": "Trạm đóng thùng chuyền 2", "location_gln": "8938505000015"}, ensure_ascii=False)),
            (camera, json.dumps({"name": "Camera kiểm hộp chuyền 2", "location_gln": "8938505000015"}, ensure_ascii=False)),
            (distributor, json.dumps({"name": "Thiết bị kho phân phối B", "location_gln": "8938600000019"}, ensure_ascii=False)),
            (pharmacy_c, json.dumps({"name": "Thiết bị nhà thuốc C", "location_gln": "8938700000018"}, ensure_ascii=False)),
            (pharmacy_d, json.dumps({"name": "Thiết bị nhà thuốc D", "location_gln": "8938800000017"}, ensure_ascii=False)),
        ):
            reg = chain.register_device(dev.device_id, dev.public_key_hex(), meta)
            devices[dev.device_id] = {"pubkey": dev.public_key_hex(), **reg}
        summary["devices"] = devices
        summary["device_registry_count"] = chain.devices.functions.deviceCount().call()

        # 4. Mosquitto + cầu nối MQTT
        mq = subprocess.Popen([mosquitto, "-p", str(MQTT_PORT)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(mq)
        if not wait_port(MQTT_PORT, timeout=10):
            raise RuntimeError("Mosquitto không khởi động được")
        bridge = start_mqtt_bridge(core, chain, port=MQTT_PORT)
        dev_client = make_mqtt_client()

        # 5. Phát sự kiện thật (ký Ed25519) + 1 gói từ thiết bị giả
        lab = json.loads(LAB_FLOW.read_text(encoding="utf-8"))["epcisBody"]["eventList"]
        plan = [
            (printer, [lab[0]]),       # commissioning 4 hộp tại nhà máy
            (packer, [lab[1]]),        # packing tại nhà máy
            (printer, [lab[2]]),       # shipping pallet từ nhà máy
            (distributor, [lab[3]]),   # receiving pallet tại kho phân phối
            (distributor, [lab[4]]),   # unpacking tại kho phân phối
            (distributor, [lab[5]]),   # shipping 2 hộp từ kho phân phối
            (pharmacy_c, [lab[6]]),    # receiving 2 hộp tại nhà thuốc C
            (pharmacy_c, [lab[7]]),    # dispensing SN1001 tại nhà thuốc C
            (pharmacy_d, [lab[8]]),    # dispensing lại SN1001 tại nhà thuốc D -> cảnh báo
        ]
        for dev, events in plan:
            dev.publish(dev_client, events)

        fake_event = json.loads(json.dumps(lab[0]))
        fake_event["epcList"] = ["urn:epc:id:sgtin:8938505.001234.SN9999"]
        fake_event["eventTime"] = "2026-11-18T08:05:00.000+07:00"
        fake.publish(dev_client, [fake_event])

        results = bridge["wait_for"](len(plan) + 1, timeout=20)
        summary["packets_received"] = len(results)
        real_packets = [r for r in results if r.get("ok")]
        fake_packets = [r for r in results if not r.get("ok")]
        summary["real_packets"] = len(real_packets)
        summary["fake_packets_rejected"] = [r.get("reason") for r in fake_packets]
        summary["accepted_events"] = sum(r.get("accepted", 0) for r in real_packets)
        if len(real_packets) != len(plan) or len(fake_packets) != 1:
            raise RuntimeError(f"Số gói không như mong đợi: real={len(real_packets)}, fake={len(fake_packets)}, all={results}")

        # 6. Kiểm tra trạng thái + cảnh báo nghiệp vụ
        sn1001 = "urn:epc:id:sgtin:8938505.001234.SN1001"
        sn1002 = "urn:epc:id:sgtin:8938505.001234.SN1002"
        link1002 = "https://id.gs1.org/01/08938505012346/21/SN1002/10/LOT2611B"
        trace = core.trace(sn1001)
        summary["trace_sn1001_steps"] = len(trace["journey"])
        summary["trace_sn1001_via_sscc"] = sorted({s["via"] for s in trace["journey"] if s["via"]})
        alerts = [dict(r) for r in core._all("SELECT * FROM alerts ORDER BY id")]
        summary["business_alerts"] = [{"rule": a["rule"], "severity": a["severity"], "sgtin": a["sgtin"]} for a in alerts]
        if not any(a["rule"] == "DOUBLE_DISPENSE" for a in alerts):
            raise RuntimeError("Không sinh được cảnh báo DOUBLE_DISPENSE")
        verify1002 = core.verify(link1002)
        summary["verify_sn1002_before_anchor"] = verify1002["result"]

        # 7. Neo Merkle root lên Anvil
        anchor = anchor_pending(core, chain)
        if anchor is None:
            raise RuntimeError("Không có sự kiện để neo")
        summary["anchor"] = anchor
        proof = core.proof_for_code(link1002)
        summary["proof"] = {
            "event_hash": proof["event_hash"], "merkle_proof_len": len(proof["merkle_proof"]),
            "root": proof["root"], "leaf": proof["leaf"],
            "proof_ok": merkle.verify_event_hash(proof["event_hash"], proof["merkle_proof"], proof["root"]),
            "chain_root_matches": chain.anchored_at(proof["root"]) > 0,
        }
        if not summary["proof"]["proof_ok"] or not summary["proof"]["chain_root_matches"]:
            raise RuntimeError("Merkle proof hoặc root trên chain không khớp")

        # 7b. Thu hồi lô LOT2611B trên Anvil (RecallRegistry) + chặn bán
        recall = core.create_recall("LOT2611B", 2, "Phát hiện tạp chất trong lô (demo)",
                                    "QD-DEMO-01/2026", chain=chain)
        summary["recall"] = recall
        summary["recall_chain_count"] = int(chain.recalls.functions.count().call())
        summary["verify_sn1002_after_recall"] = core.verify(link1002)["result"]
        dispense_blocked = json.loads(json.dumps(lab[8]))
        dispense_blocked["eventTime"] = "2026-11-23T10:00:00.000+07:00"
        dispense_blocked["epcList"] = [sn1002]
        rec_res = core.ingest_raw_events([dispense_blocked])
        summary["recall_dispense_alerts"] = [a["rule"] for a in rec_res["alerts"]]

        # 7c. Neo đợt 2: root đợt 1 vẫn phải kiểm được (lỗi cũ: /verify chỉ so latestRoot)
        anchor2 = anchor_pending(core, chain)
        summary["anchor_batch2"] = anchor2
        summary["old_root_still_anchored"] = (
            anchor2 is not None
            and chain.latest_root().lower() != anchor["merkle_root"].lower()
            and chain.anchored_at(anchor["merkle_root"]) > 0
        )
        if not summary["old_root_still_anchored"]:
            raise RuntimeError("Root đợt 1 không còn kiểm được sau khi neo đợt 2")
        report = core.recall_report(recall["id"])
        summary["recall_report"] = {"total": report["total"], "locations": len(report["by_location"]),
                                    "all_recalled": all(g["by_status"] == {"RECALLED": g["count"]} for g in report["by_location"])}
        if summary["verify_sn1002_after_recall"] != "RECALLED" or "RECALLED_DISPENSE" not in summary["recall_dispense_alerts"]:
            raise RuntimeError("Luồng thu hồi chưa chặn đúng việc bán hàng đã thu hồi")

        # 8. AI dây chuyền + tin Telegram (dry-run)
        metrics = ai.generate_conveyor_metrics()
        ai_out = ai.detect_conveyor_anomalies(metrics)
        summary["ai"] = {
            "points": len(ai_out["points"]),
            "anomaly_points": sum(1 for p in ai_out["points"] if p["anomaly"]),
            "alerts": len(ai_out["alerts"]),
            "baseline": ai_out["baseline"],
        }
        if not ai_out["alerts"]:
            raise RuntimeError("AI không phát hiện được bất thường đã tiêm")
        telegram_msg = ai.format_telegram_alert(ai_out["alerts"][0])
        alert_time = ai_out["alerts"][0]["time"]
        outbox_file = ARTIFACTS / "telegram_outbox.json"
        if outbox_file.exists():
            outbox_file.unlink()
        t0 = datetime.now(timezone.utc)
        tg_dispatch = tg.dispatch_alert(core, telegram_msg, alert_time=alert_time, rule=ai_out["alerts"][0]["rule"],
                                        severity=ai_out["alerts"][0]["severity"], dry_run=True,
                                        outbox_path=outbox_file, now=t0)
        open_res = tg.handle_callback(core, "open:" + alert_time, user="demo-operator", now=t0)
        t_escalate = t0 + timedelta(minutes=11)
        escalations = tg.escalate_overdue(core, now=t_escalate, outbox_path=outbox_file)
        ack_res = tg.handle_callback(core, "ack:" + alert_time, user="demo-operator",
                                     now=t0 + timedelta(minutes=12))
        if len(telegram_msg["buttons"]) != 2 or not escalations or not open_res["opened"]:
            raise RuntimeError("Luồng Telegram dry-run chưa xử lý đủ nút/ack/open/leo thang")
        summary["telegram"] = {
            "dry_run": True, "sent": False, "note": tg.DRY_RUN_NOTE,
            "outbox": tg_dispatch["dispatch"].get("outbox"),
            "buttons": [b["text"] for b in telegram_msg["buttons"]],
            "incident_id": tg_dispatch["incident"]["id"],
            "callback_open": {"ok": open_res["ok"], "opened": open_res["opened"],
                              "opened_at_utc": open_res["incident"]["opened_at_utc"]},
            "escalation_count": len(escalations),
            "escalated_at_utc": escalations[0]["incident"]["escalated_at_utc"],
            "callback_ack": {"ok": ack_res["ok"], "status": ack_res["status"],
                             "late_ack": ack_res["late_ack"]},
            "text_preview": telegram_msg["text"].split("\n")[0],
        }
        core._insert_alert("CONVEYOR_ANOMALY", "high", None, telegram_msg["text"].replace("\n", " | "))
        core.db.conn.commit()

        # 9. API + trang /verify
        from fastapi.testclient import TestClient
        app = create_app(core, chain)
        client = TestClient(app)
        summary["api"] = {
            "health": client.get("/health").json(),
            "verify_sn1002": client.get("/api/verify", params={"code": link1002}).json()["result"],
            "trace_sn1001_steps": len(client.get("/api/trace", params={"code": sn1001}).json()["journey"]),
            "lot_units": client.get("/api/lots/LOT2611B/units").json()["total"],
            "alerts": len(client.get("/api/alerts").json()),
            "verify_page_status": client.get("/verify", follow_redirects=False).status_code,
            "proof_api_root": client.get("/api/proof", params={"code": link1002}).json()["root"],
            "recalls": len(client.get("/api/recalls").json()),
            "recall_report_total": client.get(f"/api/recalls/{recall['id']}/report").json()["total"],
            "verify_sn1002_after_recall": client.get("/api/verify", params={"code": link1002}).json()["result"],
        }

        # 10. Ghi kết quả
        (ARTIFACTS / "ai_conveyor.json").write_text(
            json.dumps({"baseline": ai_out["baseline"], "alerts": ai_out["alerts"],
                        "points_summary": {"total": len(ai_out["points"]),
                                           "anomaly": [p["minute"] for p in ai_out["points"] if p["anomaly"]]}},
                       ensure_ascii=False, indent=2), encoding="utf-8")
        summary["finished_at"] = datetime.now(timezone.utc).isoformat()
        summary["ok"] = True
        (ARTIFACTS / "m1_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({
            "ok": True,
            "accepted_events": summary["accepted_events"],
            "fake_rejected": summary["fake_packets_rejected"],
            "business_alerts": summary["business_alerts"],
            "trace_steps": summary["trace_sn1001_steps"],
            "anchor_tx": summary["anchor"]["tx_hash"],
            "anchor_root": summary["anchor"]["merkle_root"],
            "proof_ok": summary["proof"]["proof_ok"],
            "chain_root_matches": summary["proof"]["chain_root_matches"],
            "old_root_still_anchored": summary["old_root_still_anchored"],
            "ai_anomaly_points": summary["ai"]["anomaly_points"],
            "ai_alerts": summary["ai"]["alerts"],
            "recall_tx": summary["recall"]["tx_hash"],
            "recall_affected": summary["recall"]["affected_units"],
            "recall_evidence": summary["recall_chain_count"],
            "telegram_dry_run": summary["telegram"]["dry_run"],
            "telegram_buttons": len(summary["telegram"]["buttons"]),
            "telegram_escalation": summary["telegram"]["escalation_count"],
            "verify_page_status": summary["api"]["verify_page_status"],
            "summary_file": str(ARTIFACTS / "m1_summary.json"),
        }, ensure_ascii=False, indent=2))
    finally:
        if bridge is not None:
            try:
                bridge["close"]()
            except Exception:
                pass
        if dev_client is not None:
            try:
                dev_client.loop_stop()
                dev_client.disconnect()
            except Exception:
                pass
        for p in reversed(procs):
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass


if __name__ == "__main__":
    main()
