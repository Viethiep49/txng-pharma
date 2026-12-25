"""Giao tiếp blockchain qua JSON-RPC (Anvil khi dev, Sepolia khi demo).

Hợp đồng đã biên dịch trong contracts/:
  AnchorRegistry: anchoredAt(root), latestRoot(), getAnchor(id), count(), anchor(bytes32 root, uint32 eventCount)
  Cả 3 hợp đồng: chỉ ví isWriter mới ghi được (người triển khai được cấp sẵn).
  DeviceRegistry: registerDevice(bytes32 id, bytes32 pubKeyHash, string metadata), getDevice(id), isActive(id)
  RecallRegistry: publishRecall(bytes32 lotHash, uint8 level, string reason, string documentNo)
"""
from __future__ import annotations

from eth_account import Account
from eth_account.messages import encode_typed_data
from web3 import Web3

ANCHOR_ABI = [
    {"type": "function", "name": "anchor", "stateMutability": "nonpayable",
     "inputs": [{"name": "root", "type": "bytes32"}, {"name": "eventCount", "type": "uint32"}],
     "outputs": [{"name": "id", "type": "uint256"}]},
    {"type": "function", "name": "anchorWithSig", "stateMutability": "nonpayable",
     "inputs": [{"name": "root", "type": "bytes32"}, {"name": "eventCount", "type": "uint32"},
                {"name": "signature", "type": "bytes"}],
     "outputs": [{"name": "id", "type": "uint256"}]},
    {"type": "function", "name": "anchorDigest", "stateMutability": "view",
     "inputs": [{"name": "root", "type": "bytes32"}, {"name": "eventCount", "type": "uint32"}],
     "outputs": [{"name": "", "type": "bytes32"}]},
    {"type": "function", "name": "setWriter", "stateMutability": "nonpayable",
     "inputs": [{"name": "account", "type": "address"}, {"name": "allowed", "type": "bool"}],
     "outputs": []},
    {"type": "function", "name": "latestRoot", "stateMutability": "view", "inputs": [],
     "outputs": [{"type": "bytes32"}]},
    {"type": "function", "name": "count", "stateMutability": "view", "inputs": [],
     "outputs": [{"type": "uint256"}]},
    {"type": "function", "name": "anchoredAt", "stateMutability": "view",
     "inputs": [{"name": "root", "type": "bytes32"}], "outputs": [{"type": "uint64"}]},
    {"type": "function", "name": "getAnchor", "stateMutability": "view",
     "inputs": [{"name": "id", "type": "uint256"}],
     "outputs": [{"name": "root", "type": "bytes32"}, {"name": "submitter", "type": "address"},
                 {"name": "timestamp", "type": "uint64"}, {"name": "eventCount", "type": "uint32"}]},
]

DEVICE_ABI = [
    {"type": "function", "name": "registerDevice", "stateMutability": "nonpayable",
     "inputs": [{"name": "deviceId", "type": "bytes32"}, {"name": "pubKeyHash", "type": "bytes32"},
                {"name": "metadata", "type": "string"}],
     "outputs": []},
    {"type": "function", "name": "getDevice", "stateMutability": "view",
     "inputs": [{"name": "deviceId", "type": "bytes32"}],
     "outputs": [{"name": "pubKeyHash", "type": "bytes32"}, {"name": "owner", "type": "address"},
                 {"name": "active", "type": "bool"}, {"name": "registeredAt", "type": "uint64"},
                 {"name": "revokedAt", "type": "uint64"}, {"name": "metadata", "type": "string"}]},
    {"type": "function", "name": "isActive", "stateMutability": "view",
     "inputs": [{"name": "deviceId", "type": "bytes32"}], "outputs": [{"type": "bool"}]},
    {"type": "function", "name": "revokeDevice", "stateMutability": "nonpayable",
     "inputs": [{"name": "deviceId", "type": "bytes32"}], "outputs": []},
    {"type": "function", "name": "deviceCount", "stateMutability": "view", "inputs": [],
     "outputs": [{"name": "", "type": "uint256"}]},
]

