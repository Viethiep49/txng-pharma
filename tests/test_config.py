import pytest

from core.config import (
    DEFAULT_SEPOLIA_PUBLIC_RPC,
    load_deployment,
    load_settings,
    save_deployment,
    validate_public_rpc_url,
)


def test_load_settings_reads_dotenv_and_env_override(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "# cấu hình thử",
                "CHAIN_RPC_URL=https://server.example/rpc",
                "PUBLIC_RPC_URL=https://public.example/rpc",
                "CHAIN_PRIVATE_KEY=0xabc",
                "DEPLOYMENTS_FILE=deployments/custom.json",
                "TELEGRAM_BOT_TOKEN=token-1",
                "TELEGRAM_CHAT_ID=123",
                "API_KEY=api-key-1",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    settings = load_settings(
        env={"PUBLIC_RPC_URL": "https://override.example/rpc"},
        env_file=env_file,
    )
    assert settings.chain_rpc_url == "https://server.example/rpc"
    assert settings.public_rpc_url == "https://override.example/rpc"
    assert settings.chain_private_key == "0xabc"
    assert settings.deployments_file == "deployments/custom.json"
    assert settings.telegram_bot_token == "token-1"
    assert settings.telegram_chat_id == "123"
    assert settings.api_key == "api-key-1"


def test_sepolia_chain_defaults_to_public_rpc(tmp_path):
    settings = load_settings(
        env={"CHAIN_RPC_URL": "https://eth-sepolia.g.alchemy.com/v2/abcdef1234567890"},
        env_file=tmp_path / "missing.env",
    )
    assert settings.public_rpc_url == DEFAULT_SEPOLIA_PUBLIC_RPC


def test_public_rpc_rejects_api_key_patterns(tmp_path):
    assert validate_public_rpc_url("https://ethereum-sepolia-rpc.publicnode.com") == (
        "https://ethereum-sepolia-rpc.publicnode.com"
    )
    with pytest.raises(ValueError):
        validate_public_rpc_url("https://example.org/rpc?apikey=secret")
    with pytest.raises(ValueError):
        validate_public_rpc_url("https://user:pass@example.org/rpc")
    with pytest.raises(ValueError):
        validate_public_rpc_url("https://eth-sepolia.g.alchemy.com/v2/abcdef1234567890")
    with pytest.raises(ValueError):
        load_settings(
            env={"PUBLIC_RPC_URL": "https://example.org/rpc?token=secret"},
            env_file=tmp_path / "missing.env",
        )


def test_deployment_file_roundtrip(tmp_path):
    path = tmp_path / "deployments" / "11155111.json"
    contracts = {
        "AnchorRegistry": {
            "address": "0x1111111111111111111111111111111111111111",
            "tx_hash": "0x" + "aa" * 32,
            "block": 10,
            "deployed_at": "2026-12-19T00:00:00+00:00",
        },
        "DeviceRegistry": {
            "address": "0x2222222222222222222222222222222222222222",
            "tx_hash": "0x" + "bb" * 32,
            "block": 11,
            "deployed_at": "2026-12-19T00:00:01+00:00",
        },
        "RecallRegistry": {
            "address": "0x3333333333333333333333333333333333333333",
            "tx_hash": "0x" + "cc" * 32,
            "block": 12,
            "deployed_at": "2026-12-19T00:00:02+00:00",
        },
    }
    saved = save_deployment(
        11155111,
        contracts,
        network="sepolia",
        deployed_at="2026-12-19T00:00:03+00:00",
        path=path,
    )
    assert saved == path and path.exists()
    data = load_deployment(path=path)
    assert data["chain_id"] == 11155111
    assert data["network"] == "sepolia"
    assert data["deployed_at"] == "2026-12-19T00:00:03+00:00"
    assert data["contracts"] == contracts
