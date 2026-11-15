from types import SimpleNamespace

import pytest

from exangent.adapters.azure import openai_client
from exangent.config import Settings


class _FakeEmbeddingsAPI:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


class _FakeClient:
    def __init__(self, embeddings_api):
        self.embeddings = embeddings_api
        self.closed = False

    def close(self):
        self.closed = True


def _configured_settings() -> Settings:
    return Settings(
        azure_enabled=True,
        azure_openai_endpoint="https://example.openai.azure.com/",
        azure_openai_key="local-test-key",
        azure_embedding_deployment="exchange-embedding",
    )


def test_azure_embeddings_use_deployment_and_restore_input_order(monkeypatch):
    api = _FakeEmbeddingsAPI(
        response=SimpleNamespace(
            data=[
                SimpleNamespace(index=1, embedding=[0.0, 1.0]),
                SimpleNamespace(index=0, embedding=[1.0, 0.0]),
            ]
        )
    )
    client = _FakeClient(api)
    monkeypatch.setattr(openai_client, "_create_client", lambda _settings: client)
    provider = openai_client.AzureEmbeddingProvider(_configured_settings())

    vectors = provider.embed(["first", "second"])

    assert vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert api.calls == [{"model": "exchange-embedding", "input": ["first", "second"]}]
    assert provider.model_version.startswith("azure-openai-embedding:exchange-embedding:")
    assert client.closed


def test_azure_embeddings_return_sanitized_service_errors(monkeypatch):
    api = _FakeEmbeddingsAPI(error=RuntimeError("secret endpoint details"))
    client = _FakeClient(api)
    monkeypatch.setattr(openai_client, "_create_client", lambda _settings: client)
    provider = openai_client.AzureEmbeddingProvider(_configured_settings())

    with pytest.raises(openai_client.AzureOpenAIError, match="embeddings request failed") as error:
        provider.embed(["public text"])

    assert "secret endpoint details" not in str(error.value)
    assert client.closed

