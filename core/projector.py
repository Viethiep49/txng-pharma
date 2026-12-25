"""Lõi nghiệp vụ: tiếp nhận EPCIS, máy trạng thái serial, luật BR-01..BR-08,
truy vết xuyên SSCC, kiểm tra thật/giả."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone

from . import epcis, gs1, merkle, scan_ai
from .db import Db, iso, parse_iso, utc_now

ALL_STATUSES = {"COMMISSIONED", "PACKED", "IN_TRANSIT", "RECEIVED", "DISPENSED",
                "RECALLED", "DESTROYED", "VOID", "SUSPECT"}
MOVES = {
    "shipping": ({"COMMISSIONED", "PACKED", "RECEIVED"}, "IN_TRANSIT"),
    "receiving": ({"IN_TRANSIT"}, "RECEIVED"),
    "dispensing": ({"RECEIVED"}, "DISPENSED"),
    "destroying": (ALL_STATUSES, "DESTROYED"),
    "decommissioning": (ALL_STATUSES, "DESTROYED"),
}


@dataclass
class Rejection:
    reason: str
    alert: dict | None = None


class Core:
    def __init__(self, db: Db, event_hash_url: str | None = None):
        self.db = db
        self.event_hash_url = event_hash_url

    # ---------------- helpers ----------------
    def _one(self, sql, args=()):
        return self.db.conn.execute(sql, args).fetchone()

    def _all(self, sql, args=()):
        return self.db.conn.execute(sql, args).fetchall()

    def _insert_alert(self, rule, severity, sgtin, message, related_event_id=None, created=None):
        created = created or iso(utc_now())
        cur = self.db.conn.execute(
            "INSERT INTO alerts(rule,severity,sgtin,message,created_at_utc,related_event_id) VALUES (?,?,?,?,?,?)",
            (rule, severity, sgtin, message, created, related_event_id),
        )
        return {"id": cur.lastrowid, "rule": rule, "severity": severity, "sgtin": sgtin,
                "message": message, "created_at_utc": created, "related_event_id": related_event_id}

    def _chain_hash(self, company_id: str, event_hash: str):
        row = self._one("SELECT last_hash, seq FROM chain_state WHERE company_id=?", (company_id,))
        if row is None:
            prev, seq = "0" * 64, 0
        else:
            prev, seq = row["last_hash"], row["seq"]
        seq += 1
        h = hashlib.sha256(bytes.fromhex(prev) + event_hash.encode("utf-8")).hexdigest()
        self.db.conn.execute(
            "INSERT INTO chain_state(company_id,last_hash,seq) VALUES (?,?,?) "
            "ON CONFLICT(company_id) DO UPDATE SET last_hash=excluded.last_hash, seq=excluded.seq",
            (company_id, h, seq),
        )
        return seq, h

    # ---------------- check ----------------
    def _check(self, ev: epcis.ParsedEvent) -> Rejection | None:
        where = ev.where_gln
        if not where:
            return Rejection("Thiếu readPoint/bizLocation")
        loc = self._one("SELECT * FROM locations WHERE gln=?", (where,))
        if loc is None or not loc["active"]:
            return Rejection(
                f"Địa điểm GLN {where} chưa đăng ký hoặc đang tạm ngưng",
                {"rule": "UNREGISTERED_LOCATION", "severity": "medium", "sgtin": None,
                 "message": f"Sự kiện {ev.biz_step} từ địa điểm chưa đăng ký {where}"},
            )

        if ev.type == "ObjectEvent" and ev.action == "ADD" and ev.biz_step == "commissioning":
            return self._check_commissioning(ev)

        if ev.type == "AggregationEvent":
            if not ev.parent_id or not gs1.is_sscc(ev.parent_id):
                return Rejection("AggregationEvent cần parentID là SSCC")
            if ev.action == "DELETE":
                open_edges = self._one(
                    "SELECT COUNT(*) AS n FROM edges WHERE parent_sscc=? AND to_utc IS NULL", (ev.parent_id,)
                )
                if not open_edges or open_edges["n"] == 0:
                    return Rejection(f"SSCC {ev.parent_id} hiện không chứa gì để tách")

        for epc in [x for x in ev.epcs if gs1.is_sgtin(x)]:
            if self._one("SELECT 1 FROM units WHERE sgtin=?", (epc,)) is None:
                return Rejection(
                    f"Serial {epc} chưa từng được kích hoạt (commissioning)",
                    {"rule": "UNKNOWN_SERIAL", "severity": "high", "sgtin": epc,
                     "message": f"Có sự kiện {ev.biz_step} cho serial chưa từng xuất xưởng tại {where}: nghi mã giả"},
                )

        if ev.type == "ObjectEvent":
            for sscc in [x for x in ev.epcs if gs1.is_sscc(x)]:
                units = self.units_inside(sscc, ev.event_time)
                if not units:
                    return Rejection(f"SSCC {sscc} không chứa đơn vị nào tại thời điểm {ev.event_time.isoformat()}")
        return None

    def _check_commissioning(self, ev: epcis.ParsedEvent) -> Rejection | None:
        if not ev.lot_number:
            return Rejection("Sự kiện commissioning phải có số lô trong ilmd")
        parsed = []
        for epc in ev.epcs:
            p = gs1.parse_sgtin_urn(epc)
            if p is None:
                return Rejection(f"Commissioning chỉ nhận SGTIN: {epc}")
            parsed.append(p)
            if self._one("SELECT 1 FROM products WHERE gtin=?", (p[0],)) is None:
                return Rejection(f"GTIN {p[0]} chưa có trong danh mục thuốc")
            if self._one("SELECT 1 FROM units WHERE sgtin=?", (epc,)) is not None:
                return Rejection(
                    f"Serial {epc} đã được kích hoạt trước đó",
                    {"rule": "DUPLICATE_COMMISSIONING", "severity": "high", "sgtin": epc,
                     "message": "Kích hoạt lại một serial đã tồn tại: nghi sao chép mã"},
                )
        gtin = parsed[0][0]
        lot = self._one("SELECT 1 FROM lots WHERE gtin=? AND lot_number=?", (gtin, ev.lot_number))
        if lot is None and ev.expiry_date is None:
            return Rejection(f"Lô {ev.lot_number} chưa có trong danh mục và sự kiện không có hạn dùng")
        return None

    # ---------------- apply ----------------
    def _apply(self, ev: epcis.ParsedEvent, event_id: int) -> list[dict]:
        alerts = []
        where = self._one("SELECT * FROM locations WHERE gln=?", (ev.where_gln,))
        t = ev.event_time

        if ev.type == "ObjectEvent" and ev.biz_step == "commissioning" and ev.action == "ADD":
            gtin = gs1.parse_sgtin_urn(ev.epcs[0])[0]
            lot = self._one("SELECT * FROM lots WHERE gtin=? AND lot_number=?", (gtin, ev.lot_number))
            if lot is None:
                self.db.conn.execute("INSERT INTO lots(gtin,lot_number,expiry_date) VALUES (?,?,?)",
                                     (gtin, ev.lot_number, ev.expiry_date.isoformat()))
                expiry = ev.expiry_date
            else:
                expiry = ev.expiry_date or date.fromisoformat(lot["expiry_date"])
            for epc in ev.epcs:
                _, serial, _ = gs1.parse_sgtin_urn(epc)
                self.db.conn.execute(
                    "INSERT INTO units(sgtin,gtin,serial,lot_number,expiry_date,status,location_gln,parent_sscc,last_event_utc,suspect) "
                    "VALUES (?,?,?,?,?,?,?,?,?,0)",
                    (epc, gtin, serial, ev.lot_number, expiry.isoformat(), "COMMISSIONED", where["gln"], None, iso(t)),
                )
            return alerts

        if ev.type == "AggregationEvent":
            return self._apply_aggregation(ev, where, t, alerts)

        if ev.type != "ObjectEvent" or ev.biz_step not in MOVES:
            return alerts

        units = []
        for epc in ev.epcs:
            if gs1.is_sscc(epc):
                units.extend(self.units_inside(epc, t))
            else:
                u = self._one("SELECT * FROM units WHERE sgtin=?", (epc,))
                if u:
                    units.append(u)
        seen = set()
        for u in units:
            if u["sgtin"] in seen:
                continue
            seen.add(u["sgtin"])
            last_ev = parse_iso(u["last_event_utc"]) if u["last_event_utc"] else None
            if last_ev and t < last_ev:
                alerts.append(self._insert_alert(
                    "OUT_OF_ORDER", "low", u["sgtin"],
                    f"Sự kiện {ev.biz_step} lúc {ev.event_time.isoformat()} đến sau sự kiện mới hơn; lưu lịch sử, không đổi trạng thái",
                ))
                continue
            status = u["status"]
            if status in ("DESTROYED", "VOID"):
                alerts.append(self._insert_alert("INACTIVE_UNIT", "high", u["sgtin"],
                                                 f"Có sự kiện {ev.biz_step} cho đơn vị đã {status}"))
                continue

            if ev.biz_step == "dispensing" and not self._check_dispense(ev, u, where, alerts):
                self.db.conn.execute("UPDATE units SET last_event_utc=? WHERE sgtin=?", (iso(t), u["sgtin"]))
                continue

            if status == "RECALLED" and MOVES[ev.biz_step][1] != "DESTROYED":
                self.db.conn.execute("UPDATE units SET location_gln=?, last_event_utc=? WHERE sgtin=?",
                                     (where["gln"], iso(t), u["sgtin"]))
                continue

            from_statuses, to_status = MOVES[ev.biz_step]
            if status not in from_statuses:
                # Quyết định có chủ ý: giữ nguyên trạng thái khi sai trình tự,
                # chỉ ghi cảnh báo SEQUENCE (để không kéo trạng thái lùi/tiến sai).
                alerts.append(self._insert_alert(
                    "SEQUENCE", "medium", u["sgtin"],
                    f"Bước {ev.biz_step} không hợp lệ khi đơn vị đang ở trạng thái {status}; giữ nguyên trạng thái",
                ))
                continue
            self.db.conn.execute(
                "UPDATE units SET status=?, location_gln=?, last_event_utc=? WHERE sgtin=?",
                (to_status, where["gln"], iso(t), u["sgtin"]),
            )
        return alerts

    def _check_dispense(self, ev, u, loc, alerts):
        if u["status"] == "RECALLED":
            alerts.append(self._insert_alert(
                "RECALLED_DISPENSE", "critical", u["sgtin"],
                f"Bán đơn vị thuộc lô đang thu hồi tại {loc['name']}",
            ))
            return False
        if u["status"] == "DISPENSED":
            prev = self._one(
                "SELECT e.id FROM events e JOIN event_epcs x ON x.event_id=e.id "
                "WHERE x.epc=? AND e.biz_step='dispensing' ORDER BY e.id LIMIT 1", (u["sgtin"],)
            )
            alerts.append(self._insert_alert(
                "DOUBLE_DISPENSE", "high", u["sgtin"],
                f"Serial đã bán trước đó, nay lại báo bán tại {loc['name']} ({loc['gln']}): nghi mã bị sao chép",
                related_event_id=prev["id"] if prev else None,
            ))
            self.db.conn.execute("UPDATE units SET suspect=1 WHERE sgtin=?", (u["sgtin"],))
            return False
        if loc["type"] not in ("Pharmacy", "Hospital"):
            alerts.append(self._insert_alert(
                "DISPENSE_NOT_PHARMACY", "medium", u["sgtin"],
                f"Bán tại cơ sở không phải nhà thuốc/bệnh viện: {loc['name']}",
            ))
        expiry = date.fromisoformat(u["expiry_date"])
        if ev.event_time.date() > expiry:
            alerts.append(self._insert_alert(
                "EXPIRED_DISPENSE", "high", u["sgtin"],
                f"Bán thuốc quá hạn dùng {expiry.isoformat()}",
            ))
        return True

    def _apply_aggregation(self, ev, loc, t, alerts):
        parent = ev.parent_id
        if ev.action == "ADD":
            for child in ev.epcs:
                self.db.conn.execute(
                    "INSERT INTO edges(parent_sscc,child_epc,from_utc,to_utc) VALUES (?,?,?,NULL)",
                    (parent, child, iso(t)),
                )
                u = self._one("SELECT * FROM units WHERE sgtin=?", (child,))
                if u is None:
                    continue
                if u["status"] not in ("COMMISSIONED", "RECEIVED"):
                    alerts.append(self._insert_alert(
                        "SEQUENCE", "medium", u["sgtin"],
                        f"Đóng gói khi đơn vị đang {u['status']}",
                    ))
                new_status = u["status"] if u["status"] == "RECALLED" else "PACKED"
                self.db.conn.execute(
                    "UPDATE units SET status=?, parent_sscc=?, location_gln=?, last_event_utc=? WHERE sgtin=?",
                    (new_status, parent, loc["gln"], iso(t), u["sgtin"]),
                )
        elif ev.action == "DELETE":
            open_edges = self._all("SELECT * FROM edges WHERE parent_sscc=? AND to_utc IS NULL", (parent,))
            targets = open_edges
            if ev.epcs:
                wanted = set(ev.epcs)
                targets = [e for e in open_edges if e["child_epc"] in wanted]
            for edge in targets:
                self.db.conn.execute("UPDATE edges SET to_utc=? WHERE id=?", (iso(t), edge["id"]))
                u = self._one("SELECT * FROM units WHERE sgtin=?", (edge["child_epc"],))
                if u is None:
                    continue
                new_status = u["status"]
                if u["status"] in ("PACKED", "RECEIVED", "IN_TRANSIT"):
                    new_status = "COMMISSIONED" if loc["type"] == "Factory" else "RECEIVED"
                self.db.conn.execute(
                    "UPDATE units SET parent_sscc=NULL, status=?, location_gln=?, last_event_utc=? WHERE sgtin=?",
                    (new_status, loc["gln"], iso(t), u["sgtin"]),
                )
        return alerts

    def units_inside(self, sscc: str, at: datetime, depth: int = 0):
        if depth > 6:
            return []
        at_iso = iso(at)
        edges = self._all(
            "SELECT * FROM edges WHERE parent_sscc=? AND from_utc<=? AND (to_utc IS NULL OR to_utc>?)",
            (sscc, at_iso, at_iso),
        )
        result, seen = [], set()
        for e in edges:
            child = e["child_epc"]
            if child in seen:
                continue
            seen.add(child)
            if gs1.is_sscc(child):
                result.extend(self.units_inside(child, at, depth + 1))
            else:
                u = self._one("SELECT * FROM units WHERE sgtin=?", (child,))
                if u:
                    result.append(u)
        return result

    # ---------------- ingest ----------------
    def _apply_cbv_hashes(self, events: list[epcis.ParsedEvent]) -> str | None:
        """Gắn hash CBV 2.0 theo lô từ dịch vụ OpenEPCIS nếu có cấu hình."""
        if not self.event_hash_url or not events:
            return None
        try:
            raws = [json.loads(ev.raw_json) for ev in events]
            results = epcis.hash_cbv_events(raws, self.event_hash_url)
            for ev, result in zip(events, results):
                ev.prehash = str(result["prehash"])
                ev.event_hash = str(result["sha-256"])
                ev.hash_kind = "cbv"
                # raw_hash luôn là hash nội bộ để phát hiện sửa raw_json kể cả khi có CBV
                ev.raw_hash = epcis.event_hash(raws[ev.index]) if False else epcis.event_hash(json.loads(ev.raw_json))
            return None
        except Exception as exc:  # dịch vụ lỗi -> không làm mất dữ liệu, ghi rõ fallback
            for ev in events:
                ev.hash_kind = "internal"
                ev.event_hash = ev.raw_hash or epcis.event_hash(json.loads(ev.raw_json))
            return f"Không dùng được dịch vụ CBV ({exc}); đã fallback hash nội bộ"

    def _integrity_for_event(self, ev_row: dict) -> dict:
        """Kiểm raw_json còn khớp hash đã lưu và (nếu CBV) băm lại qua dịch vụ."""
        stored_hash = ev_row.get("event_hash") or ""
        raw = ev_row.get("raw_json")
        if not raw:
            return {"ok": False, "hash_kind": ev_row.get("hash_kind") or "internal",
                    "reason": "Thiếu raw_json để đối chiếu", "steps": ["raw_json rỗng"]}
        try:
            raw_obj = json.loads(raw)
        except Exception as exc:
            return {"ok": False, "hash_kind": ev_row.get("hash_kind") or "internal",
                    "reason": f"raw_json không đọc được: {exc}", "steps": ["raw_json không hợp lệ"]}
        steps = []
        internal_now = epcis.event_hash(raw_obj)
        stored_raw_hash = ev_row.get("raw_hash") or ""
        kind = ev_row.get("hash_kind") or "internal"
        if stored_raw_hash and internal_now != stored_raw_hash:
            steps.append("raw_json đã bị sửa (hash nội bộ không khớp raw_hash đã lưu)")
        if kind == "cbv":
            if self.event_hash_url:
                try:
                    result = epcis.hash_cbv_events([raw_obj], self.event_hash_url)[0]
                    if result.get("sha-256") != stored_hash:
                        steps.append("băm lại raw_json qua dịch vụ CBV không khớp event_hash đã lưu")
                    stored_prehash = ev_row.get("prehash") or ""
                    if stored_prehash and result.get("prehash") != stored_prehash:
                        steps.append("prehash hiện tại khác prehash đã lưu")
                    if not epcis.verify_cbv_prehash(result):
                        steps.append("sha256(prehash) không khớp mã CBV do dịch vụ trả")
                except Exception as exc:
                    steps.append(f"không gọi được dịch vụ CBV để kiểm lại: {exc}")
            else:
                stored_prehash = ev_row.get("prehash") or ""
                if not stored_prehash:
                    steps.append("thiếu prehash CBV đã lưu")
                elif stored_hash and "ni:///sha-256;" + hashlib.sha256(stored_prehash.encode("utf-8")).hexdigest() + "?ver=CBV2.0" != stored_hash:
                    steps.append("sha256(prehash) không khớp event_hash CBV")
        else:
            if not stored_raw_hash:
                # DB cũ: raw_hash chưa có, so hash nội bộ trực tiếp (bỏ eventID/recordTime)
                if internal_now != stored_hash:
                    steps.append("raw_json đã bị sửa (hash nội bộ không khớp event_hash đã lưu)")
        return {"ok": not steps, "hash_kind": kind,
                "reason": "; ".join(steps) if steps else None, "steps": steps}

    def ingest_document(self, doc: dict, commit: bool = True) -> dict:
        events, errors = epcis.parse_document(doc)
        accepted = duplicates = 0
        rejected = list(errors)
        alerts = []
        hash_warning = self._apply_cbv_hashes(events)
        for ev in events:
            if self._one("SELECT 1 FROM events WHERE event_hash=?", (ev.event_hash,)) is not None:
                duplicates += 1
                continue
            rejection = self._check(ev)
            if rejection is not None:
                rejected.append({"index": ev.index, "reason": rejection.reason})
                if rejection.alert:
                    a = rejection.alert
                    alerts.append(self._insert_alert(a["rule"], a["severity"], a.get("sgtin"), a["message"]))
                continue
            seq, chain_hash = self._chain_hash(ev.company_id, ev.event_hash)
            cur = self.db.conn.execute(
                "INSERT INTO events(event_hash,prehash,hash_kind,raw_hash,company_id,type,action,biz_step,disposition,"
                "event_time_utc,where_gln,parent_id,lot_number,raw_json,chain_seq,chain_hash,created_at_utc) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ev.event_hash, ev.prehash, ev.hash_kind, ev.raw_hash, ev.company_id,
                 ev.type, ev.action, ev.biz_step, ev.disposition, iso(ev.event_time),
                 ev.where_gln, ev.parent_id, ev.lot_number, ev.raw_json, seq, chain_hash, iso(utc_now())),
            )
            event_id = cur.lastrowid
            for epc in ev.epcs:
                self.db.conn.execute(
                    "INSERT INTO event_epcs(event_id,epc) VALUES (?,?) ON CONFLICT(event_id,epc) DO NOTHING",
                    (event_id, epc),
                )
            if ev.parent_id:
                self.db.conn.execute(
                    "INSERT INTO event_epcs(event_id,epc) VALUES (?,?) ON CONFLICT(event_id,epc) DO NOTHING",
                    (event_id, ev.parent_id),
                )
            alerts.extend(self._apply(ev, event_id))
            accepted += 1
        if commit:
            self.db.conn.commit()
        out = {"accepted": accepted, "duplicates": duplicates, "rejected": rejected, "alerts": alerts}
        if hash_warning:
            out["hash_warning"] = hash_warning
        return out

    def ingest_raw_events(self, raw_events: list[dict], commit: bool = True) -> dict:
        return self.ingest_document({
            "type": "EPCISDocument", "schemaVersion": "2.0",
            "epcisBody": {"eventList": raw_events},
        }, commit=commit)

    # ---------------- queries / verify / trace ----------------
    def _unit_view(self, u):
        prod = self._one("SELECT * FROM products WHERE gtin=?", (u["gtin"],))
        loc = self._one("SELECT * FROM locations WHERE gln=?", (u["location_gln"],)) if u["location_gln"] else None
        return {
            "sgtin": u["sgtin"], "gtin": u["gtin"], "serial": u["serial"],
            "product_name": prod["name"] if prod else None,
            "registration_no": prod["registration_no"] if prod else None,
            "manufacturer": prod["manufacturer"] if prod else None,
            "lot_number": u["lot_number"], "expiry_date": u["expiry_date"],
            "status": u["status"], "location_gln": u["location_gln"],
            "location_name": loc["name"] if loc else None,
            "parent_sscc": u["parent_sscc"], "suspect": bool(u["suspect"]),
        }

    _VERIFY_MSG = {
        "VALID": "Hợp lệ: mã có trong hệ thống, chưa bán, còn hạn.",
        "ALREADY_DISPENSED": "Mã này đã được ghi nhận bán trước đó. Nếu bạn vừa mua hộp này thì bình thường; nếu chưa, hãy báo nhà thuốc.",
        "NOT_FOUND": "Không tìm thấy mã trong hệ thống. Không nên sử dụng; vui lòng báo cơ sở bán hoặc cơ quan quản lý.",
        "RECALLED": "Lô thuốc này đang bị THU HỒI. Không sử dụng, liên hệ nơi bán để trả lại.",
        "EXPIRED": "Thuốc đã quá hạn dùng.",
        "SUSPECT": "Mã đang được xác minh do có dấu hiệu bất thường. Vui lòng giữ lại hộp và liên hệ nhà thuốc.",
        "INACTIVE": "Mã đã bị hủy, không còn hiệu lực.",
        "INVALID_CODE": "Mã không đúng định dạng GS1 (SGTIN hoặc Digital Link).",
    }

    def verify(self, code: str, scanner_gln: str | None = None,
               lat=None, lon=None, province: str | None = None, ip: str | None = None,
               now: datetime | None = None):
        now = now or utc_now()
        if isinstance(now, str):
            now = parse_iso(now)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        lat, lon = scan_ai.normalize_coords(lat, lon)
        province = (str(province).strip() or None) if province is not None else None
        if province is None and lat is not None and lon is not None:
            province = scan_ai.infer_province(lat, lon)
        ip = (str(ip).strip() or None) if ip is not None else None
        parsed = gs1.parse_scan_code(code)
        unit = None
        if parsed:
            unit = self._one("SELECT * FROM units WHERE gtin=? AND serial=?", parsed)
        if parsed is None:
            result = "INVALID_CODE"
        elif unit is None:
            result = "NOT_FOUND"
        elif unit["status"] == "RECALLED":
            result = "RECALLED"
        elif unit["status"] in ("DESTROYED", "VOID"):
            result = "INACTIVE"
        elif unit["suspect"]:
            result = "SUSPECT"
        elif now.date() > date.fromisoformat(unit["expiry_date"]):
            result = "EXPIRED"
        elif unit["status"] == "DISPENSED":
            result = "ALREADY_DISPENSED"
        else:
            result = "VALID"

        cur = self.db.conn.execute(
            "INSERT INTO scans(code,sgtin,result,scanner_gln,at_utc,lat,lon,province,ip) VALUES (?,?,?,?,?,?,?,?,?)",
            (code, unit["sgtin"] if unit else None, result, scanner_gln, iso(now), lat, lon, province, ip),
        )
        scan_id = cur.lastrowid
        self.db.conn.commit()
        scan_count = self._one("SELECT COUNT(*) AS n FROM scans WHERE sgtin=?", (unit["sgtin"],))["n"] if unit else 0
        risk = scan_ai.risk_for_scan(
            self.db.conn, scan_id, code, unit["sgtin"] if unit else None, now,
            lat=lat, lon=lon, province=province, ip=ip,
        )

        out = {"result": result, "message": self._VERIFY_MSG[result], "risk": risk}
        if unit:
            view = self._unit_view(unit)
            out.update({
                "sgtin": unit["sgtin"],
                "digital_link": gs1.to_digital_link(unit["gtin"], unit["serial"], unit["lot_number"]),
                **{k: view[k] for k in ("product_name", "registration_no", "manufacturer", "lot_number",
                                        "expiry_date", "status", "location_name")},
                "scan_count": scan_count,
            })
        return out

    def trace(self, code: str):
        parsed = gs1.parse_scan_code(code)
        if not parsed:
            return None
        u = self._one("SELECT * FROM units WHERE gtin=? AND serial=?", parsed)
        if u is None:
            return None
        locs = {r["gln"]: dict(r) for r in self._all("SELECT gln,name,lat,lon FROM locations")}
        steps = {}

        def add_events(epc, frm, to, via):
            rows = self._all(
                "SELECT e.* FROM event_epcs x JOIN events e ON e.id=x.event_id "
                "WHERE x.epc=? AND e.event_time_utc>=? AND e.event_time_utc<=? ORDER BY e.id",
                (epc, frm, to),
            )
            for e in rows:
                if e["id"] in steps:
                    continue
                where = e["where_gln"]
                loc = locs.get(where) or {}
                steps[e["id"]] = {
                    "event_id": e["id"], "event_time_utc": e["event_time_utc"], "type": e["type"],
                    "action": e["action"], "biz_step": e["biz_step"], "disposition": e["disposition"],
                    "where_gln": where, "where_name": loc.get("name"), "via": via,
                    "lat": loc.get("lat"), "lon": loc.get("lon"),
                }

        def walk(epc, frm, to, depth):
            if depth > 5:
                return
            edges = self._all("SELECT * FROM edges WHERE child_epc=?", (epc,))
            for edge in edges:
                f = max(edge["from_utc"], frm)
                tt = min(edge["to_utc"] or "9999", to)
                if f > tt:
                    continue
                add_events(edge["parent_sscc"], f, tt, edge["parent_sscc"])
                walk(edge["parent_sscc"], f, tt, depth + 1)

        add_events(u["sgtin"], "0000", "9999", None)
        walk(u["sgtin"], "0000", "9999", 0)
        journey = sorted(steps.values(), key=lambda s: (s["event_time_utc"], s["event_id"]))
        return {"unit": self._unit_view(u), "journey": journey}

    def case_units(self, code: str):
        """Quét thùng SSCC: liệt kê các hộp bên trong (kể cả đã tách khỏi thùng)."""
        sscc = gs1.parse_sscc_code(code)
        if not sscc:
            return None
        now = utc_now()
        active = {u["sgtin"] for u in self.units_inside(sscc, now)}
        all_epcs, seen = [], set()

        def collect(parent: str, depth: int = 0):
            if depth > 6:
                return
            for e in self._all("SELECT DISTINCT child_epc FROM edges WHERE parent_sscc=?", (parent,)):
                child = e["child_epc"]
                if child in seen:
                    continue
                seen.add(child)
                if gs1.is_sscc(child):
                    collect(child, depth + 1)
                else:
                    all_epcs.append(child)

        collect(sscc)
        # Bổ sung hộp đang gắn parent_sscc dù chưa có edge (phòng dữ liệu cũ).
        for u in self._all("SELECT sgtin FROM units WHERE parent_sscc=?", (sscc,)):
            if u["sgtin"] not in seen:
                seen.add(u["sgtin"])
                all_epcs.append(u["sgtin"])
        units = []
        for epc in all_epcs:
            u = self._one("SELECT * FROM units WHERE sgtin=?", (epc,))
            if u:
                view = self._unit_view(u)
                view["inside"] = epc in active
                units.append(view)
        units.sort(key=lambda x: x["serial"])
        return {
            "sscc": sscc, "total": len(units), "inside": len(active),
            "unpacked": bool(units) and len(active) == 0,
            "units": units,
        }

    def lot_units(self, lot: str):
        units = self._all("SELECT * FROM units WHERE lot_number=? ORDER BY serial", (lot,))
        if not units:
            return None
        locs = {r["gln"]: dict(r) for r in self._all("SELECT gln,name,type FROM locations")}
        by_location = {}
        for u in units:
            key = u["location_gln"]
            g = by_location.setdefault(key, {"gln": key, "name": locs.get(key, {}).get("name"),
                                             "type": locs.get(key, {}).get("type"), "count": 0, "by_status": {}})
            g["count"] += 1
            g["by_status"][u["status"]] = g["by_status"].get(u["status"], 0) + 1
        return {
            "lot": lot, "total": len(units), "by_location": list(by_location.values()),
            "units": [{"sgtin": u["sgtin"], "serial": u["serial"], "status": u["status"],
                       "location_gln": u["location_gln"], "parent_sscc": u["parent_sscc"],
                       "suspect": bool(u["suspect"])} for u in units],
        }

    # ---------------- thu hồi lô ----------------
    def create_recall(self, lot_number: str, level: int, reason: str, document_no: str = "", chain=None):
        """Tạo đợt thu hồi cho một lô: công bố lên RecallRegistry (nếu có chain),
        chuyển toàn bộ serial trong lô sang RECALLED và ghi cảnh báo."""
        level = int(level)
        if level not in (1, 2, 3):
            raise ValueError("Mức thu hồi phải là 1, 2 hoặc 3")
        if not reason or not str(reason).strip():
            raise ValueError("Phải có lý do thu hồi")
        units = self._all("SELECT sgtin, status FROM units WHERE lot_number=?", (lot_number,))
        if not units:
            raise ValueError(f"Không có serial nào thuộc lô {lot_number}")
        tx = None
        if chain is not None:
            tx = chain.publish_recall(lot_number, level, reason, document_no)
        contract = None
        if chain is not None and getattr(chain, "recalls", None) is not None:
            contract = chain.recalls.address
        now = iso(utc_now())
        cur = self.db.conn.execute(
            "INSERT INTO recalls(lot_number,level,reason,document_no,created_at_utc,tx_hash,block_number,contract) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (lot_number, level, reason, document_no, now,
             tx["tx_hash"] if tx else None, tx["block_number"] if tx else None, contract),
        )
        recall_id = cur.lastrowid
        affected = 0
        for u in units:
            if u["status"] not in ("DESTROYED", "VOID"):
                self.db.conn.execute("UPDATE units SET status='RECALLED' WHERE sgtin=?", (u["sgtin"],))
                affected += 1
        self._insert_alert(
            "RECALL_PUBLISHED", "medium", None,
            f"Thu hồi lô {lot_number} mức {level}: {reason}",
            created=now,
        )
        self.db.conn.commit()
        return {
            "id": recall_id, "lot_number": lot_number, "level": level,
            "reason": reason, "document_no": document_no, "created_at_utc": now,
            "tx_hash": tx["tx_hash"] if tx else None,
            "block_number": tx["block_number"] if tx else None,
            "contract": contract, "affected_units": affected,
        }

    def list_recalls(self):
        return [dict(r) for r in self._all("SELECT * FROM recalls ORDER BY id DESC")]

    def recall_report(self, recall_id: int):
        rec = self._one("SELECT * FROM recalls WHERE id=?", (int(recall_id),))
        if rec is None:
            return None
        base = self.lot_units(rec["lot_number"])
        if base is None:
            return None
        return {**dict(rec), **base}

    # ---------------- Merkle / anchor helpers ----------------
    def unanchored_events(self):
        return self._all(
            "SELECT id,event_hash FROM events WHERE anchor_id IS NULL ORDER BY id"
        )

    def mark_anchored(self, anchor_id: int, event_ids: list[int]):
        for eid in event_ids:
            self.db.conn.execute("UPDATE events SET anchor_id=? WHERE id=?", (anchor_id, eid))
        self.db.conn.commit()

    def create_anchor_record(self, merkle_root: str, event_ids: list[int],
                             tx_hash: str, block_number: int, contract: str):
        if not event_ids:
            raise ValueError("Chưa có sự kiện nào để neo")
        cur = self.db.conn.execute(
            "INSERT INTO anchors(merkle_root,event_count,first_event_id,last_event_id,tx_hash,block_number,contract,created_at_utc) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (merkle_root, len(event_ids), min(event_ids), max(event_ids), tx_hash, block_number, contract, iso(utc_now())),
        )
        anchor_id = cur.lastrowid
        for eid in event_ids:
            self.db.conn.execute("UPDATE events SET anchor_id=? WHERE id=?", (anchor_id, eid))
        self.db.conn.commit()
        return anchor_id

    def verify_chain(self, company_id: str | None = None) -> dict:
        """Đi lại toàn bộ chuỗi băm của doanh nghiệp, báo vị trí đứt đầu tiên."""
        rows = [dict(r) for r in self._all(
            "SELECT id,company_id,event_hash,chain_seq,chain_hash FROM events "
            "WHERE company_id=? ORDER BY chain_seq, id", (company_id,)
        )]
        prev = "0" * 64
        prev_seq = 0
        error = None
        for idx, row in enumerate(rows):
            expected_seq = prev_seq + 1
            expected_hash = hashlib.sha256(bytes.fromhex(prev) + row["event_hash"].encode("utf-8")).hexdigest()
            if row["chain_seq"] != expected_seq:
                error = {"index": idx, "event_id": row["id"], "seq": row["chain_seq"],
                         "expected_seq": expected_seq, "reason": "Đứt chuỗi: số thứ tự không liên tục"}
                break
            if (row["chain_hash"] or "").lower() != expected_hash:
                error = {"index": idx, "event_id": row["id"], "seq": row["chain_seq"],
                         "expected": expected_hash, "actual": row["chain_hash"],
                         "reason": "Đứt chuỗi: chain_hash không khớp sự kiện trước"}
                break
            prev = row["chain_hash"]
            prev_seq = row["chain_seq"]
        return {"ok": error is None, "company_id": company_id, "checked": len(rows),
                "broken": error, "head": prev if rows else None, "head_seq": prev_seq if rows else 0}

    def proof_for_code(self, code: str):
        parsed = gs1.parse_scan_code(code)
        if not parsed:
            return None
        u = self._one("SELECT * FROM units WHERE gtin=? AND serial=?", parsed)
        if u is None:
            return None
        # chọn sự kiện đã neo gần nhất của hộp này (hoặc sự kiện commissioning)
        row = self._one(
            "SELECT e.id FROM event_epcs x JOIN events e ON e.id=x.event_id "
            "WHERE x.epc=? AND e.anchor_id IS NOT NULL ORDER BY e.id DESC LIMIT 1", (u["sgtin"],)
        )
        if row is None:
            return None
        event_id = row["id"]
        ev = self._one("SELECT * FROM events WHERE id=?", (event_id,))
        anchor = self._one("SELECT * FROM anchors WHERE id=?", (ev["anchor_id"],))
        batch = self._all(
            "SELECT id,event_hash FROM events WHERE anchor_id=? ORDER BY id", (ev["anchor_id"],)
        )
        hashes = [r["event_hash"] for r in batch]
        idx = [r["id"] for r in batch].index(event_id)
        proof = merkle.proof_for_index(hashes, idx)
        ev_dict = dict(ev)
        integrity = self._integrity_for_event(ev_dict)
        # Nếu bất kỳ sự kiện đã neo nào của hộp bị sửa raw_json thì chứng minh phải báo lỗi,
        # kể cả khi sự kiện mới nhất của hộp vẫn còn nguyên.
        if integrity.get("ok", True):
            related = self._all(
                "SELECT e.* FROM event_epcs x JOIN events e ON e.id=x.event_id "
                "WHERE x.epc=? AND e.anchor_id IS NOT NULL ORDER BY e.id DESC LIMIT 100",
                (u["sgtin"],),
            )
            for rel in related:
                check = self._integrity_for_event(dict(rel))
                if not check.get("ok", True):
                    check["tampered_event_id"] = rel["id"]
                    integrity = check
                    break
        return {
            "code": code, "sgtin": u["sgtin"], "event_id": event_id, "event_hash": ev["event_hash"],
            "prehash": ev["prehash"] or "", "hash_kind": ev["hash_kind"] or "internal",
            "raw_hash": ev["raw_hash"] or "", "raw_json": ev["raw_json"],
            "integrity": integrity,
            "chain_hash": ev["chain_hash"], "chain_seq": ev["chain_seq"],
            "leaf": proof["leaf"], "merkle_proof": proof["proof"], "root": proof["root"],
            "unit_status": u["status"],
            "anchor": {"id": anchor["id"], "tx_hash": anchor["tx_hash"], "block_number": anchor["block_number"],
                       "contract": anchor["contract"], "event_count": anchor["event_count"],
                       "merkle_root": anchor["merkle_root"], "created_at_utc": anchor["created_at_utc"]},
        }
