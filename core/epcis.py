"""Đọc EPCIS 2.0 JSON-LD và băm sự kiện (CBV 2.0 qua OpenEPCIS hoặc hash nội bộ)."""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from . import gs1

CBV_CONTEXT = "https://ref.gs1.org/standards/epcis/epcis-context.jsonld"

EVENT_TYPES = {"ObjectEvent", "AggregationEvent", "TransactionEvent", "TransformationEvent", "AssociationEvent"}
ACTIONS = {"ADD", "OBSERVE", "DELETE"}


@dataclass
class ParsedEvent:
    index: int
    type: str
    action: str
    biz_step: str
    disposition: str
    event_time: datetime
    event_time_offset: str
    read_point_gln: str | None
    biz_location_gln: str | None
    parent_id: str | None
    epcs: list[str] = field(default_factory=list)
    lot_number: str | None = None
    expiry_date: date | None = None
    source_gln: str | None = None
    destination_gln: str | None = None
    event_hash: str = ""
    prehash: str = ""
    hash_kind: str = "internal"
    raw_hash: str = ""
    company_id: str = "unknown"
    raw_json: str = ""

    @property
    def where_gln(self):
        return self.biz_location_gln or self.read_point_gln


def _short_cbv(v):
    if not v:
        return None
    if v.startswith("urn:epcglobal:cbv:") or v.startswith("https://ref.gs1.org/cbv/"):
        idx = max(v.rfind(":"), v.rfind("-"))
        return v[idx + 1:]
    return v