RECALL_ABI = [
    {"type": "function", "name": "publishRecall", "stateMutability": "nonpayable",
     "inputs": [{"name": "lotHash", "type": "bytes32"}, {"name": "level", "type": "uint8"},
                {"name": "reason", "type": "string"}, {"name": "documentNo", "type": "string"}],
     "outputs": [{"name": "id", "type": "uint256"}]},
    {"type": "function", "name": "count", "stateMutability": "view", "inputs": [],
     "outputs": [{"name": "", "type": "uint256"}]},
    {"type": "function", "name": "getRecall", "stateMutability": "view",
     "inputs": [{"name": "id", "type": "uint256"}],
     "outputs": [{"name": "lotHash", "type": "bytes32"}, {"name": "level", "type": "uint8"},
                 {"name": "issuer", "type": "address"}, {"name": "timestamp", "type": "uint64"},
                 {"name": "reason", "type": "string"}, {"name": "documentNo", "type": "string"}]},
]

ANCHOR_EIP712_DOMAIN = {
    "name": "ThuocThat AnchorRegistry",
    "version": "1",
}


def sign_anchor_typed_data(root_hex: str, event_count: int, private_key: str,
                           chain_id: int, verifying_contract: str) -> str:
    """Ký EIP-712 (root, eventCount) bằng ví nhà máy, ngoài chain.

    Trả về chữ ký hex 65 byte (r||s||v) để relayer gửi lên `anchorWithSig`.
    """
    full_message = {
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
        "domain": {
            **ANCHOR_EIP712_DOMAIN,
            "chainId": int(chain_id),
            "verifyingContract": Web3.to_checksum_address(verifying_contract),
        },
        "message": {
            "root": bytes.fromhex(root_hex.removeprefix("0x")),
            "eventCount": int(event_count),
        },
    }
    signable = encode_typed_data(full_message=full_message)
    signed = Account.sign_message(signable, private_key=private_key)
    return "0x" + bytes(signed.signature).hex()


LATEST_ROOT_SELECTOR = "0x" + Web3.keccak(text="latestRoot()")[:4].hex().removeprefix("0x")
# Trang /verify gọi anchoredAt(<root trình duyệt tự tính>) để kiểm được cả các đợt neo cũ.
ANCHORED_AT_SELECTOR = "0x" + Web3.keccak(text="anchoredAt(bytes32)")[:4].hex().removeprefix("0x")


