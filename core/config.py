"""Cấu hình tập trung cho ThuốcThật (đọc biến môi trường / file .env).

Không bao giờ ghi khoá bí mật hay RPC có API key vào repo. Các script và API
đọc cùng một nguồn cấu hình tại đây; riêng RPC trả cho trình duyệt luôn lấy
từ PUBLIC_RPC_URL và được kiểm tra không chứa API key.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping
from urllib.parse import parse_qsl, urlparse

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOCAL_RPC = "http://127.0.0.1:8545"
DEFAULT_SEPOLIA_PUBLIC_RPC = "https://ethereum-sepolia-rpc.publicnode.com"

_SENSITIVE_QUERY_KEYS = {"apikey", "key", "token", "accesstoken", "secret", "auth"}
_SENSITIVE_PATH_RE = re.compile(r"^/(?:v[23])/[A-Za-z0-9_-]{8,}(?:/|$)")


def _clean(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def read_dotenv(path: Path) -> dict[str, str]:
    """Đọc .env đơn giản (KEY=VALUE, bỏ comment, hỗ trợ nháy đơn/đôi)."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        values[key] = val
    return values


def validate_public_rpc_url(url: str) -> str:
    """Bắt buộc URL RPC công khai không chứa API key/token/mật khẩu."""
    url = (url or "").strip()
    if not url:
        raise ValueError("PUBLIC_RPC_URL không được để trống")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("PUBLIC_RPC_URL phải là URL http/https hợp lệ")
    if parsed.username or parsed.password:
        raise ValueError("PUBLIC_RPC_URL không được chứa user/mật khẩu")
    for key, _ in parse_qsl(parsed.query, keep_blank_values=True):
        normalized = key.lower().replace("-", "").replace("_", "")
        if normalized in _SENSITIVE_QUERY_KEYS:
            raise ValueError(
                "PUBLIC_RPC_URL không được chứa API key/token trong query; "
                "hãy dùng một endpoint công khai không khoá."
            )
    if _SENSITIVE_PATH_RE.match(parsed.path or ""):
        raise ValueError(
            "PUBLIC_RPC_URL không được chứa API key trong đường dẫn; "
            "hãy dùng một endpoint công khai không khoá."
        )
    return url


def _resolve_path(value: str | Path) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else ROOT / path


@dataclass(frozen=True)
class Settings:
    chain_rpc_url: str
    public_rpc_url: str
    chain_private_key: str | None = None
    deployments_file: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    api_key: str | None = None
    event_hash_url: str | None = None
    anchor_interval_s: int = 60
    escalation_minutes: int = 10
    database_url: str | None = None
    web_url: str = "http://127.0.0.1:3000"

    def deployments_path(self, chain_id: int | None = None, path: str | Path | None = None) -> Path:
        if path is not None:
            return _resolve_path(path)
        if self.deployments_file:
            return _resolve_path(self.deployments_file)
        if chain_id is None:
            raise ValueError("Cần chain_id hoặc DEPLOYMENTS_FILE để xác định file deployments")
        return ROOT / "deployments" / f"{int(chain_id)}.json"


def load_settings(
    env: Mapping[str, str] | None = None,
    env_file: str | Path | None = None,
) -> Settings:
    """Đọc cấu hình từ .env rồi đến biến môi trường (biến môi trường thắng)."""
    file_path = _resolve_path(env_file) if env_file is not None else ROOT / ".env"
    values = read_dotenv(file_path)
    values.update(dict(os.environ if env is None else env))

    chain_rpc = _clean(values.get("CHAIN_RPC_URL")) or DEFAULT_LOCAL_RPC
    public_rpc = _clean(values.get("PUBLIC_RPC_URL"))
    if public_rpc is None:
        if "sepolia" in chain_rpc.lower() or "11155111" in chain_rpc:
            public_rpc = DEFAULT_SEPOLIA_PUBLIC_RPC
        else:
            public_rpc = DEFAULT_LOCAL_RPC
    public_rpc = validate_public_rpc_url(public_rpc)

    return Settings(
        chain_rpc_url=chain_rpc,
        public_rpc_url=public_rpc,
        chain_private_key=_clean(values.get("CHAIN_PRIVATE_KEY")),
        deployments_file=_clean(values.get("DEPLOYMENTS_FILE")),
        telegram_bot_token=_clean(values.get("TELEGRAM_BOT_TOKEN")),
        telegram_chat_id=_clean(values.get("TELEGRAM_CHAT_ID")),
        api_key=_clean(values.get("API_KEY")),
        event_hash_url=_clean(values.get("EVENT_HASH_URL")),
        anchor_interval_s=max(1, int(_clean(values.get("ANCHOR_INTERVAL_S")) or 60)),
        escalation_minutes=max(1, int(_clean(values.get("ESCALATION_MINUTES")) or 10)),
        database_url=_clean(values.get("DATABASE_URL")),
        web_url=(_clean(values.get("WEB_URL")) or "http://127.0.0.1:3000").rstrip("/"),
    )


def deployment_path(
    chain_id: int | None = None,
    *,
    path: str | Path | None = None,
    deployments_file: str | Path | None = None,
) -> Path:
    if path is not None:
        return _resolve_path(path)
    if deployments_file is not None:
        return _resolve_path(deployments_file)
    env_override = _clean(os.environ.get("DEPLOYMENTS_FILE"))
    if env_override is None:
        env_override = _clean(read_dotenv(ROOT / ".env").get("DEPLOYMENTS_FILE"))
    if env_override:
        return _resolve_path(env_override)
    if chain_id is None:
        raise ValueError("Cần chain_id hoặc DEPLOYMENTS_FILE để xác định file deployments")
    return ROOT / "deployments" / f"{int(chain_id)}.json"


def save_deployment(
    chain_id: int,
    contracts: dict,
    *,
    network: str | None = None,
    deployed_at: str | None = None,
    path: str | Path | None = None,
    deployments_file: str | Path | None = None,
) -> Path:
    target = deployment_path(chain_id, path=path, deployments_file=deployments_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "chain_id": int(chain_id),
        "network": network,
        "deployed_at": deployed_at or datetime.now(timezone.utc).isoformat(),
        "contracts": contracts,
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def load_deployment(
    chain_id: int | None = None,
    *,
    path: str | Path | None = None,
    deployments_file: str | Path | None = None,
) -> dict:
    target = deployment_path(chain_id, path=path, deployments_file=deployments_file)
    return json.loads(target.read_text(encoding="utf-8"))
