from fastapi.testclient import TestClient

from core import chatbot
from core.api import create_app
from tests.test_core import LINK1002, lab_doc
from tests.test_hoan_thien import _core_with_lab


def test_chatbot_metrics_about_200_and_accuracy():
    info = chatbot.metrics()
    assert info["intents"] == 20
    assert info["train_samples"] == 180
    assert info["test_samples"] == 20
    assert info["accuracy"] >= 0.8
    assert chatbot.answer("", core=None)["intent"] == "unknown"


def test_chatbot_api_validation_and_answers_with_verify():
    _, core = _core_with_lab()
    app = create_app(core)
    with TestClient(app) as client:
        assert client.post("/api/chatbot", json={"question": "   "}).status_code == 400
        r = client.post("/api/chatbot", json={"question": "Merkle root dùng để làm gì?"})
        assert r.status_code == 200
        data = r.json()
        assert data["intent"] == "merkle" and "Merkle" in data["answer"]
        assert data["accuracy"] >= 0.8
        r = client.post("/api/chatbot", json={"question": f"Hộp thuốc {LINK1002} có phải hàng thật không?"})
        assert r.status_code == 200
        assert "Kết quả kiểm tra mã" in r.json()["answer"]
        metrics = client.get("/api/chatbot/metrics")
        assert metrics.status_code == 200 and metrics.json()["test_samples"] == 20