def _canonical(obj, skip=()):
    if isinstance(obj, dict):
        return "{" + ",".join(
            json.dumps(k, ensure_ascii=False) + ":" + _canonical(obj[k])
            for k in sorted(obj) if k not in skip
        ) + "}"
    if isinstance(obj, list):
        return "[" + ",".join(_canonical(x) for x in obj) + "]"
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def event_hash(event: dict) -> str:
    """Hash nội bộ cũ (dùng khi không có dịch vụ CBV); vẫn giữ để tương thích."""
    canonical = _canonical(event, skip=("eventID", "recordTime"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def cbv_hex(value: str) -> str | None:
    """Lấy phần hex từ ``ni:///sha-256;<hex>?ver=CBV2.0`` (hoặc hash nội bộ)."""
    if not value:
        return None
    if value.startswith("ni:///sha-256;"):
        return value.split(";", 1)[1].split("?", 1)[0]
    if value.startswith("sha256:"):
        return value.split(":", 1)[1]
    return value


def verify_cbv_prehash(result: dict) -> bool:
    """Kiểm sha256(prehash) khớp mã CBV do dịch vụ trả (dùng cho test vector)."""
    prehash = result.get("prehash", "")
    got = "ni:///sha-256;" + hashlib.sha256(prehash.encode("utf-8")).hexdigest() + "?ver=CBV2.0"
    return got == result.get("sha-256")


def hash_cbv_events(events: list[dict], url: str, timeout: float = 30.0) -> list[dict]:
    """Gọi dịch vụ OpenEPCIS event-hash-generator theo lô cho toàn bộ danh sách sự kiện."""
    endpoint = url.rstrip("/")
    if not endpoint.endswith("/api/generate/event-hash/document"):
        endpoint += "/api/generate/event-hash/document"
    doc = {
        "@context": [CBV_CONTEXT],
        "id": "https://thuocthat.local/epcis/document",
        "type": "EPCISDocument",
        "schemaVersion": "2.0",
        "creationDate": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "epcisBody": {"eventList": events},
    }
    req = urllib.request.Request(
        endpoint + "?prehash=true",
        data=json.dumps(doc, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, list) or len(data) != len(events):
        raise ValueError(f"Dịch vụ băm trả {len(data) if isinstance(data, list) else 'không phải mảng'} kết quả cho {len(events)} sự kiện")
    for item in data:
        if not isinstance(item, dict) or "sha-256" not in item or "prehash" not in item:
            raise ValueError("Kết quả dịch vụ băm thiếu sha-256/prehash")
    return data


def parse_event(index: int, e: dict) -> ParsedEvent:
    etype = e.get("type")
    if etype not in EVENT_TYPES:
        raise ValueError(f"type không hợp lệ: {etype}")
    action = e.get("action", "")
    if etype in ("ObjectEvent", "AggregationEvent", "TransactionEvent") and action not in ACTIONS:
        raise ValueError(f"action phải là ADD/OBSERVE/DELETE, nhận '{action}'")
    if not e.get("eventTime"):
        raise ValueError("Thiếu eventTime")
    try:
        t = datetime.fromisoformat(e["eventTime"].replace("Z", "+00:00"))
    except Exception as exc:
        raise ValueError(f"eventTime sai định dạng: {e.get('eventTime')}") from exc
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    tz = e.get("eventTimeZoneOffset") or "+00:00"
    biz_step = _short_cbv(e.get("bizStep"))
    if not biz_step:
        raise ValueError("Thiếu bizStep")
    disposition = _short_cbv(e.get("disposition")) or ""

    epcs: list[str] = []
    for key in ("epcList", "childEPCs", "inputEPCList", "outputEPCList"):
        val = e.get(key)
        if isinstance(val, list):
            epcs.extend(str(x) for x in val)
    parent = e.get("parentID")
    for epc in epcs + ([parent] if parent else []):
        if not (gs1.is_sgtin(epc) or gs1.is_sscc(epc)):
            raise ValueError(f"Mã không đúng dạng SGTIN/SSCC URN: {epc}")
    if not epcs and not parent:
        raise ValueError("Sự kiện không có mã nào")

    def gln_of(obj, field_name):
        if not isinstance(obj, dict) or not obj.get("id"):
            return None
        g = gs1.sgln_to_gln(obj["id"])
        if g is None:
            raise ValueError(f"{field_name} không đúng dạng SGLN: {obj['id']}")
        return g

    ilmd = e.get("ilmd") or {}
    lot = ilmd.get("cbvmda:lotNumber") or ilmd.get("lotNumber")
    exp_raw = ilmd.get("cbvmda:itemExpirationDate") or ilmd.get("itemExpirationDate")
    expiry = None
    if exp_raw:
        try:
            expiry = date.fromisoformat(exp_raw[:10])
        except Exception as exc:
            raise ValueError(f"Hạn dùng sai định dạng: {exp_raw}") from exc

    def first_source(field_name):
        arr = e.get(field_name) or []
        for item in arr:
            if isinstance(item, dict):
                val = item.get("source") or item.get("destination")
                if val:
                    return gs1.sgln_to_gln(val)
        return None

    read_point = gln_of(e.get("readPoint"), "readPoint")
    biz_location = gln_of(e.get("bizLocation"), "bizLocation")
    company_id = None
    for epc in epcs:
        parsed = gs1.parse_sgtin_urn(epc)
        if parsed:
            company_id = parsed[2]
            break
    if company_id is None:
        # SSCC cùng công ty sản xuất: urn:epc:id:sscc:<company_prefix>.<serial>
        for epc in epcs:
            if epc.startswith("urn:epc:id:sscc:"):
                rest = epc.split("urn:epc:id:sscc:", 1)[1]
                company_id = rest.split(".", 1)[0]
                break
    if company_id is None:
        where_gln = biz_location or read_point
        if where_gln and len(where_gln) >= 8:
            company_id = where_gln[:7]
    return ParsedEvent(
        index=index, type=etype, action=action, biz_step=biz_step, disposition=disposition,
        event_time=t, event_time_offset=tz,
        read_point_gln=read_point,
        biz_location_gln=biz_location,
        parent_id=parent, epcs=epcs, lot_number=lot, expiry_date=expiry,
        source_gln=first_source("sourceList"), destination_gln=first_source("destinationList"),
        event_hash=event_hash(e), raw_hash=event_hash(e),
        company_id=company_id or "unknown",
        raw_json=json.dumps(e, ensure_ascii=False, sort_keys=True),
    )


def parse_document(doc: dict, max_events: int = 10000):
    """Trả (events, errors). Lỗi theo từng sự kiện, không bỏ cả tài liệu."""
    events, errors = [], []
    if doc.get("type") != "EPCISDocument":
        return events, [{"index": -1, "reason": "Tài liệu phải có type = EPCISDocument"}]
    event_list = (doc.get("epcisBody") or {}).get("eventList")
    if not isinstance(event_list, list):
        return events, [{"index": -1, "reason": "Thiếu epcisBody.eventList"}]
    if len(event_list) > max_events:
        return events, [{"index": -1, "reason": f"Tối đa {max_events} sự kiện mỗi lần gửi, nhận được {len(event_list)}"}]
    for i, e in enumerate(event_list):
        try:
            events.append(parse_event(i, e))
        except ValueError as exc:
            errors.append({"index": i, "reason": str(exc)})
    return events, errors
