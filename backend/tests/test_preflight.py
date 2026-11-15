from exangent.config import Settings
from exangent.services.azure_preflight import readiness


def empty_settings(**overrides) -> Settings:
    values = {
        "azure_enabled": False,
        "azure_document_intelligence_endpoint": "",
        "azure_document_intelligence_key": "",
        "azure_language_endpoint": "",
        "azure_language_key": "",
        "azure_openai_endpoint": "",
        "azure_openai_key": "",
        "azure_chat_deployment": "",
        "azure_embedding_deployment": "",
        "azure_foundry_project_endpoint": "",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_readiness_names_missing_document_intelligence_settings():
    report = readiness(empty_settings()).to_dict()
    capability = report["capabilities"]["document_intelligence_layout"]

    assert capability["configured"] is False
    assert capability["missing"] == [
        "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT",
        "AZURE_DOCUMENT_INTELLIGENCE_KEY",
    ]


def test_readiness_names_missing_language_settings_for_each_capability():
    report = readiness(empty_settings()).to_dict()
    expected_missing = ["AZURE_LANGUAGE_ENDPOINT", "AZURE_LANGUAGE_KEY"]

    for name in ("language_ner", "language_text_pii", "language_extractive_summary"):
        capability = report["capabilities"][name]
        assert capability["configured"] is False
        assert capability["missing"] == expected_missing


def test_readiness_names_missing_chat_and_deployment_settings():
    report = readiness(empty_settings()).to_dict()
    capability = report["capabilities"]["azure_openai_chat_structured_outputs"]

    assert capability["missing"] == [
        "AZURE_OPENAI_ENDPOINT",
        "AZURE_OPENAI_KEY",
        "AZURE_CHAT_DEPLOYMENT",
    ]


def test_readiness_names_missing_embedding_deployment():
    settings = empty_settings(
        azure_openai_endpoint="https://example.openai.azure.com",
        azure_openai_key="test-openai-key",
    )
    capability = readiness(settings).to_dict()["capabilities"]["azure_openai_embeddings"]

    assert capability["configured"] is False
    assert capability["missing"] == ["AZURE_EMBEDDING_DEPLOYMENT"]


def test_readiness_names_missing_foundry_project_and_search_model():
    capability = readiness(empty_settings()).to_dict()["capabilities"]["foundry_web_search"]

    assert capability["configured"] is False
    assert capability["missing"] == [
        "AZURE_FOUNDRY_PROJECT_ENDPOINT",
        "AZURE_CHAT_DEPLOYMENT",
    ]


def test_readiness_names_missing_foundry_agent_deployment():
    capability = readiness(empty_settings()).to_dict()["capabilities"][
        "foundry_agent_function_calling"
    ]

    assert capability["configured"] is False
    assert capability["missing"] == [
        "AZURE_FOUNDRY_PROJECT_ENDPOINT",
        "AZURE_CHAT_DEPLOYMENT",
    ]


def test_configured_settings_do_not_claim_capabilities_verified():
    settings = empty_settings(
        azure_document_intelligence_endpoint="https://example.documentintelligence.azure.com",
        azure_document_intelligence_key="test-di-key",
        azure_language_endpoint="https://example.cognitiveservices.azure.com",
        azure_language_key="test-language-key",
        azure_openai_endpoint="https://example.openai.azure.com",
        azure_openai_key="test-openai-key",
        azure_chat_deployment="chat-deployment",
        azure_embedding_deployment="embedding-deployment",
        azure_foundry_project_endpoint="https://example.services.ai.azure.com/api/projects/example",
    )
    report = readiness(settings).to_dict()

    assert report["configuration_status"] == "complete"
    assert report["verification_status"] == "not_performed"
    assert all(capability["configured"] for capability in report["capabilities"].values())
    assert all(
        capability["availability"] == "unverified"
        for capability in report["capabilities"].values()
    )
    assert "test-di-key" not in str(report)
    assert "test-language-key" not in str(report)
    assert "test-openai-key" not in str(report)
