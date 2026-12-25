"""Web API (FastAPI): capture, verify, trace, proof, alerts, trang /verify."""
from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import ai as ai_core
from . import chatbot as chatbot_core
from . import telegram as telegram_core
from .anchor import anchor_pending
from .chain import ANCHORED_AT_SELECTOR
from .config import Settings, load_settings
from .projector import Core

ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT / "frontend"


def create_app(core: Core, chain=None, telegram_outbox: str | Path | None = None,
               settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="ThuốcThật API", version="0.1.0")
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIR)), name="assets")
    settings = settings or load_settings()
    outbox_path = Path(telegram_outbox) if telegram_outbox is not None else ROOT / "artifacts/telegram_outbox.json"
    ai_cache = {"at": 0.0, "value": None}
    tg_dry = not (settings.telegram_bot_token and settings.telegram_chat_id)

    def dashboard_ai():
        now = time.monotonic()
        if ai_cache["value"] is None or now - ai_cache["at"] > 60:
            ai_cache["value"] = ai_core.detect_conveyor_anomalies(ai_core.generate_conveyor_metrics())
            ai_cache["at"] = now
        return ai_cache["value"]

    def to_web(path: str, request: Request):
        """Chuyển các trang HTML cũ sang giao diện Next.js, giữ nguyên query string."""
        query = request.url.query
        target = f"{settings.web_url}{path}" + (f"?{query}" if query else "")
        return RedirectResponse(target, status_code=307)

    @app.middleware("http")
    async def api_key_guard(request: Request, call_next):
        if settings.api_key and request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if request.headers.get("x-api-key") != settings.api_key:
                return JSONResponse(status_code=401, content={"detail": "Thiếu/sai X-Api-Key"})
        return await call_next(request)

    async def optional_json(request: Request) -> dict:
        raw = await request.body()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    @app.get("/health")
    def health():
        n_events = core._one("SELECT COUNT(*) AS n FROM events")["n"]
        n_anchors = core._one("SELECT COUNT(*) AS n FROM anchors")["n"]
        return {"ok": True, "events": n_events, "anchors": n_anchors}

    @app.post("/capture")
    async def capture(request: Request):
        raw = await request.body()
        if len(raw) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Body vượt quá 5 MB")
        try:
            body = json.loads(raw)
        except Exception:
            raise HTTPException(status_code=400, detail="Body không phải JSON hợp lệ")
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Body phải là đối tượng JSON")
        result = core.ingest_document(body)
        if result["accepted"] == 0 and result["rejected"] and not result["duplicates"]:
            return JSONResponse(status_code=400, content=result)
        return result

    @app.get("/api/verify")
    def api_verify(request: Request, code: str, scannerGln: str | None = None,
                   lat: float | None = None, lon: float | None = None,
                   province: str | None = None):
        xff = request.headers.get("x-forwarded-for", "")
        ip = xff.split(",")[0].strip() if xff else (request.client.host if request.client else None)
        return core.verify(code, scannerGln, lat=lat, lon=lon, province=province, ip=ip)

    @app.get("/api/trace")
    def api_trace(code: str):
        out = core.trace(code)
        if out is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy serial")
        return out

    @app.get("/api/case")
    def api_case(code: str):
        out = core.case_units(code)
        if out is None:
            raise HTTPException(status_code=400, detail="Mã thùng SSCC không đúng định dạng")
        return out

    @app.get("/api/readiness")
    def api_readiness():
        counts = {
            "events": core._one("SELECT COUNT(*) AS n FROM events")["n"],
            "cbv_events": core._one("SELECT COUNT(*) AS n FROM events WHERE hash_kind='cbv'")["n"],
            "anchors": core._one("SELECT COUNT(*) AS n FROM anchors")["n"],
            "recalls": core._one("SELECT COUNT(*) AS n FROM recalls")["n"],
        }
        try:
            import psycopg  # noqa: F401
            pg_ok = True
        except Exception:
            pg_ok = False
        rows = [
            {"nhom": "EPCIS 2.0 / GS1", "muc": "Sẵn sàng" if counts["events"] else "Chưa có dữ liệu",
             "diem": 100 if counts["events"] else 0,
             "bang_chung": f"{counts['events']} sự kiện EPCIS, SGTIN/GS1 Digital Link, SGLN, SSCC"},
            {"nhom": "Hash sự kiện CBV 2.0", "muc": "Sẵn sàng" if counts["cbv_events"] else "Tùy chọn (đang dùng hash nội bộ)",
             "diem": 100 if counts["events"] and counts["cbv_events"] == counts["events"] else (60 if counts["events"] else 0),
             "bang_chung": f"{counts['cbv_events']}/{counts['events']} sự kiện có hash CBV; còn lại fallback SHA-256 nội bộ"},
            {"nhom": "Neo Merkle on-chain", "muc": "Sẵn sàng" if counts["anchors"] else "Chờ neo",
             "diem": 100 if counts["anchors"] else 0,
             "bang_chung": f"{counts['anchors']} đợt neo, hợp đồng AnchorRegistry có anchoredAt + EIP-712"},
            {"nhom": "Truy xuất & thu hồi lô", "muc": "Sẵn sàng" if counts["recalls"] else "Sẵn sàng (chưa phát thu hồi)",
             "diem": 100 if counts["recalls"] else 80,
             "bang_chung": f"{counts['recalls']} đợt thu hồi, chặn bán RECALLED, báo cáo theo cơ sở"},
            {"nhom": "Bảo vệ API ghi", "muc": "Đã bật API_KEY" if settings.api_key else "Chưa bật (cấu hình được)",
             "diem": 100 if settings.api_key else 70,
             "bang_chung": "X-Api-Key cho POST/PUT/PATCH/DELETE" if settings.api_key else "Đặt API_KEY trong .env để bắt buộc key"},
            {"nhom": "PostgreSQL", "muc": "Hỗ trợ khi cài psycopg" if not pg_ok else "Sẵn sàng",
             "diem": 100 if pg_ok else 50,
             "bang_chung": "DATABASE_URL=postgresql://...; mặc định SQLite cho bản demo/test"},
            {"nhom": "Telegram", "muc": "Gửi thật" if (settings.telegram_bot_token and settings.telegram_chat_id) else "Dry-run (chưa gửi thật)",
             "diem": 100 if (settings.telegram_bot_token and settings.telegram_chat_id) else 60,
             "bang_chung": "long polling + nút ack/open/leo thang" if (settings.telegram_bot_token and settings.telegram_chat_id) else "Outbox có nút, callback, leo thang; chưa gửi Telegram thật"},
        ]
        total = round(sum(r["diem"] for r in rows) / len(rows))
        return {"overall": total, "rows": rows}

    @app.get("/api/lots/{lot}/units")
    def api_lot(lot: str):
        out = core.lot_units(lot)
        if out is None:
            raise HTTPException(status_code=404, detail=f"Không có serial nào thuộc lô {lot}")
        return out

    @app.get("/api/alerts")
    def api_alerts(limit: int = 100):
        rows = core._all("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    @app.get("/api/events")
    def api_events(limit: int = 50):
        rows = core._all(
            "SELECT id,event_hash,prehash,hash_kind,raw_hash,company_id,type,action,biz_step,disposition,"
            "event_time_utc,where_gln,parent_id,lot_number,chain_seq,chain_hash,anchor_id "
            "FROM events ORDER BY id DESC LIMIT ?", (limit,)
        )
        return [dict(r) for r in rows]

    @app.get("/api/anchors")
    def api_anchors():
        return [dict(r) for r in core._all("SELECT * FROM anchors ORDER BY id DESC")]

    @app.get("/api/chain/verify")
    def api_chain_verify(company_id: str | None = None):
        return core.verify_chain(company_id or "8938505")

    @app.get("/api/audit/verify-chain")
    def api_audit_verify_chain(company_id: str | None = None):
        return core.verify_chain(company_id or "8938505")

    @app.get("/api/chain/info")
    def api_chain_info():
        """Cấu hình công khai để trang /chain tự gọi JSON-RPC của Anvil."""
        contracts = None
        chain_id = None
        if chain is not None:
            chain_id = int(chain.w3.eth.chain_id)
            contracts = {
                "AnchorRegistry": chain.anchor.address,
                "DeviceRegistry": chain.devices.address,
                "RecallRegistry": chain.recalls.address if chain.recalls is not None else None,
            }
        return {
            "rpc_url": settings.public_rpc_url,
            "chain_id": chain_id,
            "network": "Mạng blockchain mô phỏng cục bộ" if chain_id == 31337 else "",
            "contracts": contracts,
        }

    @app.get("/api/proof")
    def api_proof(code: str):
        proof = core.proof_for_code(code)
        if proof is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy bằng chứng đã neo cho mã này")
        proof["selector"] = ANCHORED_AT_SELECTOR
        # Chỉ trả RPC công khai cho trình duyệt; không bao giờ trả RPC máy chủ
        # (có thể chứa API key của Alchemy/Infura...).
        proof["rpc_url"] = settings.public_rpc_url
        if chain is not None:
            proof["contract"] = chain.anchor.address
            proof["chain_id"] = chain.w3.eth.chain_id
            proof["anchored_at_on_chain"] = chain.anchored_at(proof["root"])
        return proof

    @app.post("/api/recalls")
    async def api_create_recall(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Body phải là đối tượng JSON")
        lot_number = body.get("lot_number")
        if not isinstance(lot_number, str) or not lot_number.strip():
            raise HTTPException(status_code=400, detail="lot_number phải là chuỗi không rỗng")
        level = body.get("level")
        if isinstance(level, bool) or not isinstance(level, int):
            raise HTTPException(status_code=400, detail="level phải là số nguyên 1, 2 hoặc 3")
        reason = body.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise HTTPException(status_code=400, detail="reason phải là chuỗi không rỗng")
        document_no = body.get("document_no", "")
        if document_no is not None and not isinstance(document_no, str):
            raise HTTPException(status_code=400, detail="document_no phải là chuỗi")
        try:
            out = core.create_recall(lot_number.strip(), level, reason.strip(),
                                     document_no or "", chain=chain)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return out

    @app.get("/api/recalls")
    def api_list_recalls():
        return core.list_recalls()

    @app.get("/api/recalls/{recall_id}/report")
    def api_recall_report(recall_id: int):
        out = core.recall_report(recall_id)
        if out is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đợt thu hồi")
        return out

    @app.post("/api/telegram/test-alert")
    async def api_telegram_test_alert(request: Request):
        body = await optional_json(request)
        ai_out = ai_core.detect_conveyor_anomalies(ai_core.generate_conveyor_metrics())
        if not ai_out["alerts"]:
            raise HTTPException(status_code=500, detail="Không sinh được cảnh báo mẫu")
        alert = ai_out["alerts"][0]
        msg = ai_core.format_telegram_alert(alert)
        if body.get("escalation_minutes") is not None:
            msg["escalation_minutes"] = int(body["escalation_minutes"])
        alert_time = body.get("alert_time") or alert["time"]
        out = telegram_core.dispatch_alert(
            core, msg, alert_time=alert_time, rule=alert["rule"],
            severity=alert["severity"], dry_run=tg_dry, outbox_path=outbox_path, now=body.get("now"),
            token=settings.telegram_bot_token, chat_id=settings.telegram_chat_id,
        )
        return out

    @app.post("/api/telegram/callback")
    async def api_telegram_callback(request: Request):
        body = await optional_json(request)
        callback_data = body.get("callback_data")
        user = body.get("user") or body.get("from")
        cq = body.get("callback_query")
        if isinstance(cq, dict):
            callback_data = callback_data or cq.get("data")
            frm = cq.get("from") if isinstance(cq.get("from"), dict) else {}
            user = user or frm.get("username") or frm.get("id")
        try:
            return telegram_core.handle_callback(core, callback_data, user=str(user) if user else None,
                                                 now=body.get("now"), dry_run=tg_dry, outbox_path=outbox_path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/telegram/check-escalations")
    async def api_telegram_escalations(request: Request):
        body = await optional_json(request)
        escalated = telegram_core.escalate_overdue(
            core, now=body.get("now"), outbox_path=outbox_path, dry_run=tg_dry,
            token=settings.telegram_bot_token, chat_id=settings.telegram_chat_id,
        )
        mode = telegram_core.telegram_mode(tg_dry)
        return {"ok": True, "dry_run": mode["dry_run"], "sent": any(e["dispatch"].get("sent") for e in escalated),
                "count": len(escalated), "escalated": escalated, "note": mode["note"], "mode": mode["mode"]}

    @app.get("/api/telegram/status")
    def api_telegram_status():
        return telegram_core.status_payload(core, outbox_path=outbox_path, dry_run=tg_dry)

    @app.get("/api/telegram/outbox")
    def api_telegram_outbox():
        entries = []
        if outbox_path.exists():
            try:
                raw = json.loads(outbox_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    entries = raw[-20:]
            except (ValueError, OSError):
                entries = []
        mode = telegram_core.telegram_mode(tg_dry)
        return {"dry_run": mode["dry_run"], "real": mode["real"], "mode": mode["mode"],
                "sent": False, "note": mode["note"], "outbox": str(outbox_path), "entries": entries,
                "incidents": telegram_core.list_incidents(core)}

    @app.get("/api/lots")
    def api_lots():
        rows = core._all(
            "SELECT u.lot_number, u.gtin, COUNT(*) AS units, MAX(u.expiry_date) AS expiry_date, "
            "p.name AS product_name FROM units u LEFT JOIN products p ON p.gtin=u.gtin "
            "GROUP BY u.lot_number, u.gtin ORDER BY u.lot_number"
        )
        return [dict(r) for r in rows]

    @app.get("/api/dashboard")
    def api_dashboard():
        ai_out = dashboard_ai()
        alerts = [dict(r) for r in core._all("SELECT * FROM alerts ORDER BY id DESC LIMIT 30")]
        recent_events = [dict(r) for r in core._all(
            "SELECT id,biz_step,disposition,event_time_utc,where_gln,parent_id,lot_number,anchor_id "
            "FROM events ORDER BY id DESC LIMIT 12"
        )]
        anchors = [dict(r) for r in core._all("SELECT * FROM anchors ORDER BY id DESC LIMIT 10")]
        locs = {r["gln"]: r["name"] for r in core._all("SELECT gln,name FROM locations")}
        for ev in recent_events:
            ev["where_name"] = locs.get(ev["where_gln"])
        counts = {
            "events": core._one("SELECT COUNT(*) AS n FROM events")["n"],
            "units": core._one("SELECT COUNT(*) AS n FROM units")["n"],
            "alerts": core._one("SELECT COUNT(*) AS n FROM alerts")["n"],
            "anchors": core._one("SELECT COUNT(*) AS n FROM anchors")["n"],
            "recalls": core._one("SELECT COUNT(*) AS n FROM recalls")["n"],
            "lots": core._one("SELECT COUNT(DISTINCT lot_number) AS n FROM units")["n"],
        }
        return {"ai": ai_out, "alerts": alerts, "recent_events": recent_events,
                "anchors": anchors, "counts": counts}

    @app.post("/api/chatbot")
    async def api_chatbot(request: Request):
        data = await optional_json(request)
        question = str(data.get("question", "")).strip()
        if not question:
            raise HTTPException(status_code=400, detail="Thiếu câu hỏi")
        return chatbot_core.answer(question, core)

    @app.get("/api/chatbot/metrics")
    def api_chatbot_metrics():
        return chatbot_core.metrics()

    @app.post("/api/anchor")
    def api_anchor():
        if chain is None:
            raise HTTPException(status_code=503, detail="Chưa cấu hình chain")
        out = anchor_pending(core, chain)
        if out is None:
            return {"ok": True, "message": "Không có sự kiện chưa neo"}
        return {"ok": True, **out}

    @app.post("/api/anchor/signed")
    async def api_anchor_signed(request: Request):
        """Chuyển tiếp hộ chữ ký EIP-712 của ví nhà máy (relayer trả gas)."""
        if chain is None:
            raise HTTPException(status_code=503, detail="Chưa cấu hình chain")
        data = await optional_json(request)
        root = str(data.get("root", "")).strip()
        signature = str(data.get("signature", "")).strip()
        try:
            event_count = int(data.get("event_count"))
            root_bytes = bytes.fromhex(root.removeprefix("0x"))
            sig_bytes = bytes.fromhex(signature.removeprefix("0x"))
        except Exception:
            raise HTTPException(status_code=400, detail="root/signature/event_count không hợp lệ")
        if len(root_bytes) != 32 or len(sig_bytes) != 65 or event_count < 0:
            raise HTTPException(status_code=400, detail="root phải 32 byte, chữ ký 65 byte")
        try:
            tx = chain.anchor_root_relayed("0x" + root_bytes.hex(), event_count, "0x" + sig_bytes.hex())
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Chữ ký không hợp lệ hoặc bị từ chối: {exc}")
        return {"ok": True, **tx, "root": "0x" + root_bytes.hex(), "event_count": event_count}

    @app.get("/verify")
    def verify_page(request: Request):
        return to_web("/verify", request)

    @app.get("/chain")
    def chain_page(request: Request):
        return to_web("/chain", request)

    @app.get("/chain/tx/{tx_hash}")
    def chain_tx_page(tx_hash: str, request: Request):
        return to_web(f"/chain/tx/{tx_hash}", request)

    @app.get("/dashboard")
    def dashboard_page(request: Request):
        return to_web("/dashboard", request)

    @app.get("/scan")
    def scan_page(request: Request):
        return to_web("/scan", request)

    @app.get("/recalls")
    def recalls_page(request: Request):
        return to_web("/recalls", request)

    @app.get("/telegram")
    def telegram_page(request: Request):
        return to_web("/telegram", request)

    @app.get("/")
    def home(request: Request):
        return to_web("/scan", request)

    return app
