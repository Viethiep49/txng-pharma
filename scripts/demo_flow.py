#!/usr/bin/env python3
"""Kịch bản demo — chạy từng bước, Enter để sang bước tiếp.

Mặc định gọi stack đang chạy tại API_URL (http://localhost:8765) và DB SQLite
artifacts/m1_stack.db cho bước sửa dữ liệu. Dùng --no-pause để chạy tự động
(dùng cho kiểm thử/ghi thời lượng). Tổng thời lượng mục tiêu ≤ 7 phút.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def http(method: str, url: str, payload=None, api_key: str = ""):
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if api_key:
        headers["X-Api-Key"] = api_key
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            try:
                return resp.status, json.loads(raw)
            except Exception:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api-url", default=os.environ.get("API_URL", "http://localhost:8765"))
    ap.add_argument("--api-key", default=os.environ.get("API_KEY", ""))
    ap.add_argument("--db", default=os.environ.get("DEMO_DB", str(ROOT / "artifacts/m1_stack.db")))
    ap.add_argument("--no-pause", action="store_true")
    ap.add_argument("--pause-seconds", type=float, default=0.4)
    args = ap.parse_args()
    api = args.api_url.rstrip("/")
    started = time.time()
    timings: list[tuple[str, float]] = []

    def mark(name: str, t0: float) -> None:
        dt = time.time() - t0
        timings.append((name, dt))
        print(f"   ⏱ {name}: {dt:.1f}s", flush=True)

    def step(title: str) -> None:
        print(f"\n=== {title} ===", flush=True)
        if not args.no_pause:
            if sys.stdin.isatty():
                input("Nhấn Enter để tiếp tục...")
            else:
                time.sleep(args.pause_seconds)

    step("Bước 1 — Thiết bị giả gửi gói thì bị từ chối")
    t = time.time()
    before = http("GET", f"{api}/api/dashboard")[1]
    before_events = before.get("counts", {}).get("events")
    try:
        import paho.mqtt.client as mqtt
        from iot.devices.sim import VirtualDevice
        from datetime import datetime, timezone
        dev = VirtualDevice("fake-printer-99", seed="fake-demo-seed")
        topic, body = dev.build_packet([{
            "type": "ObjectEvent", "action": "OBSERVE", "bizStep": "commissioning",
            "eventTime": datetime.now(timezone.utc).isoformat(), "eventTimeZoneOffset": "+00:00",
            "readPoint": {"id": "urn:epc:id:sgln:8938505.00001.0"},
            "epcList": ["urn:epc:id:sgtin:8938505.001234.FAKE01"],
        }], seq=1, ts=datetime.now(timezone.utc).isoformat())
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="demo-fake-device")
        try:
            client.connect(os.environ.get("MQTT_HOST", "127.0.0.1"),
                           int(os.environ.get("MQTT_PORT", "1884")), keepalive=10)
            client.loop_start()
            client.publish(topic, body, qos=1)
            time.sleep(1.2)
            client.loop_stop()
            client.disconnect()
        except Exception as exc:
            print(f"   (Không gửi được MQTT: {exc}; bỏ qua gửi thật)")
    except Exception as exc:
        print(f"   (Không mô phỏng được gói giả: {exc})")
    after = http("GET", f"{api}/api/dashboard")[1]
    after_events = after.get("counts", {}).get("events")
    print(f"   Sự kiện trước={before_events}, sau={after_events} -> "
          f"{'BỊ TỪ CHỐI (không tăng)' if before_events == after_events else 'CÓ THAY ĐỔI'}")
    mark("bước 1", t)

    step("Bước 2 — Dây chuyền tăng tỉ lệ loại, cảnh báo Telegram, bấm xác nhận")
    t = time.time()
    alerts = http("GET", f"{api}/api/alerts")[1] if http("GET", f"{api}/api/alerts")[0] == 200 else []
    if not alerts:
        dash = http("GET", f"{api}/api/dashboard")[1]
        alerts = dash.get("alerts", [])
    if alerts:
        a = alerts[0]
        print(f"   Cảnh báo: {a.get('rule')} / {a.get('severity')} — {a.get('message', '')[:120]}")
    status_code, st = http("GET", f"{api}/api/telegram/status")
    if status_code == 200 and st.get("incidents"):
        inc = st["incidents"][0]
        print(f"   Telegram mode={st.get('mode')} dry_run={st.get('dry_run')}; "
              f"incident #{inc.get('id')} status={inc.get('status')} nút={[b.get('text') for b in inc.get('buttons', [])]}")
        ack = http("POST", f"{api}/api/telegram/callback",
                   {"data": f"ack:{inc.get('id')}"}, args.api_key)
        print(f"   Bấm xác nhận: HTTP {ack[0]} -> {ack[1].get('incident', {}).get('status') if isinstance(ack[1], dict) else ack[1]}")
    else:
        print(f"   Chưa có incident Telegram (HTTP {status_code}): {st}")
    mark("bước 2", t)

    step("Bước 3 — Người dân quét hộp thật thì ✅, quét mã bị nhân bản thì ⚠️")
    t = time.time()
    code_ok = "https://id.gs1.org/01/08938505012346/21/SN1002/10/LOT2611B"
    code_dup = "urn:epc:id:sgtin:8938505.001234.SN1002"
    sc, r = http("GET", f"{api}/api/verify?code={urllib.parse.quote(code_ok)}")
    print(f"   Quét hộp thật: HTTP {sc} result={r.get('result') if isinstance(r, dict) else r}")
    sc2, r2 = http("GET", f"{api}/api/verify?code={urllib.parse.quote(code_dup)}")
    print(f"   Quét mã EPC (sẽ SUSPECT nếu bị nhân bản/đang xác minh): HTTP {sc2} "
          f"result={r2.get('result') if isinstance(r2, dict) else r2}")
    mark("bước 3", t)

    step("Bước 4 — Phát thu hồi lô; quét thấy ⛔, nhà thuốc bán thì bị cảnh báo")
    t = time.time()
    sc, rec = http("POST", f"{api}/api/recalls",
                   {"lot_number": "LOT2611B", "level": 2,
                    "reason": "Phát hiện tạp chất (demo)", "document_no": "QĐ-DEMO/2026"},
                   args.api_key)
    print(f"   Phát thu hồi: HTTP {sc} "
          f"{'affected=' + str(rec.get('affected_units')) if isinstance(rec, dict) else rec}")
    sc, vr = http("GET", f"{api}/api/verify?code={urllib.parse.quote(code_ok)}")
    print(f"   Quét sau thu hồi: result={vr.get('result') if isinstance(vr, dict) else vr}")
    dash = http("GET", f"{api}/api/dashboard")[1]
    print(f"   Cảnh báo bán thuốc thu hồi: "
          f"{[a.get('rule') for a in dash.get('alerts', []) if 'RECALL' in str(a.get('rule'))]}")
    mark("bước 4", t)

    step("Bước 5 — Kiểm chứng /verify ✅ và /chain")
    t = time.time()
    sc, proof = http("GET", f"{api}/api/proof?code={urllib.parse.quote(code_ok)}")
    if isinstance(proof, dict):
        print(f"   event_id={proof.get('event_id')} hash_kind={proof.get('hash_kind')} "
              f"root={str(proof.get('root'))[:18]}… anchor_tx={str((proof.get('anchor') or {}).get('tx_hash'))[:18]}… "
              f"integrity={proof.get('integrity', {}).get('ok')}")
    else:
        print(f"   /api/proof HTTP {sc}: {proof}")
    sc, chain_info = http("GET", f"{api}/api/chain/info")
    print(f"   /api/chain/info: HTTP {sc} chain_id={chain_info.get('chain_id') if isinstance(chain_info, dict) else chain_info}")
    mark("bước 5", t)

    step("Bước 6 — Sửa dữ liệu thì ❌ rồi --undo")
    t = time.time()
    script = ROOT / "scripts/demo_gia_mao.py"
    db_path = Path(args.db)
    r1 = subprocess.run([sys.executable, str(script), "--db", str(db_path)],
                        capture_output=True, text=True)
    print("   " + (r1.stdout or r1.stderr).strip().replace("\n", "\n   "))
    if r1.returncode == 0:
        sc, bad = http("GET", f"{api}/api/proof?code={urllib.parse.quote(code_ok)}")
        ok_bad = isinstance(bad, dict) and bad.get("integrity", {}).get("ok") is False
        print(f"   Sau khi sửa: integrity_ok={bad.get('integrity', {}).get('ok') if isinstance(bad, dict) else '?'} "
              f"{'❌ Đã phát hiện sửa dữ liệu' if ok_bad else '⚠ chưa phát hiện'}")
        r2 = subprocess.run([sys.executable, str(script), "--db", str(db_path), "--undo"],
                            capture_output=True, text=True)
        print("   " + (r2.stdout or r2.stderr).strip().replace("\n", "\n   "))
        sc, good = http("GET", f"{api}/api/proof?code={urllib.parse.quote(code_ok)}")
        print(f"   Sau --undo: integrity_ok={good.get('integrity', {}).get('ok') if isinstance(good, dict) else '?'}")
    mark("bước 6", t)

    total = time.time() - started
    print("\n=== Tổng kết thời lượng ===")
    for name, dt in timings:
        print(f"  {name}: {dt:.1f}s")
    print(f"  TỔNG: {total:.1f}s ({total/60:.1f} phút) — mục tiêu ≤ 7 phút")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
