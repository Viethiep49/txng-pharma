#!/usr/bin/env python3
"""Container cầu nối MQTT cho Docker Compose (service `bridge`)."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import m1_demo  # noqa: E402
from core.chain import ChainClient  # noqa: E402
from core.config import load_settings  # noqa: E402
from core.db import Db  # noqa: E402
from core.projector import Core  # noqa: E402
from iot.bridge.mqtt_bridge import start_mqtt_bridge  # noqa: E402


def wait_tcp(host: str, port: int, timeout: float = 90.0) -> None:
    import socket
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1):
                return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError(f"Không chờ được {host}:{port}")


def main() -> int:
    settings = load_settings()
    from urllib.parse import urlparse
    rpc = urlparse(settings.chain_rpc_url)
    wait_tcp(rpc.hostname or "anvil", rpc.port or 8545)
    mqtt_host = os.environ.get("MQTT_HOST", "mosquitto")
    mqtt_port = int(os.environ.get("MQTT_PORT", "1883"))
    wait_tcp(mqtt_host, mqtt_port)

    if settings.database_url:
        dbp = urlparse(settings.database_url.replace("postgresql://", "http://", 1))
        wait_tcp(dbp.hostname or "postgres", dbp.port or 5432)

    dep_path = settings.deployments_path(31337)
    deadline = time.time() + 60
    while not dep_path.exists() and time.time() < deadline:
        time.sleep(1)
    dep = json.loads(dep_path.read_text(encoding="utf-8"))
    contracts = dep["contracts"]
    chain = ChainClient(
        settings.chain_rpc_url, m1_demo.ANVIL_KEY,
        contracts["AnchorRegistry"]["address"],
        contracts["DeviceRegistry"]["address"],
        contracts["RecallRegistry"]["address"],
    )
    db = Db(settings.database_url or str(ROOT / "artifacts/docker_stack.db"))
    core = Core(db, event_hash_url=settings.event_hash_url)
    bridge = start_mqtt_bridge(core, chain, host=mqtt_host, port=mqtt_port)
    print(f"Bridge MQTT sẵn sàng tại {mqtt_host}:{mqtt_port}", flush=True)
    try:
        while True:
            time.sleep(3600)
    finally:
        bridge["close"]()


if __name__ == "__main__":
    raise SystemExit(main())
