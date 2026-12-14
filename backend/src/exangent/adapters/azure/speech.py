"""Exchange a backend-only Azure Speech resource key for a short-lived token."""

from __future__ import annotations

import re

import httpx

from exangent import config


class SpeechNotConfigured(RuntimeError):
    """Speech is disabled or its resource configuration is unusable."""


class SpeechExchangeFailed(RuntimeError):
    """Azure did not return a usable short-lived token."""


class AzureSpeechTokenIssuer:
    def __init__(self, *, settings: config.Settings | None = None,
                 client: httpx.Client | None = None):
        self.settings = settings or config.get_settings()
        self.client = client

    def issue(self) -> str:
        settings = self.settings
        region = settings.azure_speech_region.strip().lower()
        key = settings.azure_speech_key.strip()
        if not settings.azure_enabled or not key or not re.fullmatch(r"[a-z][a-z0-9]{1,31}", region):
            raise SpeechNotConfigured("Azure Speech is not configured")

        own_client = self.client is None
        client = self.client or httpx.Client(timeout=8)
        try:
            with client.stream(
                "POST",
                f"https://{region}.api.cognitive.microsoft.com/sts/v1.0/issueToken",
                headers={
                    "Ocp-Apim-Subscription-Key": key,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                content=b"",
            ) as response:
                response.raise_for_status()
                token_bytes = bytearray()
                for chunk in response.iter_raw():
                    if len(token_bytes) + len(chunk) > 4096:
                        raise SpeechExchangeFailed("Azure Speech token exchange failed")
                    token_bytes.extend(chunk)
            token = token_bytes.decode("ascii").strip()
            if not token or any(ord(char) < 33 for char in token):
                raise SpeechExchangeFailed("Azure Speech token exchange failed")
            return token
        except (httpx.HTTPError, UnicodeError):
            raise SpeechExchangeFailed("Azure Speech token exchange failed") from None
        finally:
            if own_client:
                client.close()
