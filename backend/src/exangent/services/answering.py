"""Generate answers grounded in session-authorized evidence and checked citations."""

import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from exangent.adapters.azure import openai_client
from exangent.adapters.azure.language import LanguageServiceUnavailable
from exangent.adapters.store import Store
from exangent.services.retrieval import RetrievalError, RetrievalService

ANSWER_LIMIT = 8
INSUFFICIENT_ANSWER = "證據不足：目前核准的文件與學校資料沒有足夠資訊回答這個問題。"
_HAN_CHARACTER = re.compile(r"[\u3400-\u9fff]")
_LATIN_CHARACTER = re.compile(r"[A-Za-z]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_CURRENCY_CODE = re.compile(r"\b(?:CAD|USD|EUR|GBP|TWD|NTD|JPY|CNY|CHF|AUD|NZD)\b", re.IGNORECASE)
_FORBIDDEN_AFFIRMATIVE_CLAIM = re.compile(
    r"符合[^。；，,]{0,12}資格|具備[^。；，,]{0,12}資格|"
    r"保證[^。；，,]{0,8}(?:錄取|入學)|(?:已|將|一定)錄取|"
    r"(?:可|能夠)(?:取得|獲得|申請)[^。；，,]{0,8}簽證|簽證(?:已)?(?:核准|通過)|"
    r"\b(?:eligible for admission|admission guaranteed|visa approved)\b",
    re.IGNORECASE,
)


class AnswerGenerator(Protocol):
    def generate(self, question: str, evidence: list[dict]) -> Any: ...


class PublicEvidenceSummarizer(Protocol):
    def summarize_public_text(self, text: str, *, max_sentences: int = 3) -> list[dict]: ...


class AnsweringError(RuntimeError):
    """Typed answer failures for the API boundary."""

    def __init__(self, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class AnsweringService:
    def __init__(
        self,
        store: Store,
        *,
        retrieval_service: RetrievalService | None = None,
        answer_generator: AnswerGenerator | Callable[[str, list[dict]], Any] | None = None,
        summary_provider: PublicEvidenceSummarizer | None = None,
    ):
        self.store = store
        self.retrieval_service = retrieval_service or RetrievalService(store)
        self.answer_generator = answer_generator or _AzureAnswerGenerator()
        self.summary_provider = summary_provider

    def answer(
        self,
        session_id: str,
        question: str,
        candidate_id: str | None = None,
    ) -> dict:
        if not isinstance(question, str) or not question.strip():
            raise AnsweringError("invalid_question", "請輸入問題。", 422)
        if len(question) > 2000:
            raise AnsweringError("invalid_question", "問題不可超過 2000 個字元。", 422)

        try:
            evidence = self.retrieval_service.retrieve(
                session_id,
                question.strip(),
                candidate_id=candidate_id,
                limit=ANSWER_LIMIT,
            )
        except RetrievalError as exc:
            status_code = {
                "session_not_found": 404,
                "candidate_not_reviewed": 404,
                "invalid_query": 422,
                "invalid_limit": 422,
                "embedding_unavailable": 503,
            }.get(exc.code, 503)
            raise AnsweringError(exc.code, str(exc), status_code) from exc
        if not evidence:
            return _insufficient_result()

        try:
            generated = _generate(self.answer_generator, question.strip(), evidence)
        except openai_client.AzureOpenAIError as exc:
            raise AnsweringError(
                "azure_unavailable",
                "目前無法使用 Azure 回答，請稍後再試。",
                503,
            ) from exc
        except AnsweringError:
            raise
        except Exception as exc:
            raise AnsweringError(
                "azure_unavailable",
                "目前無法使用 Azure 回答，請稍後再試。",
                503,
            ) from exc

        validated, reason = validate_grounded_claims(generated, evidence)
        if validated is None:
            return _insufficient_result(reason or INSUFFICIENT_ANSWER)
        citations = [
            self._citation(evidence_id, index, item)
            for index, (evidence_id, item) in enumerate(validated["selected_evidence"].items(), start=1)
        ]
        return {
            "answer": validated["answer"],
            "citations": citations,
            "insufficient_evidence": False,
        }

    def _citation(self, evidence_id: str, label: int, evidence: dict) -> dict:
        citation = {
            "label": label,
            "evidence_id": evidence_id,
            "source_id": evidence.get("source_id"),
            "kind": evidence["kind"],
            "title": evidence["title"],
            "excerpt": evidence["excerpt"],
            "excerpt_zh_hant": evidence.get("excerpt_zh_hant"),
            "page": evidence.get("page"),
            "url": evidence.get("url"),
            "document_id": evidence.get("document_id"),
            "program_id": evidence.get("program_id"),
            "candidate_id": evidence.get("candidate_id"),
            "candidate_ids": evidence.get("candidate_ids"),
            "start_char": evidence.get("start_char"),
            "end_char": evidence.get("end_char"),
            "retrieved_at": evidence.get("retrieved_at"),
            "version_at": evidence.get("version_at"),
        }
        if evidence.get("kind") == "geo_reference":
            for field in (
                "dataset_name",
                "dataset_version",
                "source_archive_url",
                "source_sha256",
                "approximation_label",
                "interpretation_scope",
            ):
                citation[field] = evidence.get(field)
        if self.summary_provider is not None and evidence.get("kind") == "host_web":
            try:
                summary_sentences = self.summary_provider.summarize_public_text(
                    evidence["excerpt"], max_sentences=3
                )
            except LanguageServiceUnavailable:
                # Extractive summaries are a display aid only; answer citations remain exact.
                summary_sentences = []
            if summary_sentences:
                offset = int(evidence.get("start_char") or 0)
                citation["display_summary"] = {
                    "is_display_aid": True,
                    "sentences": [
                        {
                            "text": item["text"],
                            "start_char": offset + int(item["offset"]),
                            "end_char": offset + int(item["offset"]) + int(item["length"]),
                        }
                        for item in summary_sentences
                    ],
                }
        return citation


class _AzureAnswerGenerator:
    def generate(self, question: str, evidence: list[dict]) -> Any:
        return openai_client.generate_grounded_answer(question, evidence)


def _generate(generator: AnswerGenerator | Callable, question: str, evidence: list[dict]) -> Any:
    generate = getattr(generator, "generate", None)
    if callable(generate):
        return generate(question, evidence)
    if callable(generator):
        return generator(question, evidence)
    raise TypeError("answer generator must be callable or implement generate()")


def _claims_from(generated: Any) -> list[dict]:
    if hasattr(generated, "model_dump"):
        generated = generated.model_dump()
    if not isinstance(generated, Mapping):
        return []
    claims = generated.get("claims")
    if not isinstance(claims, list) or len(claims) > ANSWER_LIMIT:
        return []
    normalized = []
    for claim in claims:
        if not isinstance(claim, Mapping):
            return []
        normalized.append(dict(claim))
    return normalized


def _insufficient_result(message: str = INSUFFICIENT_ANSWER) -> dict:
    return {"answer": message, "citations": [], "insufficient_evidence": True}


def validate_grounded_claims(
    generated: Any, evidence: list[dict]
) -> tuple[dict | None, str | None]:
    """Validate every generated claim against evidence in the caller's bounded scope."""
    claims = _claims_from(generated)
    if not claims:
        return None, None
    evidence_by_id = {
        str(item["evidence_id"]): item
        for item in evidence
        if isinstance(item.get("evidence_id"), str) and item["evidence_id"]
    }
    selected: dict[str, dict] = {}
    rendered_claims: list[str] = []
    for claim in claims:
        text = claim.get("text")
        ids = claim.get("evidence_ids")
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > 1200
            or not isinstance(ids, list)
            or not ids
            or any(not isinstance(evidence_id, str) or evidence_id not in evidence_by_id for evidence_id in ids)
        ):
            return None, "證據不足：產生的回答未能通過引用核對，請重新提問。"
        quote = text.strip()
        cited_text = " ".join(
            str(evidence_by_id[evidence_id].get("excerpt", "")) for evidence_id in ids
        )
        han_count = len(_HAN_CHARACTER.findall(quote))
        latin_count = len(_LATIN_CHARACTER.findall(quote))
        if han_count < 4 or han_count * 5 < latin_count:
            return None, "證據不足：回答未以繁體中文說明，請重新提問。"
        if _FORBIDDEN_AFFIRMATIVE_CLAIM.search(quote):
            return None, "證據不足：回答包含無法由來源確認的資格或結果主張。"
        if any(value not in cited_text for value in _NUMBER.findall(quote)):
            return None, "證據不足：回答中的數字無法在引用來源中核對。"
        if any(code.casefold() not in cited_text.casefold() for code in _CURRENCY_CODE.findall(quote)):
            return None, "證據不足：回答中的幣別無法在引用來源中核對。"
        if any(symbol in quote and symbol not in cited_text for symbol in ("€", "£", "¥", "$", "%")):
            return None, "證據不足：回答中的幣別或比例符號無法在引用來源中核對。"
        labels = []
        for evidence_id in ids:
            if evidence_id not in selected:
                selected[evidence_id] = evidence_by_id[evidence_id]
            labels.append(f"[{list(selected).index(evidence_id) + 1}]")
        rendered_claims.append(f"{quote} {' '.join(labels)}")
    return {"answer": "\n".join(rendered_claims), "selected_evidence": selected}, None
