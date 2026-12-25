"""Anchor worker: gom các sự kiện chưa neo thành cây Merkle và neo root lên AnchorRegistry."""
from __future__ import annotations

from . import merkle


def anchor_pending(core, chain) -> dict | None:
    pending = core.unanchored_events()
    if not pending:
        return None
    event_ids = [r["id"] for r in pending]
    hashes = [r["event_hash"] for r in pending]
    tree = merkle.build_tree(hashes)
    root = tree["root"]
    tx = chain.anchor_root(root, len(hashes))
    anchor_id = core.create_anchor_record(
        root, event_ids, tx["tx_hash"], tx["block_number"], chain.anchor.address
    )
    # sanity: root vừa tính đã có trên chain
    if chain.anchored_at(root) == 0:
        raise RuntimeError(f"Root {root} chưa có trên AnchorRegistry sau khi neo")
    return {
        "anchor_id": anchor_id, "merkle_root": root, "event_count": len(hashes),
        "event_ids": event_ids, "tx_hash": tx["tx_hash"], "block_number": tx["block_number"],
        "contract": chain.anchor.address,
    }
