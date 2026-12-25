#!/usr/bin/env python3
"""API container entrypoint cho Docker Compose / make up.

Chờ Anvil, deploy + đăng ký thiết bị, nạp seed EPCIS, tạo cảnh báo/Telegram
dry-run (hoặc thật nếu có token/chat), chạy worker neo/leo thang/Telegram rồi
phục vụ FastAPI trên 0.0.0.0:8765.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import m1_demo  # noqa: E402
from deploy import deploy_and_register, find_forge  # noqa: E402
from core import ai  # noqa: E402
from core import telegram as tg  # noqa: E402
from core.api import create_app  # noqa: E402
from core.anchor import anchor_pending  # noqa: E402
from core.chain import ChainClient  # noqa: E402
from core.config import load_settings  # noqa: E402
from core.db import Db  # noqa: E402
from core.projector import Core  # noqa: E402
import uvicorn  # noqa: E402


def wait_tcp(host: str, port: int, timeout: float = 90.0) -> None:
    import socket
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1):
                return
        except OSError:
            time.sleep(0.5)
    raise RuntimeError(f"Không chờ được {host}:{port} sau {timeout}s")


def wait_http(url: str, timeout: float = 90.0) -> None:
    import urllib.request
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2).read(1)
            return
        except Exception:
            time.sleep(0.5)


def main() -> int:
    settings = load_settings()
    env = os.environ

    rpc = settings.chain_rpc_url
    parsed = urlparse(rpc)
    wait_tcp(parsed.hostname or "anvil", parsed.port or 8545)
    if settings.event_hash_url:
        eh = urlparse(settings.event_hash_url)
        wait_tcp(eh.hostname or "eventhash", eh.port or 9000)
    if settings.database_url:
        dbp = urlparse(settings.database_url.replace("postgresql://", "http://", 1))
        wait_tcp(dbp.hostname or "postgres", dbp.port or 5432)

    force = env.get("RESET_DEPLOY", "").lower() in ("1", "true", "yes")
    deploy_and_register(forge=find_forge(), rpc_url=rpc, force=force)
    dep = __import__("json").loads(
        settings.deployments_path(31337).read_text(encoding="utf-8")
    )
    contracts = dep["contracts"]
    chain = ChainClient(
        rpc, m1_demo.ANVIL_KEY,
        contracts["AnchorRegistry"]["address"],
        contracts["DeviceRegistry"]["address"],
        contracts["RecallRegistry"]["address"],
    )

    db = Db(settings.database_url or str(ROOT / "artifacts/docker_stack.db"))
    db.seed_catalog(str(m1_demo.SEED_CATALOG))
    core = Core(db, event_hash_url=settings.event_hash_url)

    if core._one("SELECT COUNT(*) AS n FROM events")["n"] == 0:
        lab = __import__("json").loads(m1_demo.LAB_FLOW.read_text(encoding="utf-8"))
        core.ingest_document(lab)
    anchor = anchor_pending(core, chain)

    outbox_file = ROOT / "artifacts/telegram_outbox.json"
    tg_real = bool(settings.telegram_bot_token and settings.telegram_chat_id)
    tg_dry = not tg_real
    alert = core._one("SELECT * FROM alerts ORDER BY id DESC LIMIT 1")
    if alert and core._one("SELECT COUNT(*) AS n FROM incidents")["n"] == 0:
        t0 = datetime.now(timezone.utc)
        msg = ai.format_telegram_alert(dict(alert))
        msg["escalation_minutes"] = settings.escalation_minutes
        dispatch = tg.dispatch_alert(
            core, msg, alert_time=alert["created_at_utc"], rule=alert["rule"],
            severity=alert["severity"], dry_run=tg_dry, outbox_path=outbox_file,
            now=t0, token=settings.telegram_bot_token, chat_id=settings.telegram_chat_id,
        )
        inc_id = dispatch["incident"]["id"]
        if tg_dry:
            if outbox_file.exists():
                pass
            tg.handle_callback(core, f"open:{inc_id}", user="dieu-phoi-vien",
                               now=t0, dry_run=True, outbox_path=outbox_file)
            tg.escalate_overdue(core, now=t0 + timedelta(minutes=11),
                                outbox_path=outbox_file, dry_run=True)

    app = create_app(core, chain, telegram_outbox=outbox_file, settings=settings)
    stop = threading.Event()

    def anchor_worker():
        while not stop.wait(settings.anchor_interval_s):
            try:
                pending = core._one("SELECT COUNT(*) AS n FROM events WHERE anchor_id IS NULL")["n"]
                if pending:
                    anchor_pending(core, chain)
            except Exception as exc:
                print(f"[neo] lỗi: {exc}", flush=True)

    def escalation_worker():
        while not stop.wait(30):
            try:
                tg.escalate_overdue(
                    core, outbox_path=outbox_file, dry_run=tg_dry,
                    token=settings.telegram_bot_token, chat_id=settings.telegram_chat_id,
                )
            except Exception as exc:
                print(f"[leo thang] lỗi: {exc}", flush=True)

    def telegram_poller():
        offset = None
        while not stop.is_set():
            try:
                offset, _ = tg.poll_once(
                    core, settings.telegram_bot_token, offset,
                    dry_run=False, outbox_path=outbox_file, timeout=25,
                )
            except Exception as exc:
                print(f"[telegram] lỗi: {exc}", flush=True)
                stop.wait(3)

    threading.Thread(target=anchor_worker, daemon=True).start()
    threading.Thread(target=escalation_worker, daemon=True).start()
    if tg_real:
        threading.Thread(target=telegram_poller, daemon=True).start()

    print(f"Docker API sẵn sàng: http://0.0.0.0:8765 (Telegram "
          f"{'THẬT' if tg_real else 'dry-run'}), neo={anchor is not None}", flush=True)
    uvicorn.run(app, host="0.0.0.0", port=8765, log_level="info")
    stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
