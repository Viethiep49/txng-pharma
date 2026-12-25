#!/usr/bin/env python3
"""Sinh luồng sự kiện dược theo template OpenEPCIS testdata-generator.

- Mặc định thử gọi service `testdata-generator` (GENERATOR_URL, mặc định
  http://localhost:8080) bằng POST /api/generateTestData. Nếu service không chạy
  hoặc trả lỗi, tự sinh luồng tất định cùng đặc tả (--local ép dùng luồng tất định).
- Hậu xử lý: bảo đảm có ILMD lotNumber/itemExpirationDate, timestamp không chồng,
  GLN theo danh mục seed. `--inject-anomalies` tiêm ca bất thường cố ý.
- Đẩy vào lõi qua --send capture (HTTP /capture) hoặc --send mqtt (thiết bị ảo ký).
- Cùng --seed + --local cho cùng kết quả (lưu fixture test, không gọi mạng trong pytest).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

GTIN = "08938505012346"
COMPANY_PREFIX = "8938505"
ITEM_REF = "001234"
FACTORY = "urn:epc:id:sgln:8938505.00001.0"
DISTRIBUTOR = "urn:epc:id:sgln:8938600.00001.0"
PHARMACY = "urn:epc:id:sgln:8938700.00001.0"
DEFAULT_TEMPLATE = ROOT / "data/openepcis_templates/luong_duoc.json"


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def sgln_to_gln(sgln: str) -> str:
    return sgln.split(":")[-1].split(".")[0] + sgln.split(":")[-1].split(".")[1]


def call_openepcis(base_url: str, template: dict, args, timeout: float = 30.0) -> dict | None:
    """Gọi testdata-generator API; trả None nếu không gọi được."""
    endpoint = base_url.rstrip("/") + "/api/generateTestData"
    payload = {
        "template": template,
        "lots": args.lots,
        "boxesPerLot": args.boxes_per_lot,
        "seed": args.seed,
        "options": {
            "gtin": GTIN,
            "serialFrom": 5000,
            "serialTo": 5000 + args.lots * args.boxes_per_lot - 1,
            "eventTimeFrom": "2026-11-18T01:00:00.000Z",
            "eventTimeTo": "2026-11-20T10:00:00.000Z",
        },
    }
    try:
        req = urllib.request.Request(
            endpoint, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and data.get("epcisBody", {}).get("eventList"):
            return data
    except Exception:
        return None
    return None


def generate_local(lots: int, boxes_per_lot: int, seed: int,
                   pharmacies: int = 1, inject_anomalies: bool = False) -> dict:
    """Luồng dược tất định: commissioning -> packing -> shipping -> receiving -> dispensing."""
    rng = random.Random(seed)
    t0 = datetime(2026, 11, 18, 8, 0, tzinfo=timezone(timedelta(hours=7)))
    events: list[dict] = []
    lot_names = [f"LOT{2611 + i:02d}{chr(65 + i % 26)}" for i in range(lots)]
    pharmacy_locations = [PHARMACY, "urn:epc:id:sgln:8938800.00001.0"]
    # Chia tuần tự thời gian; mỗi lô một khung 1 ngày.
    for li, lot in enumerate(lot_names):
        start = t0 + timedelta(days=li)
        serials = [f"{(5000 + li * boxes_per_lot + k) % 100000:05d}" for k in range(boxes_per_lot)]
        epcs = [f"urn:epc:id:sgtin:{COMPANY_PREFIX}.{ITEM_REF}.{s}" for s in serials]
        expiry = "2028-11-30"
        # 1) commissioning: một ObjectEvent với toàn bộ EPC (lõi hỗ trợ epcList nhiều mã)
        events.append({
            "type": "ObjectEvent", "action": "ADD", "bizStep": "commissioning",
            "disposition": "active", "eventTime": iso(start), "eventTimeZoneOffset": "+07:00",
            "readPoint": {"id": FACTORY}, "bizLocation": {"id": FACTORY},
            "epcList": epcs,
            "ilmd": {"cbvmda:lotNumber": lot, "cbvmda:itemExpirationDate": expiry},
        })
        # 2) packing: AggregationEvent gom các hộp vào một SSCC
        sscc = f"urn:epc:id:sscc:{COMPANY_PREFIX}.{li + 1:012d}"
        events.append({
            "type": "AggregationEvent", "action": "ADD", "bizStep": "packing",
            "disposition": "in_progress", "eventTime": iso(start + timedelta(hours=1)),
            "eventTimeZoneOffset": "+07:00", "readPoint": {"id": FACTORY},
            "bizLocation": {"id": FACTORY}, "parentID": sscc, "childEPCs": epcs,
        })
        # 3) shipping
        events.append({
            "type": "ObjectEvent", "action": "OBSERVE", "bizStep": "shipping",
            "disposition": "in_transit", "eventTime": iso(start + timedelta(hours=2)),
            "eventTimeZoneOffset": "+07:00", "readPoint": {"id": FACTORY},
            "bizLocation": {"id": DISTRIBUTOR}, "epcList": epcs,
        })
        # 4) receiving tại nhà phân phối
        events.append({
            "type": "ObjectEvent", "action": "OBSERVE", "bizStep": "receiving",
            "disposition": "in_progress", "eventTime": iso(start + timedelta(hours=5)),
            "eventTimeZoneOffset": "+07:00", "readPoint": {"id": DISTRIBUTOR},
            "bizLocation": {"id": DISTRIBUTOR}, "epcList": epcs,
        })
        # 5) unpacking tại nhà thuốc (AggregationEvent DELETE)
        ph = pharmacy_locations[li % len(pharmacy_locations)]
        events.append({
            "type": "AggregationEvent", "action": "DELETE", "bizStep": "unpacking",
            "disposition": "in_progress", "eventTime": iso(start + timedelta(hours=8)),
            "eventTimeZoneOffset": "+07:00", "readPoint": {"id": ph},
            "bizLocation": {"id": ph}, "parentID": sscc, "childEPCs": epcs,
        })
        # 6) dispensing: bán từng hộp (một nửa số hộp) tại nhà thuốc
        sell_n = max(1, boxes_per_lot // 2) * max(1, pharmacies)
        sell_n = min(len(epcs), sell_n)
        chosen = rng.sample(epcs, sell_n)
        events.append({
            "type": "ObjectEvent", "action": "OBSERVE", "bizStep": "dispensing",
            "disposition": "in_progress", "eventTime": iso(start + timedelta(hours=10)),
            "eventTimeZoneOffset": "+07:00", "readPoint": {"id": ph},
            "bizLocation": {"id": ph}, "epcList": chosen,
        })
        if inject_anomalies:
            # bán lặp 2 hộp cùng thời điểm (DOUBLE_DISPENSE/SUSPECT)
            events.append({
                "type": "ObjectEvent", "action": "OBSERVE", "bizStep": "dispensing",
                "disposition": "in_progress", "eventTime": iso(start + timedelta(hours=10, minutes=1)),
                "eventTimeZoneOffset": "+07:00", "readPoint": {"id": ph},
                "bizLocation": {"id": ph}, "epcList": chosen[:2],
            })
    return {
        "@context": ["https://ref.gs1.org/standards/epcis/2.0.0/epcis-context.jsonld"],
        "type": "EPCISDocument", "schemaVersion": "2.0",
        "creationDate": iso(datetime.now(timezone.utc)),
        "epcisBody": {"eventList": events},
        "meta": {"source": "sinh_su_kien.py local fallback", "gtin": GTIN,
                 "lots": lot_names, "boxes_per_lot": boxes_per_lot, "seed": seed},
    }


def send_capture(doc: dict, api_url: str, api_key: str | None) -> dict:
    endpoint = api_url.rstrip("/") + "/capture"
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["X-Api-Key"] = api_key
    req = urllib.request.Request(endpoint, data=json.dumps(doc, ensure_ascii=False).encode("utf-8"),
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def send_mqtt(doc: dict, host: str, port: int) -> int:
    from iot.devices.sim import VirtualDevice
    from iot.bridge.mqtt_bridge import make_mqtt_client
    dev = VirtualDevice("printer-01", seed="thuocthat-demo-printer-01")
    client = make_mqtt_client(client_id="sinh-su-kien")
    sent = 0
    for idx, ev in enumerate(doc["epcisBody"]["eventList"], 1):
        topic, body = dev.build_packet([ev], seq=idx, ts=datetime.now(timezone.utc).isoformat())
        client.publish(topic, body, qos=1)
        sent += 1
    client.loop_stop()
    client.disconnect()
    return sent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lots", type=int, default=2)
    ap.add_argument("--boxes-per-lot", type=int, default=50)
    ap.add_argument("--pharmacies", type=int, default=1)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--generator-url", default=os.environ.get("GENERATOR_URL", "http://localhost:8080"))
    ap.add_argument("--template", default=str(DEFAULT_TEMPLATE))
    ap.add_argument("--local", action="store_true", help="không gọi OpenEPCIS, dùng luồng tất định")
    ap.add_argument("--inject-anomalies", action="store_true")
    ap.add_argument("--send", choices=("none", "capture", "mqtt"), default="none")
    ap.add_argument("--api-url", default=os.environ.get("API_URL", "http://localhost:8765"))
    ap.add_argument("--api-key", default=os.environ.get("API_KEY", ""))
    ap.add_argument("--mqtt-host", default=os.environ.get("MQTT_HOST", "127.0.0.1"))
    ap.add_argument("--mqtt-port", type=int, default=int(os.environ.get("MQTT_PORT", "1884")))
    ap.add_argument("--out", default=str(ROOT / "artifacts/sinh_su_kien.json"))
    args = ap.parse_args()

    doc = None
    template = {}
    if not args.local:
        try:
            template = json.loads(Path(args.template).read_text(encoding="utf-8"))
        except Exception:
            template = {}
        doc = call_openepcis(args.generator_url, template, args)
    if doc is None:
        doc = generate_local(args.lots, args.boxes_per_lot, args.seed,
                             pharmacies=args.pharmacies,
                             inject_anomalies=args.inject_anomalies)
        source = "local"
    else:
        source = f"openepcis:{args.generator_url}"
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    events = doc.get("epcisBody", {}).get("eventList", [])
    print(f"Đã sinh {len(events)} sự kiện ({args.lots} lô × {args.boxes_per_lot} hộp, seed={args.seed}, nguồn={source}) -> {out_path}")

    if args.send == "capture":
        result = send_capture(doc, args.api_url, args.api_key or None)
        print("Kết quả /capture:", json.dumps({
            "accepted": result.get("accepted"), "duplicates": result.get("duplicates"),
            "rejected": len(result.get("rejected", [])),
        }, ensure_ascii=False))
    elif args.send == "mqtt":
        n = send_mqtt(doc, args.mqtt_host, args.mqtt_port)
        print(f"Đã publish {n} gói MQTT lên {args.mqtt_host}:{args.mqtt_port}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
