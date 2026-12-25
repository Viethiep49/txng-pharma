"""Cây Merkle SHA-256 (domain-separated) và Merkle proof.

Quy ước để frontend JavaScript tự tính lại:
  leaf_i = SHA256("leaf:" || eventHash_i)          (eventHash là chuỗi utf-8, ví dụ "sha256:ab...")
  node   = SHA256("node:" || left_bytes || right_bytes)
  node lẻ cuối cây được ghép với chính nó.
"""
from __future__ import annotations

import hashlib


def _sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def leaf_hash(event_hash: str) -> bytes:
    return _sha256(b"leaf:" + event_hash.encode("utf-8"))


def node_hash(left: bytes, right: bytes) -> bytes:
    return _sha256(b"node:" + left + right)


def build_tree(event_hashes: list[str]) -> dict:
    """Trả {'root': '0x...', 'levels': [[...hex...], ...], 'leaves': [...]}."""
    if not event_hashes:
        raise ValueError("Merkle tree cần ít nhất 1 sự kiện")
    level = [leaf_hash(h) for h in event_hashes]
    levels = [[x.hex() for x in level]]
    while len(level) > 1:
        nxt = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            nxt.append(node_hash(left, right))
        level = nxt
        levels.append([x.hex() for x in level])
    return {"root": "0x" + level[0].hex(), "levels": levels, "leaves": [x.hex() for x in level[:0]] or levels[0]}


def proof_for_index(event_hashes: list[str], index: int) -> dict:
    """Trả {'root': '0x...', 'leaf': hex, 'proof': [{'hash': hex, 'pos': 'left'|'right'}, ...]}."""
    if not (0 <= index < len(event_hashes)):
        raise IndexError("index ngoài phạm vi")
    level = [leaf_hash(h) for h in event_hashes]
    proof = []
    idx = index
    while len(level) > 1:
        if idx % 2 == 0:
            sibling_idx = idx + 1 if idx + 1 < len(level) else idx
            pos = "right"
        else:
            sibling_idx = idx - 1
            pos = "left"
        proof.append({"hash": "0x" + level[sibling_idx].hex(), "pos": pos})
        nxt = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            nxt.append(node_hash(left, right))
        level = nxt
        idx //= 2
    return {"root": "0x" + level[0].hex(), "leaf": "0x" + leaf_hash(event_hashes[index]).hex(), "proof": proof}


def _hex_bytes(h: str) -> bytes:
    return bytes.fromhex(h[2:] if h.startswith("0x") else h)


def verify_proof(leaf_hex: str, proof: list[dict], root_hex: str) -> bool:
    cur = _hex_bytes(leaf_hex)
    for step in proof:
        sib = _hex_bytes(step["hash"])
        cur = node_hash(sib, cur) if step["pos"] == "left" else node_hash(cur, sib)
    return "0x" + cur.hex() == root_hex.lower()


def verify_event_hash(event_hash: str, proof: list[dict], root_hex: str) -> bool:
    return verify_proof("0x" + leaf_hash(event_hash).hex(), proof, root_hex)
