"""Chuyển đổi mã GS1: SGTIN URN <-> GTIN-14 + serial, Digital Link, SGLN -> GLN."""
from __future__ import annotations

import re
from urllib.parse import quote, unquote

_SGTIN_URN = re.compile(r"^urn:epc:id:sgtin:(\d+)\.(\d+)\.(.+)$")
_DIGITAL_LINK = re.compile(r"/01/(\d{8,14})/21/([^/?#]+)")
_SGLN_URN = re.compile(r"^urn:epc:id:sgln:(\d+)\.(\d*)\.(.*)$")
_SSCC_URN = re.compile(r"^urn:epc:id:sscc:\d+\.\d+$")
_SSCC_DL = re.compile(r"/00/(\d{18})(?:/|\?|#|$)")


def is_sscc(epc: str) -> bool:
    return bool(_SSCC_URN.match(epc or ""))


def is_sgtin(epc: str) -> bool:
    return bool(_SGTIN_URN.match(epc or ""))


def parse_sscc_code(code: str):
    """Nhận SSCC URN hoặc GS1 Digital Link /00/<18 số>; trả URN chuẩn hoặc None."""
    text = (code or "").strip()
    if _SSCC_URN.match(text):
        return text
    digits = text if re.fullmatch(r"\d{18}", text) else None
    if digits is None:
        m = _SSCC_DL.search(text)
        if not m:
            return None
        digits = m.group(1)
    if check_digit(digits[:17]) != digits[17]:
        return None
    return f"urn:epc:id:sscc:{digits[:7]}.{digits[7:17]}"


def check_digit(digits: str) -> str:
    """Chữ số kiểm tra GS1 (mod 10, trọng số 3-1 tính từ phải)."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = ord(ch) - 48
        total += d * 3 if i % 2 == 0 else d
    return str((10 - total % 10) % 10)


def is_valid_gtin(gtin14: str) -> bool:
    return len(gtin14) == 14 and gtin14.isdigit() and check_digit(gtin14[:13]) == gtin14[13]


def parse_sgtin_urn(urn: str):
    """urn:epc:id:sgtin:8938505.001234.SN1001 -> (gtin, serial, company_prefix)."""
    m = _SGTIN_URN.match((urn or "").strip())
    if not m:
        return None
    prefix, item_ref_with_indicator, serial_raw = m.groups()
    if len(prefix) + len(item_ref_with_indicator) != 13:
        return None
    body = item_ref_with_indicator[0] + prefix + item_ref_with_indicator[1:]
    gtin = body + check_digit(body)
    return gtin, unquote(serial_raw), prefix


def to_sgtin_urn(gtin14: str, serial: str, company_prefix: str) -> str:
    indicator = gtin14[0]
    item_ref = gtin14[1 + len(company_prefix): 13]
    return f"urn:epc:id:sgtin:{company_prefix}.{indicator}{item_ref}.{serial}"


def parse_scan_code(code: str):
    """Nhận SGTIN URN hoặc GS1 Digital Link; trả (gtin14, serial) hoặc None."""
    code = (code or "").strip()
    urn = parse_sgtin_urn(code)
    if urn is not None:
        return urn[0], urn[1]
    m = _DIGITAL_LINK.search(code)
    if not m:
        return None
    gtin = m.group(1).zfill(14)
    if not is_valid_gtin(gtin):
        return None
    return gtin, unquote(m.group(2))


def to_digital_link(gtin14: str, serial: str, lot: str | None = None) -> str:
    base = f"https://id.gs1.org/01/{gtin14}/21/{quote(serial)}"
    return base + (f"/10/{quote(lot)}" if lot else "")


def sgln_to_gln(sgln: str | None) -> str | None:
    if not sgln:
        return None
    m = _SGLN_URN.match(sgln.strip())
    if not m:
        return None
    body = m.group(1) + m.group(2)
    if len(body) != 12:
        return None
    return body + check_digit(body)
