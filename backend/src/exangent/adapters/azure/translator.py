"""Small Azure Translator Text v3 boundary for bounded, accepted text."""

from __future__ import annotations

from urllib.parse import urlsplit

import httpx

from exangent import config


class TranslationUnavailable(RuntimeError):
    """Translation was not configured or returned no safe text."""


def _translate_url(endpoint: str) -> str:
    base = endpoint.rstrip("/")
    if base.casefold().endswith("/translate"):
        return base
    parsed = urlsplit(base)
    if (parsed.hostname or "").casefold().endswith(".cognitiveservices.azure.com") and not parsed.path.strip("/"):
        return base + "/translator/text/v3.0/translate"
    return base + "/translate"


class AzureTranslator:
    def __init__(self, *, settings: config.Settings | None = None,
                 client: httpx.Client | None = None):
        self.settings = settings or config.get_settings()
        self.client = client

    def translate(self, text: str, *, source: str, target: str) -> str:
        value = text.strip()
        if not value or len(value) > 1200 or source not in {"en", "zh-Hant"} or target not in {"en", "zh-Hant"}:
            raise ValueError("translation text or language is invalid")
        settings = self.settings
        if not settings.azure_enabled or not settings.azure_translator_endpoint.strip() or not settings.azure_translator_key.strip():
            raise TranslationUnavailable("Azure Translator is unavailable")
        headers = {
            "Ocp-Apim-Subscription-Key": settings.azure_translator_key,
            "Content-Type": "application/json; charset=UTF-8",
        }
        if settings.azure_translator_region.strip():
            headers["Ocp-Apim-Subscription-Region"] = settings.azure_translator_region.strip()
        own_client = self.client is None
        client = self.client or httpx.Client(timeout=12)
        try:
            response = client.post(
                _translate_url(settings.azure_translator_endpoint),
                params={"api-version": "3.0", "from": source, "to": target},
                headers=headers, json=[{"text": value}],
            )
            response.raise_for_status()
            body = response.json()
            translated = body[0]["translations"][0]["text"]
            if not isinstance(translated, str) or not translated.strip() or len(translated) > 2400:
                raise TranslationUnavailable("Azure Translator returned no usable text")
            return translated.strip()
        except (httpx.HTTPError, LookupError, KeyError, TypeError, ValueError) as exc:
            raise TranslationUnavailable("Azure Translator request failed") from exc
        finally:
            if own_client:
                client.close()
