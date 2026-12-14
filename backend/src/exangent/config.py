from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]

AZURE_SETTING_FIELDS = {
    "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT": "azure_document_intelligence_endpoint",
    "AZURE_DOCUMENT_INTELLIGENCE_KEY": "azure_document_intelligence_key",
    "AZURE_LANGUAGE_ENDPOINT": "azure_language_endpoint",
    "AZURE_LANGUAGE_KEY": "azure_language_key",
    "AZURE_OPENAI_ENDPOINT": "azure_openai_endpoint",
    "AZURE_OPENAI_KEY": "azure_openai_key",
    "AZURE_CHAT_DEPLOYMENT": "azure_chat_deployment",
    "AZURE_EMBEDDING_DEPLOYMENT": "azure_embedding_deployment",
    "AZURE_FOUNDRY_PROJECT_ENDPOINT": "azure_foundry_project_endpoint",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    azure_enabled: bool = False
    azure_document_intelligence_endpoint: str = ""
    azure_document_intelligence_key: str = ""
    azure_language_endpoint: str = ""
    azure_language_key: str = ""
    azure_translator_endpoint: str = ""
    azure_translator_key: str = ""
    azure_translator_region: str = ""
    azure_speech_key: str = ""
    azure_speech_region: str = ""
    azure_openai_endpoint: str = ""
    azure_openai_key: str = ""
    azure_chat_deployment: str = ""
    azure_foundry_chat_model: str = ""
    azure_embedding_deployment: str = ""
    azure_foundry_project_endpoint: str = ""

    def missing_azure_settings(self) -> list[str]:
        return [
            name
            for name, field in AZURE_SETTING_FIELDS.items()
            if not getattr(self, field).strip()
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()
