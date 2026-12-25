#!/usr/bin/env python3
"""Demo: sửa trực tiếp raw_json trong DB để /verify phát hiện dữ liệu bị sửa.

Ví dụ:
    .venv/bin/python scripts/demo_gia_mao.py            # sửa hạn dùng một sự kiện đã neo
    .venv/bin/python scripts/demo_gia_mao.py --undo     # phục hồi raw_json gốc
    .venv/bin/python scripts/demo_gia_mao.py --db artifacts/m1_stack.db --event-id 1

Script không sửa event_hash/prehash/raw_hash — đúng kịch bản kẻ xấu sửa DB.
Sau khi sửa, mở /verify?code=<mã> để thấy ❌ "Dữ liệu đã bị sửa sau khi neo".
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "artifacts/m1_stack.db"
DEFAULT_BACKUP = ROOT / "artifacts/demo_gia_mao_backup.json"


def pick_event(conn: sqlite3.Connection, event_id: int | None) -> sqlite3.Row:
    if event_id is not None:
        row = conn.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        if row is None:
            raise SystemExit(f"Không tìm thấy sự kiện #{event_id}")
        return row
    rows = conn.execute(
        "SELECT * FROM events WHERE anchor_id IS NOT NULL AND raw_json IS NOT NULL ORDER BY id DESC"
    ).fetchall()
    for row in rows:
        try:
            obj = json.loads(row["raw_json"])
        except Exception:
            continue
        ilmd = obj.get("ilmd") if isinstance(obj.get("ilmd"), dict) else {}
        if ilmd.get("itemExpirationDate") or ilmd.get("lotNumber"):
            return row
    if rows:
        return rows[0]
    raise SystemExit("Không có sự kiện đã neo để sửa; hãy chạy stack/demo trước.")


def code_for_event(conn: sqlite3.Connection, event_id: int) -> str | None:
    rows = conn.execute("SELECT epc FROM event_epcs WHERE event_id=?", (event_id,)).fetchall()
    for row in rows:
        epc = row["epc"]
        if isinstance(epc, str) and epc.startswith("urn:epc:id:sgtin:"):
            return epc
    return rows[0]["epc"] if rows else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB), help="đường dẫn SQLite (mặc định artifacts/m1_stack.db)")
    ap.add_argument("--backup", default=str(DEFAULT_BACKUP), help="file lưu raw_json gốc để undo")
    ap.add_argument("--event-id", type=int, default=None)
    ap.add_argument("--undo", action="store_true", help="phục hồi raw_json từ file backup")
    args = ap.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        raise SystemExit(f"Không thấy DB {db_path}; hãy chạy stack (scripts/run_stack.py) trước.")
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    backup_path = Path(args.backup)

    if args.undo:
        if not backup_path.exists():
            raise SystemExit(f"Không có file backup {backup_path}")
        backup = json.loads(backup_path.read_text(encoding="utf-8"))
        conn.execute("UPDATE events SET raw_json=? WHERE id=?",
                     (backup["raw_json"], int(backup["event_id"])))
        conn.commit()
        print(f"Đã phục hồi raw_json sự kiện #{backup['event_id']} — mở /verify để thấy ✅ trở lại.")
        conn.close()
        return 0

    row = pick_event(conn, args.event_id)
    event_id = int(row["id"])
    raw = row["raw_json"]
    try:
        obj = json.loads(raw)
    except Exception as exc:
        raise SystemExit(f"raw_json sự kiện #{event_id} không phải JSON: {exc}")
    old_expiry = None
    ilmd = obj.get("ilmd")
    if isinstance(ilmd, dict):
        old_expiry = ilmd.get("itemExpirationDate")
        ilmd["itemExpirationDate"] = "2099-12-31"
        ilmd["demoTampered"] = True
    else:
        old_expiry = obj.get("eventTime")
        obj["ilmd"] = {"itemExpirationDate": "2099-12-31", "demoTampered": True}
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_text(json.dumps({
        "event_id": event_id, "raw_json": raw, "old_value": old_expiry,
        "note": "Backup để --undo phục hồi raw_json gốc.",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    new_raw = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    conn.execute("UPDATE events SET raw_json=? WHERE id=?", (new_raw, event_id))
    conn.commit()
    code = code_for_event(conn, event_id)
    conn.close()
    print(f"Đã sửa raw_json sự kiện #{event_id} (itemExpirationDate {old_expiry!r} → '2099-12-31').")
    print(f"KHÔNG sửa event_hash/prehash/raw_hash. Backup: {backup_path}")
    if code:
        print(f"Mở: /verify?code={code}")
    print("Chạy lại với --undo để phục hồi.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
