#!/usr/bin/env python3
"""Đo tải: bơm 10.000 sự kiện qua HTTP /capture rồi neo thật lên Anvil.

Mặc định tự dựng Anvil + API tạm (DB SQLite trong thư mục tạm) để không làm bẩn
DB/demo; có thể truyền --api-url để đo một server đang chạy (khi đó cần --rpc-url
và --deployments-file nếu muốn đọc gas, hoặc script chỉ báo latency).

Số liệu in ra và ghi JSON thật từ lần chạy; không bịa.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from web3 import Web3  # noqa: E402

import m1_demo  # noqa: E402
from core.api import create_app  # noqa: E402
from core.chain import ChainClient  # noqa: E402
from core.config import load_settings  # noqa: E402
from core.db import Db  # noqa: E402
from core.projector import Core  # noqa: E402

SEED_CATALOG = ROOT / "data/seed/catalog.json"
GTIN = "08938505012346"
COMPANY_PREFIX = "8938505"
ITEM_REF = "001234"
FACTORY = "urn:epc:id:sgln:8938505.00001.0"
LOT = "LOT2611A"
EXPIRY = "2028-11-30"


def find_bin(name: str) -> str:
    for cand in (shutil.which(name), str(Path.home() / ".foundry/bin" / name)):
        if cand and Path(cand).exists():
            return cand
    raise FileNotFoundError(f"Không tìm thấy {name}")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_port(port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket() as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.1)
    return False


def make_docs(events: int, batch_size: int) -> list[dict]:
    """Tạo tài liệu EPCIS gồm các sự kiện commissioning hợp lệ, không trùng."""
    base = datetime(2026, 12, 18, 8, 0, tzinfo=timezone(timedelta(hours=7)))
    serials = [f"T16{idx:06d}" for idx in range(events)]
    docs: list[dict] = []
    for start in range(0, events, batch_size):
        chunk = serials[start:start + batch_size]
        evs = []
        for offset, serial in enumerate(chunk):
            idx = start + offset
            evs.append({
                "type": "ObjectEvent",
                "action": "ADD",
                "bizStep": "commissioning",
                "disposition": "active",
                "eventTime": (base + timedelta(seconds=idx)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "eventTimeZoneOffset": "+07:00",
                "readPoint": {"id": FACTORY},
                "bizLocation": {"id": FACTORY},
                "epcList": [f"urn:epc:id:sgtin:{COMPANY_PREFIX}.{ITEM_REF}.{serial}"],
                "ilmd": {"cbvmda:lotNumber": LOT, "cbvmda:itemExpirationDate": EXPIRY},
            })
        docs.append({
            "type": "EPCISDocument",
            "schemaVersion": "2.0",
            "creationDate": "2026-12-18T00:00:00Z",
            "epcisBody": {"eventList": evs},
        })
    return docs


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))
    return ordered[idx]


def deploy_anchor(forge: str, rpc_url: str) -> str:
    env = dict(**__import__("os").environ)
    env["PATH"] = f"{Path(forge).parent}:{env.get('PATH', '')}"
    cmd = [forge, "create", "--broadcast", "--json", "--rpc-url", rpc_url,
           "--private-key", m1_demo.ANVIL_KEY, "src/AnchorRegistry.sol:AnchorRegistry"]
    res = subprocess.run(cmd, cwd=ROOT / "contracts", env=env, capture_output=True, text=True, timeout=180)
    if res.returncode != 0:
        raise RuntimeError(f"forge create lỗi:\n{res.stdout}\n{res.stderr}")
    return json.loads(res.stdout)["deployedTo"]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--events", type=int, default=10000)
    ap.add_argument("--batch-size", type=int, default=50)
    ap.add_argument("--out", default=str(ROOT / "docs/so_lieu_do_tai.json"))
    ap.add_argument("--api-url", help="Đo server đang chạy thay vì tự dựng Anvil+API")
    ap.add_argument("--api-key", default="")
    ap.add_argument("--rpc-url", default="")
    ap.add_argument("--anchor-address", default="")
    args = ap.parse_args()

    if args.events <= 0 or args.batch_size <= 0:
        raise SystemExit("--events và --batch-size phải > 0")
    docs = make_docs(args.events, args.batch_size)

    procs: list[subprocess.Popen] = []
    server = None
    thread = None
    tmpdir = None
    db = None
    try:
        if args.api_url:
            api_url = args.api_url.rstrip("/")
            rpc_url = args.rpc_url
            anchor_address = args.anchor_address
            mode = "external"
        else:
            mode = "self-contained (Anvil + API tạm, SQLite)"
            tmpdir = tempfile.TemporaryDirectory(prefix="thuocthat-t16-")
            anvil_port = free_port()
            anvil = find_bin("anvil")
            procs.append(subprocess.Popen(
                [anvil, "--port", str(anvil_port), "--silent"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ))
            if not wait_port(anvil_port, timeout=20):
                raise RuntimeError("Anvil không khởi động kịp")
            rpc_url = f"http://127.0.0.1:{anvil_port}"
            forge = find_bin("forge")
            anchor_address = deploy_anchor(forge, rpc_url)
            w3 = Web3(Web3.HTTPProvider(rpc_url))
            chain = ChainClient(rpc_url, m1_demo.ANVIL_KEY, anchor_address, anchor_address, None)
            db_path = Path(tmpdir.name) / "t16.db"
            db = Db(str(db_path))
            db.seed_catalog(str(SEED_CATALOG))
            core = Core(db, event_hash_url=None)
            app = create_app(core, chain=chain, telegram_outbox=Path(tmpdir.name) / "outbox.json",
                             settings=load_settings({}))
            api_port = free_port()
            server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=api_port,
                                                    log_level="warning"))
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            if not wait_port(api_port, timeout=20):
                raise RuntimeError("API tạm không khởi động kịp")
            api_url = f"http://127.0.0.1:{api_port}"

        headers = {"X-Api-Key": args.api_key} if args.api_key else {}
        latencies: list[float] = []
        total_accepted = total_duplicates = 0
        rejected_all: list = []
        started = time.perf_counter()
        with httpx.Client(timeout=180.0) as client:
            for doc in docs:
                t0 = time.perf_counter()
                r = client.post(f"{api_url}/capture", json=doc, headers=headers)
                latencies.append((time.perf_counter() - t0) * 1000.0)
                r.raise_for_status()
                body = r.json()
                total_accepted += int(body.get("accepted", 0))
                total_duplicates += int(body.get("duplicates", 0))
                if body.get("rejected"):
                    rejected_all.extend(body["rejected"])
            capture_elapsed = time.perf_counter() - started

            anchor_t0 = time.perf_counter()
            ar = client.post(f"{api_url}/api/anchor", headers=headers)
            ar.raise_for_status()
            anchor_body = ar.json()
            anchor_latency = (time.perf_counter() - anchor_t0) * 1000.0

        gas_used = None
        gas_price = None
        anchor_ok = bool(anchor_body.get("ok"))
        tx_hash = anchor_body.get("tx_hash")
        if tx_hash and rpc_url:
            w3 = Web3(Web3.HTTPProvider(rpc_url))
            receipt = w3.eth.get_transaction_receipt(tx_hash)
            gas_used = int(receipt["gasUsed"])
            gas_price = int(w3.eth.get_transaction(tx_hash)["gasPrice"]) if hasattr(receipt, "get") else None

        result = {
            "measured_at": datetime.now(timezone.utc).isoformat(),
            "mode": mode,
            "events_requested": args.events,
            "batch_size": args.batch_size,
            "requests": len(docs),
            "capture_seconds": round(capture_elapsed, 4),
            "events_per_second": round(total_accepted / capture_elapsed, 2) if capture_elapsed else 0,
            "events_per_minute": round(total_accepted / capture_elapsed * 60, 1) if capture_elapsed else 0,
            "accepted": total_accepted,
            "duplicates": total_duplicates,
            "rejected_count": len(rejected_all),
            "latency_ms": {
                "p50": round(pct(latencies, 0.50), 2),
                "p95": round(pct(latencies, 0.95), 2),
                "p99": round(pct(latencies, 0.99), 2),
                "max": round(max(latencies), 2) if latencies else 0,
            },
            "anchor": {
                "ok": anchor_ok,
                "tx_hash": tx_hash,
                "block_number": anchor_body.get("block_number"),
                "merkle_root": anchor_body.get("merkle_root"),
                "event_count": anchor_body.get("event_count"),
                "latency_ms": round(anchor_latency, 2),
                "gas_used": gas_used,
                "gas_per_event": round(gas_used / anchor_body["event_count"], 2)
                if gas_used and anchor_body.get("event_count") else None,
            },
        }
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        print(f"Chế độ: {mode}")
        print(f"Đã gửi {args.events} sự kiện trong {len(docs)} request, accepted={total_accepted}, "
              f"duplicates={total_duplicates}, rejected={len(rejected_all)}")
        print(f"Thời gian /capture: {capture_elapsed:.3f}s → {result['events_per_second']} sự kiện/s "
              f"({result['events_per_minute']} sự kiện/phút)")
        print(f"Độ trễ request (ms): p50={result['latency_ms']['p50']}, "
              f"p95={result['latency_ms']['p95']}, p99={result['latency_ms']['p99']}")
        print(f"Neo: ok={anchor_ok}, event_count={anchor_body.get('event_count')}, "
              f"tx={tx_hash}, gas_used={gas_used}, gas/sự kiện={result['anchor']['gas_per_event']}")
        print(f"JSON: {out}")
        if rejected_all:
            print("Có sự kiện bị từ chối, ví dụ:", rejected_all[:3])
            raise SystemExit(1)
        if total_accepted != args.events:
            raise SystemExit(f"Số sự kiện accepted ({total_accepted}) khác yêu cầu ({args.events})")
        if not anchor_ok:
            raise SystemExit("Neo thất bại")
    finally:
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=5)
        for p in procs:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except Exception:
                    p.kill()
        if db is not None:
            db.close()
        if tmpdir is not None:
            tmpdir.cleanup()


if __name__ == "__main__":
    main()
