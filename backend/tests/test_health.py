from fastapi.testclient import TestClient

from exangent.api.main import app


def test_health_reports_configuration_without_secret_values():
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["azure"]["enabled"] is False
    assert "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT" in body["azure"]["missing"]
    assert set(body["azure"]) == {"enabled", "missing"}
    assert all(name.startswith("AZURE_") for name in body["azure"]["missing"])
