#!/usr/bin/env python3
"""Triển khai 3 hợp đồng lên Anvil cục bộ và đăng ký 3 thiết bị vào DeviceRegistry.

Chạy từ gốc repo:
    .venv/bin/python scripts/deploy.py
    .venv/bin/python scripts/deploy.py --force

- Nếu Anvil chưa chạy, script tự bật Anvil với state `artifacts/chain_state.json`
  và `--block-time 2`, deploy xong thì tắt Anvil để state được ghi xuống đĩa.
- Nếu Anvil đang chạy (ví dụ trong `scripts/run_stack.py`), script dùng luôn Anvil đó.
- Ghi địa chỉ + tx + block + thời điểm vào `deployments/31337.json`, kèm 3 thiết bị
  đã đăng ký. Script không in khoá bí mật.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from web3 import Web3  # noqa: E402

import m1_demo  # noqa: E402
from core.chain import ChainClient  # noqa: E402
from core.config import deployment_path, load_deployment, save_deployment  # noqa: E402
from iot.devices.sim import VirtualDevice  # noqa: E402

ANVIL_KEY = m1_demo.ANVIL_KEY
ANVIL_PORT = m1_demo.ANVIL_PORT
ANVIL_RPC = f"http://127.0.0.1:{ANVIL_PORT}"
ARTIFACTS = ROOT / "artifacts"
STATE_FILE = ARTIFACTS / "chain_state.json"
DEVICES = (
    ("printer-01", "thuocthat-demo-printer-01", json.dumps({"name": "Máy in mã chuyền 2", "location_gln": "8938505000015"}, ensure_ascii=False)),
    ("packing-01", "thuocthat-demo-packing-01", json.dumps({"name": "Trạm đóng thùng chuyền 2", "location_gln": "8938505000015"}, ensure_ascii=False)),
    ("camera-01", "thuocthat-demo-camera-01", json.dumps({"name": "Camera kiểm hộp chuyền 2", "location_gln": "8938505000015"}, ensure_ascii=False)),
)


def find_forge() -> str:
    for cand in (shutil.which("forge"), str(Path.home() / ".foundry/bin/forge")):
        if cand and Path(cand).exists():
            return cand
    raise FileNotFoundError("Không tìm thấy forge. Cài Foundry trước.")


def find_anvil() -> str:
    for cand in (shutil.which("anvil"), str(Path.home() / ".foundry/bin/anvil")):
        if cand and Path(cand).exists():
            return cand
    raise FileNotFoundError("Không tìm thấy anvil. Cài Foundry trước.")


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket() as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def wait_port(port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if port_open(port):
            return True
        time.sleep(0.15)
    return False


def contracts_live(w3: Web3, deployment: dict) -> bool:
    """Các hợp đồng trong file deployment có code thật trên chain hiện tại không."""
    try:
        if int(W3_CHAIN_ID(w3)) != int(deployment.get("chain_id", -1)):
            return False
        contracts = deployment.get("contracts") or {}
        for name in ("AnchorRegistry", "DeviceRegistry", "RecallRegistry"):
            address = contracts[name]["address"]
            code = w3.eth.get_code(Web3.to_checksum_address(address))
            if not code or bytes(code) == b"":
                return False
        return True
    except Exception:
        return False


def W3_CHAIN_ID(w3: Web3) -> int:
    return int(w3.eth.chain_id)


def ensure_devices_registered(chain: ChainClient) -> dict:
    """Đăng ký 3 thiết bị nếu chưa có; kiểm tra lại active + pubkey sau khi đăng ký."""
    out = {}
    for device_id, seed, metadata in DEVICES:
        dev = VirtualDevice(device_id, seed=seed)
        status = chain.device_status(device_id, dev.public_key_hex())
        if status["exists"]:
            if not (status["active"] and status["pubkey_match"]):
                raise RuntimeError(
                    f"Thiết bị {device_id} đã tồn tại nhưng không khớp (active={status['active']}, "
                    f"pubkey_match={status['pubkey_match']}). Hãy chạy reset rồi deploy lại."
                )
            out[device_id] = {
                "already_registered": True, "active": True,
                "pubkey_match": True, "metadata": metadata,
            }
            continue
        reg = chain.register_device(device_id, dev.public_key_hex(), metadata)
        status = chain.device_status(device_id, dev.public_key_hex())
        if not (status["active"] and status["pubkey_match"]):
            raise RuntimeError(f"Đăng ký thiết bị {device_id} không thành công: {status}")
        out[device_id] = {
            **reg, "metadata": metadata, "active": True, "pubkey_match": True,
        }
    return out


def _update_deployment_file(path: Path, devices: dict, device_count: int) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    data["devices"] = devices
    data["device_count"] = int(device_count)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def deploy_and_register(rpc_url: str = ANVIL_RPC, *, forge: str | None = None,
                        force: bool = False, deployments_file: str | Path | None = None) -> dict:
    """Deploy (hoặc dùng lại deployment còn sống) rồi đảm bảo 3 thiết bị đã đăng ký."""
    forge = forge or find_forge()
    w3 = Web3(Web3.HTTPProvider(rpc_url))
    if not w3.is_connected():
        raise RuntimeError("Không kết nối được Anvil.")
    chain_id = int(w3.eth.chain_id)
    if chain_id != 31337:
        raise RuntimeError(f"Anvil cục bộ phải có chainId 31337, RPC trả {chain_id}.")
    target = deployment_path(chain_id, deployments_file=deployments_file)

    if not force and target.exists():
        try:
            data = load_deployment(chain_id, path=target)
        except Exception:
            data = None
        if data and contracts_live(w3, data):
            contracts = data["contracts"]
            chain = ChainClient(
                rpc_url, ANVIL_KEY,
                contracts["AnchorRegistry"]["address"],
                contracts["DeviceRegistry"]["address"],
                contracts["RecallRegistry"]["address"],
            )
            devices = ensure_devices_registered(chain)
            count = int(chain.devices.functions.deviceCount().call())
            _update_deployment_file(target, devices, count)
            return {
                "ok": True, "reused": True, "network": "anvil", "chain_id": chain_id,
                "deployments_file": str(target), "contracts": contracts,
                "devices": devices, "device_count": count,
            }

    dep = m1_demo.deploy_contracts(forge, rpc_url, private_key=ANVIL_KEY, network="anvil")
    path = Path(dep["deployments_file"])
    contracts = load_deployment(dep["chain_id"], path=path)["contracts"]
    chain = ChainClient(
        rpc_url, ANVIL_KEY,
        contracts["AnchorRegistry"]["address"],
        contracts["DeviceRegistry"]["address"],
        contracts["RecallRegistry"]["address"],
    )
    devices = ensure_devices_registered(chain)
    count = int(chain.devices.functions.deviceCount().call())
    _update_deployment_file(path, devices, count)
    return {
        "ok": True, "reused": False, "network": "anvil", "chain_id": chain_id,
        "deployments_file": str(path), "contracts": contracts,
        "devices": devices, "device_count": count,
    }


def deploy_with_ephemeral_anvil(force: bool = False) -> dict:
    """Dùng cho `scripts/deploy.py` khi Anvil chưa chạy: bật, deploy, tắt để dump state."""
    started = False
    proc = None
    if not port_open(ANVIL_PORT):
        ARTIFACTS.mkdir(exist_ok=True)
        anvil = find_anvil()
        proc = subprocess.Popen(
            [anvil, "--port", str(ANVIL_PORT), "--state", str(STATE_FILE),
             "--block-time", "2", "--silent"],
            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
        )
        started = True
        if not wait_port(ANVIL_PORT, timeout=20):
            proc.terminate()
            raise RuntimeError("Anvil không khởi động được")
    try:
        return deploy_and_register(force=force)
    finally:
        if started and proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)


def main() -> int:
    ap = argparse.ArgumentParser(description="Triển khai hợp đồng lên Anvil và đăng ký 3 thiết bị.")
    ap.add_argument("--force", action="store_true", help="deploy mới dù đã có deployment còn sống")
    args = ap.parse_args()
    try:
        summary = deploy_with_ephemeral_anvil(force=args.force)
    except Exception as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
