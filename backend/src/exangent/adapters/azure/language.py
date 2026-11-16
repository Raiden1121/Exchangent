"""Azure Language PII redaction and named-entity extraction adapter."""

from typing import Any

from exangent import config


class LanguageServiceUnavailable(RuntimeError):
    """Azure Language is not configured or could not safely redact a turn."""


def _settings_error(settings: config.Settings) -> str | None:
    if not settings.azure_enabled:
        return "Azure services are disabled. Set AZURE_ENABLED=true to use Azure Language."
    missing = [
        name
        for name, value in (
            ("AZURE_LANGUAGE_ENDPOINT", settings.azure_language_endpoint),
            ("AZURE_LANGUAGE_KEY", settings.azure_language_key),
        )
        if not value.strip()
    ]
    if missing:
        return "Missing Azure Language settings: " + ", ".join(missing)
    return None


def _create_client(settings: config.Settings) -> Any:
    try:
        from azure.ai.textanalytics import TextAnalyticsClient
        from azure.core.credentials import AzureKeyCredential
    except ImportError as exc:
        raise LanguageServiceUnavailable(
            "Install the backend azure extra to use Azure Language."
        ) from exc
    return TextAnalyticsClient(
        endpoint=settings.azure_language_endpoint,
        credential=AzureKeyCredential(settings.azure_language_key),
    )


_VISIBLE_PII_CATEGORIES = frozenset({
    "Organization", "PersonType", "Age", "Date", "City", "GPE", "Location",
    "State", "ZipCode"
})


def _restore_non_identifying_spans(
    text: str, redacted_text: str, pii_entities: list[Any]
) -> str:
    """Keep study context visible while retaining masks on direct identifiers."""
    if len(text) != len(redacted_text):
        return redacted_text
    pii_spans = []
    for entity in pii_entities:
        start = getattr(entity, "offset", None)
        length = getattr(entity, "length", None)
        if (
            not isinstance(start, int)
            or not isinstance(length, int)
            or start < 0
            or length <= 0
            or start + length > len(text)
            or text[start:start + length] != getattr(entity, "text", None)
        ):
            return redacted_text
        pii_spans.append((start, start + length, getattr(entity, "category", None)))

    result = list(redacted_text)
    for start, end, category in pii_spans:
        if category not in _VISIBLE_PII_CATEGORIES:
            continue
        if any(
            other_category not in _VISIBLE_PII_CATEGORIES
            and start < other_end and other_start < end
            for other_start, other_end, other_category in pii_spans
        ):
            continue
        if redacted_text[start:end] != "*" * (end - start):
            continue
        result[start:end] = text[start:end]
    return "".join(result)


class AzureLanguageAnalyzer:
    """Redact direct identifiers before sending user text to an Agent."""

    def analyze(self, text: str) -> dict[str, Any]:
        settings = config.get_settings()
        error = _settings_error(settings)
        if error:
            raise LanguageServiceUnavailable(error)

        client = _create_client(settings)
        try:
            pii_result = client.recognize_pii_entities(
                [text], language="zh-hant", string_index_type="UnicodeCodePoint",
                disable_service_logs=True,
            )[0]
            if getattr(pii_result, "is_error", False):
                raise LanguageServiceUnavailable(
                    "Azure Language could not redact this answer."
                )
            redacted_text = getattr(pii_result, "redacted_text", None)
            if not isinstance(redacted_text, str):
                raise LanguageServiceUnavailable(
                    "Azure Language returned no redacted answer."
                )
            pii_entities_raw = list(getattr(pii_result, "entities", []))
            redacted_text = _restore_non_identifying_spans(
                text, redacted_text, pii_entities_raw
            )

            entity_result = client.recognize_entities(
                [redacted_text],
                language="zh-hant", string_index_type="UnicodeCodePoint",
                disable_service_logs=True,
            )[0]
            if getattr(entity_result, "is_error", False):
                raise LanguageServiceUnavailable(
                    "Azure Language could not analyze the redacted answer."
                )

            named_entities = list(getattr(entity_result, "entities", []))

            # Only entities useful for preference interpretation leave this adapter.
            # PII entity text is deliberately omitted from the result.
            entities = [
                {
                    "text": entity.text,
                    "category": entity.category,
                    "offset": entity.offset,
                    "length": entity.length,
                }
                for entity in named_entities
                if entity.category in {"Location", "Organization", "Skill"}
                and entity.text in redacted_text
            ]
            pii_entities = [
                {
                    "category": entity.category,
                    "offset": entity.offset,
                    "length": entity.length,
                }
                for entity in pii_entities_raw
            ]
            return {
                "redacted_text": redacted_text,
                "entities": entities,
                "pii_entities": pii_entities,
            }
        except LanguageServiceUnavailable:
            raise
        except Exception as exc:
            raise LanguageServiceUnavailable(
                "Azure Language PII redaction or entity analysis failed."
            ) from exc
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()

    def summarize_public_text(
        self, text: str, *, max_sentences: int = 3
    ) -> list[dict[str, Any]]:
        """Return Azure Language's original sentence spans for display-only summaries."""
        if not text.strip():
            raise LanguageServiceUnavailable("Public page text is empty.")
        if not 1 <= max_sentences <= 5:
            raise ValueError("max_sentences must be between 1 and 5")
        settings = config.get_settings()
        error = _settings_error(settings)
        if error:
            raise LanguageServiceUnavailable(error)

        client = _create_client(settings)
        try:
            poller = client.begin_extract_summary(
                [text],
                max_sentence_count=max_sentences,
                order_by="Offset",
                string_index_type="UnicodeCodePoint",
                disable_service_logs=True,
            )
            documents = list(poller.result())
            if not documents or getattr(documents[0], "is_error", False):
                raise LanguageServiceUnavailable(
                    "Azure Language could not summarize the public page text."
                )
            sentences = []
            for sentence in getattr(documents[0], "sentences", []):
                offset = getattr(sentence, "offset", None)
                length = getattr(sentence, "length", None)
                if (
                    not isinstance(offset, int)
                    or not isinstance(length, int)
                    or offset < 0
                    or length <= 0
                    or offset + length > len(text)
                ):
                    raise LanguageServiceUnavailable(
                        "Azure Language returned invalid summary source offsets."
                    )
                source_text = text[offset : offset + length]
                sentence_text = getattr(sentence, "text", None)
                if not isinstance(sentence_text, str) or source_text.strip() != sentence_text.strip():
                    raise LanguageServiceUnavailable(
                        "Azure Language summary sentence did not match its source span."
                    )
                sentences.append(
                    {
                        "text": source_text,
                        "offset": offset,
                        "length": length,
                        "rank_score": getattr(sentence, "rank_score", None),
                    }
                )
            return sentences[:max_sentences]
        except LanguageServiceUnavailable:
            raise
        except Exception as exc:
            raise LanguageServiceUnavailable(
                "Azure Language extractive summarization failed."
            ) from exc
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()
