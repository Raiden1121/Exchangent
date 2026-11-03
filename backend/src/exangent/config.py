from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    azure_enabled: bool = False
    azure_document_intelligence_endpoint: str = ""
    azure_document_intelligence_key: str = ""
    azure_language_endpoint: str = ""
    azure_language_key: str = ""
    azure_openai_endpoint: str = ""
    azure_openai_key: str = ""
    azure_chat_deployment: str = ""
    azure_embedding_deployment: str = ""
    azure_foundry_project_endpoint: str = ""

    def missing_azure_settings(self) -> list[str]:
        names = (
            "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT",
            "AZURE_DOCUMENT_INTELLIGENCE_KEY",
            "AZURE_LANGUAGE_ENDPOINT",
            "AZURE_LANGUAGE_KEY",
            "AZURE_OPENAI_ENDPOINT",
            "AZURE_OPENAI_KEY",
            "AZURE_CHAT_DEPLOYMENT",
            "AZURE_EMBEDDING_DEPLOYMENT",
            "AZURE_FOUNDRY_PROJECT_ENDPOINT",
        )
        return [name for name in names if not getattr(self, name.lower())]


@lru_cache
def get_settings() -> Settings:
    return Settings()
