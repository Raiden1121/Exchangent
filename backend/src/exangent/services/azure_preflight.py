"""Configuration-only Azure readiness; this module never makes service calls."""

from dataclasses import dataclass

from exangent.config import AZURE_SETTING_FIELDS, Settings

SERVICE_SETTINGS = {
    "document_intelligence": (
        "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT",
        "AZURE_DOCUMENT_INTELLIGENCE_KEY",
    ),
    "language": ("AZURE_LANGUAGE_ENDPOINT", "AZURE_LANGUAGE_KEY"),
    "azure_openai": ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_KEY"),
    "foundry_project": ("AZURE_FOUNDRY_PROJECT_ENDPOINT",),
}

CAPABILITY_SETTINGS = {
    "document_intelligence_layout": (
        "document_intelligence",
        SERVICE_SETTINGS["document_intelligence"],
    ),
    "language_ner": ("language", SERVICE_SETTINGS["language"]),
    "language_text_pii": ("language", SERVICE_SETTINGS["language"]),
    "language_extractive_summary": ("language", SERVICE_SETTINGS["language"]),
    "azure_openai_chat_structured_outputs": (
        "azure_openai",
        (*SERVICE_SETTINGS["azure_openai"], "AZURE_CHAT_DEPLOYMENT"),
    ),
    "azure_openai_embeddings": (
        "azure_openai",
        (*SERVICE_SETTINGS["azure_openai"], "AZURE_EMBEDDING_DEPLOYMENT"),
    ),
    "foundry_web_search": (
        "foundry_project",
        (*SERVICE_SETTINGS["foundry_project"], "AZURE_CHAT_DEPLOYMENT"),
    ),
    "foundry_agent_function_calling": (
        "foundry_project",
        (*SERVICE_SETTINGS["foundry_project"], "AZURE_CHAT_DEPLOYMENT"),
    ),
}


@dataclass(frozen=True)
class ServiceReadiness:
    configured: bool
    missing: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {"configured": self.configured, "missing": list(self.missing)}


@dataclass(frozen=True)
class CapabilityReadiness:
    service: str
    configured: bool
    missing: tuple[str, ...]
    availability: str = "unverified"

    def to_dict(self) -> dict[str, object]:
        return {
            "service": self.service,
            "configured": self.configured,
            "missing": list(self.missing),
            "availability": self.availability,
        }


@dataclass(frozen=True)
class ReadinessReport:
    enabled: bool
    configuration_status: str
    missing: tuple[str, ...]
    services: dict[str, ServiceReadiness]
    capabilities: dict[str, CapabilityReadiness]
    verification_status: str = "not_performed"

    def to_dict(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "configuration_status": self.configuration_status,
            "missing": list(self.missing),
            "services": {
                name: service.to_dict() for name, service in self.services.items()
            },
            "capabilities": {
                name: capability.to_dict()
                for name, capability in self.capabilities.items()
            },
            "verification_status": self.verification_status,
        }


def _missing_settings(settings: Settings, names: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        name
        for name in names
        if not getattr(settings, AZURE_SETTING_FIELDS[name]).strip()
    )


def readiness(settings: Settings) -> ReadinessReport:
    """Report configured fields without contacting or probing Azure services."""
    services = {
        name: ServiceReadiness(
            configured=not (missing := _missing_settings(settings, required)),
            missing=missing,
        )
        for name, required in SERVICE_SETTINGS.items()
    }
    capabilities = {}
    for name, (service, required) in CAPABILITY_SETTINGS.items():
        missing = _missing_settings(settings, required)
        capabilities[name] = CapabilityReadiness(
            service=service,
            configured=not missing,
            missing=missing,
        )

    all_missing = tuple(settings.missing_azure_settings())
    return ReadinessReport(
        enabled=settings.azure_enabled,
        configuration_status="complete" if not all_missing else "incomplete",
        missing=all_missing,
        services=services,
        capabilities=capabilities,
    )
