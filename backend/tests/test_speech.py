"""Azure Speech token exchange and local session boundary."""

import httpx
import pytest
from fastapi.testclient import TestClient

from exangent import config
from exangent.adapters.azure import speech
from exangent.adapters.azure.speech import (
    AzureSpeechTokenIssuer,
    SpeechExchangeFailed,
    SpeechNotConfigured,
)
from exangent.adapters.store import Store
from exangent.api.main import app
from exangent.config import Settings
from exangent.services.speech import SpeechTokenLimiter


def speech_settings(**changes) -> Settings:
    values = {"azure_enabled": True, "azure_speech_key": "private-test-key",
              "azure_speech_region": "eastasia"}
    values.update(changes)
    return Settings(_env_file=None, **values)


def test_speech_issuer_exchanges_key_at_regional_sts_endpoint():
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, stream=httpx.ByteStream(b"short-lived-token"))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        token = AzureSpeechTokenIssuer(settings=speech_settings(), client=client).issue()

    assert token == "short-lived-token"
    assert len(requests) == 1
    assert str(requests[0].url) == "https://eastasia.api.cognitive.microsoft.com/sts/v1.0/issueToken"
    assert requests[0].method == "POST"
    assert requests[0].headers["Ocp-Apim-Subscription-Key"] == "private-test-key"
    assert requests[0].content == b""


@pytest.mark.parametrize("changes", [
    {"azure_enabled": False},
    {"azure_speech_key": ""},
    {"azure_speech_region": ""},
    {"azure_speech_region": "eastasia/../../secret"},
])
def test_speech_issuer_refuses_unconfigured_or_invalid_region_before_network(changes):
    with (httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request"))) as client,
          pytest.raises(SpeechNotConfigured)):
        AzureSpeechTokenIssuer(settings=speech_settings(**changes), client=client).issue()


@pytest.mark.parametrize("response", [
    httpx.Response(401, stream=httpx.ByteStream(b"private-test-key was rejected")),
    httpx.Response(200, stream=httpx.ByteStream(b"")),
    httpx.Response(200, stream=httpx.ByteStream(b"x" * 8192)),
])
def test_speech_issuer_rejects_bad_upstream_responses_without_leaking_credentials(response):
    with (httpx.Client(transport=httpx.MockTransport(lambda _: response)) as client,
          pytest.raises(SpeechExchangeFailed) as caught):
        AzureSpeechTokenIssuer(settings=speech_settings(), client=client).issue()
    assert "private-test-key" not in str(caught.value)
    assert "x" * 100 not in str(caught.value)


def test_speech_issuer_turns_timeout_into_safe_failure():
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    with (httpx.Client(transport=httpx.MockTransport(timeout)) as client,
          pytest.raises(SpeechExchangeFailed)):
        AzureSpeechTokenIssuer(settings=speech_settings(), client=client).issue()


def test_speech_issuer_stops_reading_an_oversized_stream():
    class OversizedStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"x" * 4097
            raise AssertionError("oversized response must not be read further")

    with (httpx.Client(transport=httpx.MockTransport(
        lambda _: httpx.Response(200, stream=OversizedStream()))) as client,
          pytest.raises(SpeechExchangeFailed)):
        AzureSpeechTokenIssuer(settings=speech_settings(), client=client).issue()


def test_speech_limiter_bounds_session_and_global_issuance_with_window_reset():
    now = [100.0]
    limiter = SpeechTokenLimiter(clock=lambda: now[0])
    assert all(limiter.allow("first") for _ in range(12))
    assert limiter.allow("first") is False
    assert all(limiter.allow(f"other-{n}") for n in range(48))
    assert limiter.allow("overflow") is False
    now[0] += 301
    assert limiter.allow("first") is True


@pytest.fixture
def speech_client(tmp_path, monkeypatch):
    store = Store(tmp_path / "speech.sqlite", tmp_path / "uploads")
    previous = {
        name: getattr(app.state, name, None)
        for name in ("store", "speech_token_issuer", "speech_token_limiter")
    }
    app.state.store = store
    monkeypatch.setattr(config, "get_settings", lambda: speech_settings())

    class Issuer:
        def issue(self) -> str:
            return "route-token"

    class Limiter:
        def allow(self, session_id: str) -> bool:
            return True

    app.state.speech_token_issuer = Issuer()
    app.state.speech_token_limiter = Limiter()
    try:
        with TestClient(app) as client:
            yield client, store
    finally:
        for name, value in previous.items():
            if value is None:
                delattr(app.state, name)
            else:
                setattr(app.state, name, value)


def test_speech_token_route_requires_existing_session(speech_client):
    client, _ = speech_client
    response = client.post("/api/sessions/not-a-session/speech/token")
    assert response.status_code == 404


def test_speech_token_route_rejects_expired_session(speech_client):
    client, store = speech_client
    session_id = store.create_session()
    with store._db() as db:
        db.execute("UPDATE sessions SET created_at=datetime('now', '-25 hours') WHERE id=?", (session_id,))
    response = client.post(f"/api/sessions/{session_id}/speech/token")
    assert response.status_code == 404


def test_speech_token_route_returns_short_lived_token_without_caching(speech_client):
    client, store = speech_client
    session_id = store.create_session()
    response = client.post(f"/api/sessions/{session_id}/speech/token")
    assert response.status_code == 200
    assert response.json() == {"token": "route-token", "region": "eastasia", "expires_in": 600}
    assert response.headers["Cache-Control"] == "no-store"
    assert "private-test-key" not in response.text


@pytest.mark.parametrize("error,status", [
    ("SpeechNotConfigured", 503),
    ("SpeechExchangeFailed", 502),
])
def test_speech_token_route_maps_safe_service_errors(speech_client, error, status):
    client, store = speech_client
    session_id = store.create_session()

    class BrokenIssuer:
        def issue(self) -> str:
            raise getattr(speech, error)("private-test-key")

    app.state.speech_token_issuer = BrokenIssuer()
    response = client.post(f"/api/sessions/{session_id}/speech/token")
    assert response.status_code == status
    assert "private-test-key" not in response.text


def test_speech_token_route_limits_issuance(speech_client):
    client, store = speech_client
    session_id = store.create_session()

    class DenyingLimiter:
        def allow(self, session_id: str) -> bool:
            return False

    app.state.speech_token_limiter = DenyingLimiter()
    response = client.post(f"/api/sessions/{session_id}/speech/token")
    assert response.status_code == 429
