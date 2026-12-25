#!/usr/bin/env python3
"""Dựng nhanh một phiên có web /verify để chụp màn hình / kiểm tra bằng trình duyệt.

Chạy:  .venv/bin/python scripts/m1_web.py [--port 8765]
Mở:    http://127.0.0.1:8765/verify?code=https://id.gs1.org/01/08938505012346/21/SN1002/10/LOT2611B
"""
from __future__ import annotations

import argparse
import atexit
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import uvicorn  # noqa: E402

import m1_demo  # noqa: E402
from core.anchor import anchor_pending  # noqa: E402
from core.api import create_app  # noqa: E402
from core.chain import ChainClient  # noqa: E402
from core.config import load_deployment, load_settings  # noqa: E402
from core.db import Db  # noqa: E402
from core.projector import Core  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--skip-ai", action="store_true")
    args = ap.parse_args()

    anvil = m1_demo.find_bin("anvil", [os.path.expanduser("~/.foundry/bin/anvil")])
    forge = m1_demo.find_bin("forge", [os.path.expanduser("~/.foundry/bin/forge")])
    procs = []
    atexit.register(lambda: [p.terminate() for p in procs])

    if not m1_demo.wait_port(m1_demo.ANVIL_PORT, timeout=1.0):
        p = subprocess.Popen([anvil, "--port", str(m1_demo.ANVIL_PORT), "--silent"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(p)
        if not m1_demo.wait_port(m1_demo.ANVIL_PORT, timeout=20):
            raise RuntimeError("Anvil không khởi động được")
    rpc_url = f"http://127.0.0.1:{m1_demo.ANVIL_PORT}"
    dep = m1_demo.deploy_contracts(forge, rpc_url)
    contracts = load_deployment(dep["chain_id"], path=dep["deployments_file"])["contracts"]
    chain = ChainClient(rpc_url, m1_demo.ANVIL_KEY, contracts["AnchorRegistry"]["address"],
                        contracts["DeviceRegistry"]["address"], contracts["RecallRegistry"]["address"])
    settings = load_settings()

    db_path = m1_demo.ARTIFACTS / "m1_web.db"
    if db_path.exists():
        db_path.unlink()
    db = Db(str(db_path))
    db.seed_catalog(str(m1_demo.SEED_CATALOG))
    core = Core(db)
    lab = __import__("json").loads(m1_demo.LAB_FLOW.read_text(encoding="utf-8"))
    res = core.ingest_document(lab)
    assert res["accepted"] == 9, res
    anchor = anchor_pending(core, chain)
    print("Anvil + hợp đồng:", contracts)
    print("Anchor:", anchor)
    if not args.skip_ai:
        from core import ai
        m = ai.detect_conveyor_anomalies(ai.generate_conveyor_metrics())
        if m["alerts"]:
            msg = ai.format_telegram_alert(m["alerts"][0])
            core._insert_alert("CONVEYOR_ANOMALY", "high", None, msg["text"].replace("\n", " | "))
            db.conn.commit()

    app = create_app(core, chain, settings=settings)
    print(f"Mở http://127.0.0.1:{args.port}/verify?code="
          "https://id.gs1.org/01/08938505012346/21/SN1002/10/LOT2611B")
    try:
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    main()
