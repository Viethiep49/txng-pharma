"""Kiểm tra phần an toàn của script deploy Anvil (không cần Anvil thật)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import deploy as deploy_script  # noqa: E402


def _contracts():
    return {
        "AnchorRegistry": {"address": "0x" + "11" * 20},
        "DeviceRegistry": {"address": "0x" + "22" * 20},
        "RecallRegistry": {"address": "0x" + "33" * 20},
    }


class _FakeEth:
    def __init__(self, chain_id, code=b"\x60"):
        self.chain_id = chain_id
        self.code = code

    def get_code(self, _address):
        return self.code


class _FakeWeb3:
    class HTTPProvider:
        def __init__(self, url):
            self.url = url

    def __init__(self, _provider):
        self.eth = _FakeEth(31337)

    @staticmethod
    def to_checksum_address(value):
        return value

    def is_connected(self):
        return True


def test_deploy_rejects_non_anvil_chain(monkeypatch):
    class WrongChainWeb3(_FakeWeb3):
        def __init__(self, _provider):
            self.eth = _FakeEth(11155111)

    monkeypatch.setattr(deploy_script, "Web3", WrongChainWeb3)
    with pytest.raises(RuntimeError, match="chainId 31337"):
        deploy_script.deploy_and_register(forge="/bin/true")


def test_contracts_live_checks_chain_id_and_code():
    w3 = _FakeWeb3(None)
    data = {"chain_id": 31337, "contracts": _contracts()}
    assert deploy_script.contracts_live(w3, data) is True

    assert deploy_script.contracts_live(w3, {**data, "chain_id": 1}) is False
    w3.eth.code = b""
    assert deploy_script.contracts_live(w3, data) is False


def test_contracts_live_requires_all_three_contracts():
    w3 = _FakeWeb3(None)
    data = {"chain_id": 31337, "contracts": _contracts()}
    data["contracts"].pop("RecallRegistry")
    assert deploy_script.contracts_live(w3, data) is False
