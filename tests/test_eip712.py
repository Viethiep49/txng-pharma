from types import SimpleNamespace

from eth_account import Account
from eth_account.messages import encode_typed_data
from fastapi.testclient import TestClient

from core.api import create_app
from core.chain import ANCHOR_EIP712_DOMAIN, sign_anchor_typed_data
from core.projector import Core
from core.db import Db
from tests.test_core import CATALOG


ROOT = "0x" + "12" * 32
CONTRACT = "0x" + "ab" * 20


def _typed_data(root=ROOT, event_count=7, chain_id=31337, contract=CONTRACT):
    return {
        "types": {
            "EIP712Domain": [
                {"name": "name", "type": "string"},
                {"name": "version", "type": "string"},
                {"name": "chainId", "type": "uint256"},
                {"name": "verifyingContract", "type": "address"},
            ],
            "Anchor": [
                {"name": "root", "type": "bytes32"},
                {"name": "eventCount", "type": "uint32"},
            ],
        },
        "primaryType": "Anchor",
        "domain": {**ANCHOR_EIP712_DOMAIN, "chainId": chain_id, "verifyingContract": contract},
        "message": {"root": bytes.fromhex(root[2:]), "eventCount": event_count},
    }


def test_sign_anchor_typed_data_recovers_factory_and_payload_bound():
    factory = Account.create()
    sig = sign_anchor_typed_data(ROOT, 7, factory.key, 31337, CONTRACT)
    recovered = Account.recover_message(encode_typed_data(full_message=_typed_data()), signature=sig)
    assert recovered == factory.address
    # Chữ ký gắn với eventCount; đổi payload thì không còn khớp ví nhà máy.
    recovered_wrong = Account.recover_message(
        encode_typed_data(full_message=_typed_data(event_count=8)), signature=sig
    )
    assert recovered_wrong != factory.address


def test_anchor_signed_endpoint_validates_and_relays():
    db = Db(":memory:")
    db.seed_catalog(str(CATALOG))
    core = Core(db)
    calls = []

    class FakeChain:
        anchor = SimpleNamespace(address=CONTRACT)

        def anchor_root_relayed(self, root_hex, event_count, signature_hex):
            calls.append((root_hex, event_count, signature_hex))
            return {"tx_hash": "0x" + "34" * 32, "block_number": 9}

    app = create_app(core, chain=FakeChain())
    sig = "0x" + "11" * 65
    with TestClient(app) as client:
        assert client.post("/api/anchor/signed", json={}).status_code == 400
        assert client.post("/api/anchor/signed", json={
            "root": "0x1234", "event_count": 7, "signature": sig}).status_code == 400
        r = client.post("/api/anchor/signed", json={
            "root": ROOT, "event_count": 7, "signature": sig})
        assert r.status_code == 200
        assert r.json()["ok"] is True and r.json()["block_number"] == 9
        assert calls == [(ROOT, 7, sig)]
