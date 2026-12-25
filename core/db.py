"""Lớp truy cập dữ liệu dùng chung cho SQLite (test) và PostgreSQL (Compose).

- Chuỗi kết nối bắt đầu bằng ``postgres://``/``postgresql://`` (hoặc biến
  ``DATABASE_URL``) dùng psycopg 3; còn lại dùng sqlite3.
- Mã nghiệp vụ vẫn viết câu lệnh với dấu ``?``; lớp adapter tự đổi sang ``%s``
  và bổ sung ``RETURNING id`` khi chèn vào bảng có khóa tự tăng.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import gs1

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
  gtin TEXT PRIMARY KEY, name TEXT, active_ingredient TEXT, dosage_form TEXT,
  registration_no TEXT, manufacturer TEXT, company_prefix TEXT
);
CREATE TABLE IF NOT EXISTS locations (
  gln TEXT PRIMARY KEY, name TEXT, type TEXT, active INTEGER DEFAULT 1,
  lat REAL, lon REAL
);
CREATE TABLE IF NOT EXISTS lots (
  gtin TEXT, lot_number TEXT, expiry_date TEXT, PRIMARY KEY (gtin, lot_number)
);
CREATE TABLE IF NOT EXISTS units (
  sgtin TEXT PRIMARY KEY, gtin TEXT, serial TEXT, lot_number TEXT, expiry_date TEXT,
  status TEXT, location_gln TEXT, parent_sscc TEXT, last_event_utc TEXT,
  suspect INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_hash TEXT UNIQUE, prehash TEXT, hash_kind TEXT DEFAULT 'internal',
  raw_hash TEXT, company_id TEXT DEFAULT '8938505',
  type TEXT, action TEXT, biz_step TEXT, disposition TEXT,
  event_time_utc TEXT, where_gln TEXT, parent_id TEXT, lot_number TEXT,
  raw_json TEXT, chain_seq INTEGER, chain_hash TEXT, anchor_id INTEGER,
  created_at_utc TEXT
);
CREATE TABLE IF NOT EXISTS event_epcs (
  event_id INTEGER, epc TEXT, PRIMARY KEY (event_id, epc)
);
CREATE TABLE IF NOT EXISTS edges (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  parent_sscc TEXT, child_epc TEXT, from_utc TEXT, to_utc TEXT
);
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rule TEXT, severity TEXT, sgtin TEXT, message TEXT,
  created_at_utc TEXT, related_event_id INTEGER, status TEXT DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS scans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT, sgtin TEXT, result TEXT, scanner_gln TEXT, at_utc TEXT,
  lat REAL, lon REAL, province TEXT, ip TEXT
);
CREATE TABLE IF NOT EXISTS devices (
  device_id TEXT PRIMARY KEY, pubkey_hex TEXT, active INTEGER DEFAULT 0,
  tx_hash TEXT, metadata TEXT
);
CREATE TABLE IF NOT EXISTS device_seen (
  device_id TEXT PRIMARY KEY, last_seq INTEGER, last_ts TEXT
);
CREATE TABLE IF NOT EXISTS anchors (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  merkle_root TEXT, event_count INTEGER, first_event_id INTEGER, last_event_id INTEGER,
  tx_hash TEXT, block_number INTEGER, contract TEXT, created_at_utc TEXT
);
CREATE TABLE IF NOT EXISTS chain_state (
  company_id TEXT PRIMARY KEY, last_hash TEXT, seq INTEGER
);
CREATE TABLE IF NOT EXISTS recalls (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lot_number TEXT, level INTEGER, reason TEXT, document_no TEXT,
  created_at_utc TEXT, tx_hash TEXT, block_number INTEGER, contract TEXT
);
CREATE TABLE IF NOT EXISTS incidents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  alert_time TEXT, rule TEXT, severity TEXT, text TEXT, buttons_json TEXT,
  status TEXT DEFAULT 'open', ack_at_utc TEXT, acked_by TEXT,
  opened_at_utc TEXT, escalated_at_utc TEXT, deadline_utc TEXT,
  escalation_minutes INTEGER, created_at_utc TEXT
);
"""


