from fastapi.testclient import TestClient

from exangent.api.main import app
from exangent.config import Settings


def test_health_reports_configuration_without_secret_values(monkeypatch):
    monkeypatch.setattr("exangent.api.main.get_settings", lambda: Settings.model_construct())
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["process"] == {"status": "ok"}
    assert body["azure"]["enabled"] is False
    assert "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT" in body["azure"]["missing"]
    assert body["azure"]["configuration_status"] == "incomplete"
    assert body["azure"]["verification_status"] == "not_performed"
    assert all(name.startswith("AZURE_") for name in body["azure"]["missing"])


def test_health_never_returns_secret_values(monkeypatch):
    settings = Settings(
        _env_file=None,
        azure_document_intelligence_endpoint="https://private.example.test",
        azure_document_intelligence_key="secret-document-key",
        azure_language_key="secret-language-key",
        azure_openai_key="secret-openai-key",
    )
    monkeypatch.setattr("exangent.api.main.get_settings", lambda: settings)

    response = TestClient(app).get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["process"]["status"] == "ok"
    assert body["azure"]["configuration_status"] == "incomplete"
    for secret in (
        "https://private.example.test",
        "secret-document-key",
        "secret-language-key",
        "secret-openai-key",
    ):
        assert secret not in response.text
