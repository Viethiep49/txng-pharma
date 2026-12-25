#!/usr/bin/env python3
"""Chạy stack sống: Anvil + Mosquitto + web (và cầu nối MQTT) để kiểm thử / chụp ảnh.

Chạy từ gốc repo:
    .venv/bin/python scripts/run_stack.py
    .venv/bin/python scripts/run_stack.py --port 8765
    .venv/bin/python scripts/run_stack.py --lan   # mở Anvil + web cho điện thoại cùng wifi

- Anvil có state `artifacts/chain_state.json` và `--block-time 2`; lần sau dùng lại
  deployment + chain state + DB, không deploy/neo lại.
- Dừng bằng Ctrl+C (SIGINT) hoặc SIGTERM; script tự dọn Anvil, Mosquitto, cầu nối MQTT.
- Có TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID thì gửi/nhận Telegram thật qua long polling;
  không có thì ghi outbox dry-run như trước.
- Luồng nền: neo định kỳ mỗi ANCHOR_INTERVAL_S giây, kiểm leo thang mỗi 30 giây.
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import uvicorn  # noqa: E402

import m1_demo  # noqa: E402
from core import ai, telegram as tg  # noqa: E402
from core.anchor import anchor_pending  # noqa: E402
from core.api import create_app  # noqa: E402
from core.chain import ChainClient  # noqa: E402
from core.config import load_settings  # noqa: E402
from core.db import Db  # noqa: E402
from core.projector import Core  # noqa: E402
from deploy import ANVIL_KEY, STATE_FILE, deploy_and_register  # noqa: E402
from iot.bridge.mqtt_bridge import start_mqtt_bridge  # noqa: E402

ARTIFACTS = ROOT / "artifacts"


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_port(port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if port_open(port):
            return True
        time.sleep(0.15)
    return False


def stop_procs(procs):
    for p in procs:
        if p.poll() is None:
            p.terminate()
    deadline = time.time() + 6
    while time.time() < deadline and any(p.poll() is None for p in procs):
        time.sleep(0.1)
    for p in procs:
        if p.poll() is None:
            p.kill()
    for p in procs:
        try:
            p.wait(timeout=2)
        except Exception:
            pass


def detect_lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(0.5)
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        s.close()


def print_qr(url: str) -> None:
    try:
        import qrcode
    except ImportError:
        print(f"(Chưa cài qrcode; mở tay URL: {url})")
        return
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    qr.print_ascii(invert=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765, help="cổng web (mặc định 8765)")
    ap.add_argument("--anvil-port", type=int, default=m1_demo.ANVIL_PORT)
    ap.add_argument("--mqtt-port", type=int, default=m1_demo.MQTT_PORT)
    ap.add_argument("--lan", action="store_true",
                    help="cho Anvil + web nghe 0.0.0.0 và in QR /scan cho điện thoại cùng wifi")
    args = ap.parse_args()

    settings = load_settings()
    if args.lan:
        settings = replace(settings, public_rpc_url=f"http://{detect_lan_ip()}:{args.anvil_port}")
    tg_real = bool(settings.telegram_bot_token and settings.telegram_chat_id)
    tg_dry = not tg_real

    anvil = m1_demo.find_bin("anvil", [os.path.expanduser("~/.foundry/bin/anvil")])
    forge = m1_demo.find_bin("forge", [os.path.expanduser("~/.foundry/bin/forge")])
    mosquitto = m1_demo.find_bin("mosquitto", ["/opt/homebrew/sbin/mosquitto", "/opt/homebrew/bin/mosquitto"])

    for name, port in (("Anvil", args.anvil_port), ("Mosquitto", args.mqtt_port), ("web", args.port)):
        if port_open(port):
            raise SystemExit(f"Cổng {port} ({name}) đang có process khác dùng. Hãy dừng trước khi chạy stack.")

    ARTIFACTS.mkdir(exist_ok=True)
    procs = []
    bridge = None
    atexit.register(lambda: stop_procs(procs))

    def on_signal(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, on_signal)

    try:
        # 1. Anvil có state bền + block đều 2 giây
        anvil_cmd = [anvil, "--port", str(args.anvil_port), "--state", str(STATE_FILE),
                     "--block-time", "2", "--silent"]
        if args.lan:
            anvil_cmd += ["--host", "0.0.0.0"]
        anvil_log = (ARTIFACTS / "stack_anvil.log").open("w", encoding="utf-8")
        procs.append(subprocess.Popen(anvil_cmd, stdout=anvil_log, stderr=subprocess.STDOUT))
        if not wait_port(args.anvil_port, timeout=20):
            raise RuntimeError("Anvil không khởi động được")
        rpc_url = f"http://127.0.0.1:{args.anvil_port}"

        # 2. Dùng lại deployment còn sống hoặc deploy mới + đăng ký 3 thiết bị
        dep = deploy_and_register(rpc_url=rpc_url, forge=forge)
        contracts = dep["contracts"]
        chain = ChainClient(
            rpc_url, ANVIL_KEY,
            contracts["AnchorRegistry"]["address"],
            contracts["DeviceRegistry"]["address"],
            contracts["RecallRegistry"]["address"],
        )
        print(f"Deployment: {'dùng lại' if dep['reused'] else 'triển khai mới'} "
              f"({dep['deployments_file']}, {dep['device_count']} thiết bị)")

        # 3. Mosquitto
        mq_conf = ARTIFACTS / "stack_mosquitto.conf"
        mq_conf.write_text(
            f"listener {args.mqtt_port} 127.0.0.1\nallow_anonymous true\npersistence false\n",
            encoding="utf-8",
        )
        mq_log = (ARTIFACTS / "stack_mosquitto.log").open("w", encoding="utf-8")
        procs.append(subprocess.Popen([mosquitto, "-c", str(mq_conf)],
                                      stdout=mq_log, stderr=subprocess.STDOUT))
        if not wait_port(args.mqtt_port, timeout=10):
            raise RuntimeError("Mosquitto không khởi động được")

        # 4. Dữ liệu thật + neo on-chain + cảnh báo AI + Telegram dry-run (bền qua restart)
        db_path = ARTIFACTS / "m1_stack.db"
        if not dep["reused"] and db_path.exists():
            db_path.unlink()
        db = Db(str(db_path))
        db.seed_catalog(str(m1_demo.SEED_CATALOG))
        core = Core(db, event_hash_url=settings.event_hash_url)
        lab = json.loads(m1_demo.LAB_FLOW.read_text(encoding="utf-8"))
        res = core.ingest_document(lab)
        event_count = int(core._one("SELECT COUNT(*) AS n FROM events")["n"])
        if event_count < 9:
            raise RuntimeError(f"Ingest lab flow không đủ 9 sự kiện: {res}, hiện có {event_count}")
        anchor_before = chain.anchor_count()
        anchor = anchor_pending(core, chain)
        anchor_reused = False
        if anchor is None:
            rows = [dict(r) for r in core._all("SELECT * FROM anchors ORDER BY id DESC LIMIT 1")]
            if not rows:
                raise RuntimeError("Không có sự kiện để neo Merkle")
            anchor = {
                "anchor_id": rows[0]["id"], "merkle_root": rows[0]["merkle_root"],
                "event_count": rows[0]["event_count"], "tx_hash": rows[0]["tx_hash"],
                "block_number": rows[0]["block_number"], "contract": rows[0]["contract"],
            }
            anchor_reused = True
        else:
            anchor_delta = chain.anchor_count() - anchor_before
            if anchor_delta != 1:
                raise RuntimeError(f"Mỗi lần chạy chỉ neo 1 đợt, nhưng đã neo {anchor_delta} đợt.")

        ai_out = ai.detect_conveyor_anomalies(ai.generate_conveyor_metrics())
        alert = ai_out["alerts"][0]
        if not core._one("SELECT 1 FROM alerts WHERE rule='CONVEYOR_ANOMALY' LIMIT 1"):
            core._insert_alert("CONVEYOR_ANOMALY", alert["severity"], None,
                               ai.format_telegram_alert(alert)["text"])
            db.conn.commit()

        outbox_file = ARTIFACTS / "telegram_outbox.json"
        existing_incident = core._one("SELECT * FROM incidents ORDER BY id DESC LIMIT 1")
        if existing_incident is None:
            if outbox_file.exists() and tg_dry:
                outbox_file.unlink()
            t0 = datetime.now(timezone.utc)
            msg = ai.format_telegram_alert(alert)
            msg["escalation_minutes"] = settings.escalation_minutes
            dispatch = tg.dispatch_alert(
                core, msg, alert_time=alert["time"], rule=alert["rule"],
                severity=alert["severity"], dry_run=tg_dry,
                outbox_path=outbox_file, now=t0,
                token=settings.telegram_bot_token, chat_id=settings.telegram_chat_id,
            )
            incident_id = dispatch["incident"]["id"]
            tg.handle_callback(core, f"open:{incident_id}", user="dieu-phoi-vien",
                               now=t0, dry_run=tg_dry, outbox_path=outbox_file)
            if tg_dry:
                escalated = tg.escalate_overdue(core, now=t0 + timedelta(minutes=11),
                                                outbox_path=outbox_file, dry_run=True)
                escalated_count = len(escalated)
            else:
                escalated_count = 0
        else:
            incident_id = existing_incident["id"]
            escalated_count = int(core._one(
                "SELECT COUNT(*) AS n FROM incidents WHERE status='escalated'"
            )["n"])

        # 5. Cầu nối MQTT (subscribe broker thật, xử lý chữ ký thiết bị)
        bridge = start_mqtt_bridge(core, chain, port=args.mqtt_port)

        lan_ip = detect_lan_ip() if args.lan else None
        app = create_app(core, chain, telegram_outbox=outbox_file, settings=settings)

        stop_event = threading.Event()

        def anchor_worker():
            while not stop_event.wait(settings.anchor_interval_s):
                try:
                    pending = core._one(
                        "SELECT COUNT(*) AS n FROM events WHERE anchor_id IS NULL"
                    )["n"]
                    if pending:
                        out = anchor_pending(core, chain)
                        if out:
                            print(f"[neo định kỳ] neo {out.get('event_count')} sự kiện, tx={out.get('tx_hash')}", flush=True)
                except Exception as exc:
                    print(f"[neo định kỳ] lỗi: {exc}", flush=True)

        def escalation_worker():
            while not stop_event.wait(30):
                try:
                    done = tg.escalate_overdue(
                        core, outbox_path=outbox_file, dry_run=tg_dry,
                        token=settings.telegram_bot_token, chat_id=settings.telegram_chat_id,
                    )
                    if done:
                        print(f"[leo thang] đã leo thang {len(done)} sự cố", flush=True)
                except Exception as exc:
                    print(f"[leo thang] lỗi: {exc}", flush=True)

        def telegram_poller():
            offset = None
            while not stop_event.is_set():
                try:
                    offset, results = tg.poll_once(
                        core, settings.telegram_bot_token, offset,
                        dry_run=False, outbox_path=outbox_file,
                        timeout=25,
                    )
                    if results:
                        print(f"[telegram] xử lý {len(results)} callback", flush=True)
                except Exception as exc:
                    print(f"[telegram] lỗi long polling: {exc}", flush=True)
                    stop_event.wait(3)

        threads = [
            threading.Thread(target=anchor_worker, daemon=True),
            threading.Thread(target=escalation_worker, daemon=True),
        ]
        if tg_real:
            threads.append(threading.Thread(target=telegram_poller, daemon=True))
        for t in threads:
            t.start()
        host = "0.0.0.0" if args.lan else "127.0.0.1"
        print(f"Stack sẵn sàng: Anvil :{args.anvil_port} (state={STATE_FILE}), Mosquitto :{args.mqtt_port}, "
              f"web http://127.0.0.1:{args.port}")
        print(f"Neo on-chain: {anchor.get('tx_hash')} ({'dùng lại đợt đã neo' if anchor_reused else 'neo mới'})")
        print(f"Telegram {'THẬT (long polling)' if tg_real else 'dry-run'}: incident #{incident_id}, "
              f"sự cố leo thang={escalated_count}, outbox={outbox_file}")
        print(f"Neo định kỳ mỗi {settings.anchor_interval_s}s; kiểm leo thang mỗi 30s")
        print("Trang: /dashboard  /scan  /recalls  /telegram  /verify  /chain")
        print("/verify?code=https://id.gs1.org/01/08938505012346/21/SN1002/10/LOT2611B")
        if args.lan:
            scan_url = f"http://{lan_ip}:{args.port}/scan"
            if lan_ip == "127.0.0.1":
                print("CẢNH BÁO: không tìm thấy IP LAN; điện thoại cùng wifi có thể không mở được.")
            print(f"Mở trên điện thoại cùng wifi: {scan_url}")
            print("Quét QR sau bằng camera điện thoại:")
            print_qr(scan_url)
            print("Dừng bằng Ctrl+C/SIGTERM — sẽ tự dọn Anvil/Mosquitto/cầu nối/web.", flush=True)
        else:
            print("Dừng bằng Ctrl+C hoặc SIGTERM — sẽ tự dọn Anvil/Mosquitto/web.", flush=True)

        config = uvicorn.Config(app, host=host, port=args.port, log_level="warning")
        server = uvicorn.Server(config)
        try:
            server.run()
        except KeyboardInterrupt:
            pass
    finally:
        try:
            stop_event.set()
        except NameError:
            pass
        if bridge is not None:
            try:
                bridge["close"]()
            except Exception:
                pass
        stop_procs(procs)
        print("Đã dọn sạch Anvil, Mosquitto, cầu nối MQTT và web.", flush=True)


if __name__ == "__main__":
    main()