class ChainClient:
    def __init__(self, rpc_url: str, private_key: str, anchor_address: str, device_address: str,
                 recall_address: str | None = None):
        self.w3 = Web3(Web3.HTTPProvider(rpc_url))
        if not self.w3.is_connected():
            raise ConnectionError(f"Không kết nối được RPC {rpc_url}")
        self.account = Account.from_key(private_key)
        self.anchor = self.w3.eth.contract(address=Web3.to_checksum_address(anchor_address), abi=ANCHOR_ABI)
        self.devices = self.w3.eth.contract(address=Web3.to_checksum_address(device_address), abi=DEVICE_ABI)
        self.recalls = (self.w3.eth.contract(address=Web3.to_checksum_address(recall_address), abi=RECALL_ABI)
                        if recall_address else None)

    def _send(self, fn, gas: int = 300_000):
        tx = fn.build_transaction({
            "from": self.account.address,
            "nonce": self.w3.eth.get_transaction_count(self.account.address),
            "gas": gas,
            "gasPrice": self.w3.eth.gas_price,
            "chainId": self.w3.eth.chain_id,
        })
        signed = Account.sign_transaction(tx, self.account.key)
        raw = getattr(signed, "raw_transaction", None) or signed.rawTransaction
        tx_hash = self.w3.eth.send_raw_transaction(raw)
        receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=60)
        if receipt.status != 1:
            raise RuntimeError(f"Giao dịch thất bại: {tx_hash.hex()}")
        return "0x" + tx_hash.hex().removeprefix("0x"), receipt

    # --- AnchorRegistry ---
    def anchor_digest(self, root_hex: str, event_count: int) -> str:
        root_bytes = bytes.fromhex(root_hex.removeprefix("0x"))
        digest = self.anchor.functions.anchorDigest(root_bytes, int(event_count)).call()
        return "0x" + bytes(digest).hex()

    def anchor_root_relayed(self, root_hex: str, event_count: int, signature_hex: str):
        """Relayer gửi giao dịch `anchorWithSig`; quyền ghi do chữ ký ví nhà máy quyết định."""
        root_bytes = bytes.fromhex(root_hex.removeprefix("0x"))
        signature = bytes.fromhex(signature_hex.removeprefix("0x"))
        tx_hash, receipt = self._send(
            self.anchor.functions.anchorWithSig(root_bytes, int(event_count), signature)
        )
        return {"tx_hash": tx_hash, "block_number": receipt.blockNumber}

    def set_writer(self, address: str, allowed: bool = True):
        tx_hash, receipt = self._send(
            self.anchor.functions.setWriter(Web3.to_checksum_address(address), bool(allowed))
        )
        return {"tx_hash": tx_hash, "block_number": receipt.blockNumber}

    def anchor_root(self, root_hex: str, event_count: int):
        root_bytes = bytes.fromhex(root_hex.removeprefix("0x"))
        tx_hash, receipt = self._send(self.anchor.functions.anchor(root_bytes, int(event_count)))
        return {"tx_hash": tx_hash, "block_number": receipt.blockNumber}

    def latest_root(self) -> str:
        return "0x" + bytes(self.anchor.functions.latestRoot().call()).hex()

    def anchored_at(self, root_hex: str) -> int:
        """Thời điểm root được neo (unix giây); 0 nếu root chưa từng được neo."""
        root_bytes = bytes.fromhex(root_hex.removeprefix("0x"))
        return int(self.anchor.functions.anchoredAt(root_bytes).call())

    def anchor_count(self) -> int:
        return int(self.anchor.functions.count().call())

    def get_anchor(self, anchor_id: int) -> dict:
        root, submitter, ts, count = self.anchor.functions.getAnchor(int(anchor_id)).call()
        return {"root": "0x" + bytes(root).hex(), "submitter": submitter, "timestamp": int(ts),
                "event_count": int(count)}

    # --- DeviceRegistry ---
    @staticmethod
    def device_id_bytes(device_id: str) -> bytes:
        return Web3.keccak(text=device_id)

    @staticmethod
    def pubkey_hash(pubkey_hex: str) -> bytes:
        return Web3.keccak(bytes.fromhex(pubkey_hex.removeprefix("0x")))

    def register_device(self, device_id: str, pubkey_hex: str, metadata: str = ""):
        tx_hash, receipt = self._send(self.devices.functions.registerDevice(
            self.device_id_bytes(device_id), self.pubkey_hash(pubkey_hex), metadata
        ))
        return {"tx_hash": tx_hash, "block_number": receipt.blockNumber}

    def device_status(self, device_id: str, pubkey_hex: str) -> dict:
        key = self.device_id_bytes(device_id)
        pub_hash, owner, active, registered_at, revoked_at, metadata = self.devices.functions.getDevice(key).call()
        expected = self.pubkey_hash(pubkey_hex)
        return {
            "exists": owner.lower() != "0x0000000000000000000000000000000000000000",
            "active": bool(active), "pubkey_match": bytes(pub_hash) == expected,
            "owner": owner, "metadata": metadata,
        }

    # --- RecallRegistry ---
    def publish_recall(self, lot_number: str, level: int, reason: str, document_no: str):
        if self.recalls is None:
            raise RuntimeError("Chưa cấu hình RecallRegistry")
        lot_hash = Web3.keccak(text=lot_number)
        tx_hash, receipt = self._send(self.recalls.functions.publishRecall(lot_hash, int(level), reason, document_no))
        return {"tx_hash": tx_hash, "block_number": receipt.blockNumber}
