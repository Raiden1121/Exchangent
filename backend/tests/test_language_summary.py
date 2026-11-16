from types import SimpleNamespace

import pytest

from exangent import config
from exangent.adapters.azure import language


def test_public_page_extractive_summary_preserves_source_offsets(monkeypatch):
    source = "The exchange term begins in September. Tuition is paid by the student."
    start = source.index("Tuition")
    request = {}

    class FakePoller:
        def result(self):
            return [
                SimpleNamespace(
                    is_error=False,
                    sentences=[
                        SimpleNamespace(
                            text="Tuition is paid by the student.",
                            offset=start,
                            length=len("Tuition is paid by the student."),
                            rank_score=0.9,
                        )
                    ],
                )
            ]

    class FakeClient:
        closed = False

        def begin_extract_summary(self, documents, **kwargs):
            request["documents"] = documents
            request["kwargs"] = kwargs
            return FakePoller()

        def close(self):
            self.closed = True

    settings = config.Settings.model_construct(
        azure_enabled=True,
        azure_language_endpoint="https://language.example.test",
        azure_language_key="local-test-key",
    )
    client = FakeClient()
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(language, "_create_client", lambda _settings: client)

    sentences = language.AzureLanguageAnalyzer().summarize_public_text(source)

    sentence = sentences[0]
    assert source[sentence["offset"] : sentence["offset"] + sentence["length"]] == sentence["text"]
    assert request["documents"] == [source]
    assert request["kwargs"]["string_index_type"] == "UnicodeCodePoint"
    assert request["kwargs"]["disable_service_logs"] is True
    assert client.closed


def test_public_page_extractive_summary_rejects_invalid_source_offsets(monkeypatch):
    class FakePoller:
        def result(self):
            return [
                SimpleNamespace(
                    is_error=False,
                    sentences=[SimpleNamespace(text="not in source", offset=999, length=13)],
                )
            ]

    class FakeClient:
        def begin_extract_summary(self, _documents, **_kwargs):
            return FakePoller()

        def close(self):
            return None

    settings = config.Settings.model_construct(
        azure_enabled=True,
        azure_language_endpoint="https://language.example.test",
        azure_language_key="local-test-key",
    )
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    monkeypatch.setattr(language, "_create_client", lambda _settings: FakeClient())

    with pytest.raises(language.LanguageServiceUnavailable, match="invalid summary source offsets"):
        language.AzureLanguageAnalyzer().summarize_public_text("Short source.")