def utc_now():
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def parse_iso(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


_ID_TABLES = {"alerts", "events", "edges", "scans", "anchors", "recalls", "incidents"}

# Toạ độ minh hoạ cho 4 cơ sở trong danh mục mẫu (phục vụ bản đồ hành trình).
LOCATION_COORDS = {
    "8938505000015": (21.0278, 105.8342),  # Nhà máy A — Hà Nội
    "8938600000019": (16.0544, 108.2022),  # Nhà phân phối B — Đà Nẵng
    "8938700000018": (10.7769, 106.7009),  # Nhà thuốc C — TP.HCM
    "8938800000017": (10.0452, 105.7469),  # Nhà thuốc D — Cần Thơ
}


def _is_postgres(path: str) -> bool:
    target = path or os.environ.get("DATABASE_URL", "")
    return target.startswith(("postgres://", "postgresql://"))


def translate_sql(sql: str) -> str:
    """Đổi placeholder ``?`` sang ``%s`` cho psycopg (bỏ qua dấu ? trong chuỗi)."""
    out, quote = [], None
    for ch in sql:
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
        elif ch == "?":
            out.append("%s")
        else:
            out.append(ch)
    return "".join(out)


def pg_schema() -> str:
    return SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")


class _PgCursor:
    def __init__(self, cur, lastrowid=None):
        self._cur = cur
        self.lastrowid = lastrowid

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def __iter__(self):
        return iter(self._cur)


class _PgConnection:
    """Adapter tối thiểu để mã dùng chung ``conn.execute(sql, args)`` với SQLite."""

    def __init__(self, dsn: str):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:  # pragma: no cover - chỉ thiếu khi dùng PostgreSQL
            raise RuntimeError("Cần cài psycopg[binary] để dùng PostgreSQL") from exc
        self._conn = psycopg.connect(dsn, row_factory=dict_row)

    def executescript(self, script: str):
        for stmt in (s.strip() for s in script.split(";")):
            if stmt:
                self.execute(stmt)

    def execute(self, sql: str, args=()):
        text = translate_sql(sql)
        returning = False
        m = re.match(r"^\s*INSERT\s+INTO\s+([a-zA-Z_]+)", text, re.I)
        if (m and m.group(1).lower() in _ID_TABLES
                and "returning" not in text.lower() and "on conflict" not in text.lower()):
            text = text.rstrip().rstrip(";") + " RETURNING id"
            returning = True
        cur = self._conn.execute(text, args)
        if returning:
            row = cur.fetchone()
            return _PgCursor(cur, row["id"] if row else None)
        return _PgCursor(cur)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def current_columns(self, table: str) -> set[str]:
        rows = self.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
            (table,),
        ).fetchall()
        return {r["column_name"] for r in rows}


class Db:
    def __init__(self, path: str = ":memory:"):
        self.path = path or os.environ.get("DATABASE_URL", ":memory:")
        self.backend = "postgres" if _is_postgres(self.path) else "sqlite"
        if self.backend == "postgres":
            self.conn = _PgConnection(self.path)
            self.conn.executescript(pg_schema())
        else:
            if self.path != ":memory:":
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(self.path, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self):
        """Nâng cấp DB cũ tại chỗ (SQLite/PostgreSQL)."""
        if self.backend == "sqlite":
            scan_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(scans)").fetchall()}
            event_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(events)").fetchall()}
            loc_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(locations)").fetchall()}
        else:
            scan_cols = self.conn.current_columns("scans")
            event_cols = self.conn.current_columns("events")
            loc_cols = self.conn.current_columns("locations")
        for name, typ in (("lat", "REAL"), ("lon", "REAL"), ("province", "TEXT"), ("ip", "TEXT")):
            if name not in scan_cols:
                self.conn.execute(f"ALTER TABLE scans ADD COLUMN {name} {typ}")
        for name, typ in (("prehash", "TEXT"), ("hash_kind", "TEXT DEFAULT 'internal'"), ("raw_hash", "TEXT")):
            if name not in event_cols:
                self.conn.execute(f"ALTER TABLE events ADD COLUMN {name} {typ}")
        for name, typ in (("lat", "REAL"), ("lon", "REAL")):
            if name not in loc_cols:
                self.conn.execute(f"ALTER TABLE locations ADD COLUMN {name} {typ}")

    def close(self):
        self.conn.close()

    def seed_catalog(self, catalog_path: str):
        data = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
        for p in data.get("products", []):
            self.conn.execute(
                "INSERT INTO products(gtin,name,active_ingredient,dosage_form,registration_no,manufacturer,company_prefix) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(gtin) DO UPDATE SET name=excluded.name, "
                "active_ingredient=excluded.active_ingredient, dosage_form=excluded.dosage_form, "
                "registration_no=excluded.registration_no, manufacturer=excluded.manufacturer, "
                "company_prefix=excluded.company_prefix",
                (p["gtin"], p.get("name", ""), p.get("activeIngredient", ""), p.get("dosageForm", ""),
                 p.get("registrationNo", ""), p.get("manufacturer", ""), p.get("companyPrefix", "")),
            )
        for lot in data.get("lots", []):
            self.conn.execute(
                "INSERT INTO lots(gtin,lot_number,expiry_date) VALUES (?,?,?) "
                "ON CONFLICT(gtin,lot_number) DO UPDATE SET expiry_date=excluded.expiry_date",
                (lot["gtin"], lot["lotNumber"], lot["expiryDate"]),
            )
        for loc in data.get("locations", []):
            gln = gs1.sgln_to_gln(loc["sgln"])
            if gln:
                lat, lon = loc.get("lat"), loc.get("lon")
                if lat is None or lon is None:
                    lat, lon = LOCATION_COORDS.get(gln, (None, None))
                self.conn.execute(
                    "INSERT INTO locations(gln,name,type,active,lat,lon) VALUES (?,?,?,1,?,?) "
                    "ON CONFLICT(gln) DO UPDATE SET name=excluded.name, type=excluded.type, active=1, "
                    "lat=COALESCE(excluded.lat, locations.lat), lon=COALESCE(excluded.lon, locations.lon)",
                    (gln, loc.get("name", ""), loc.get("type", ""), lat, lon),
                )
        self.conn.commit()
