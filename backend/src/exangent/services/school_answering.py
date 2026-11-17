"""Question answering over only the selected school and its sourced facts."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable

from exangent import config
from exangent.adapters.store import Store
from exangent.services.answering import AnsweringError, AnsweringService
from exangent.services.home_document_rules import PageSection
from exangent.services.retrieval import RetrievalError, RetrievalService
from exangent.services.school_detail import SchoolDetailError, SchoolDetailService


class _SchoolScopedRetriever:
    def __init__(self, detail_service: SchoolDetailService,
                 section_retrieval: RetrievalService | None = None):
        self.detail_service = detail_service
        self.section_retrieval = section_retrieval or (
            RetrievalService(detail_service.store) if config.get_settings().azure_enabled else None
        )

    def _rank_private_pages(self, session_id: str, query: str, candidates: list,
                            pages: list[dict]) -> list[dict]:
        lexical = sorted(
            ((score, page) for page in pages
             if (score := _linked_score(query, page["excerpt"])) > 0),
            key=lambda item: item[0], reverse=True,
        )
        if self.section_retrieval is None or not pages:
            return [page for _score, page in lexical[:3]]
        by_key = {(page["document_id"], page["page_number"]): page for page in pages}
        try:
            for candidate in candidates:
                linked_document_ids = {
                    link["document_id"] for link in self.detail_service.store.get_school_document_links(
                        session_id, candidate.id,
                    )
                }
                for document_id in linked_document_ids & {page["document_id"] for page in pages}:
                    sections = [PageSection(page=page["page_number"], heading="",
                                            exact_text=page["excerpt"])
                                for page in pages if page["document_id"] == document_id]
                    self.section_retrieval.index_private_document_sections(
                        session_id, document_id, "school_material", candidate.id, sections,
                    )
            ranked = []
            for candidate in candidates:
                ranked.extend(self.section_retrieval.retrieve_private_document_sections(
                    session_id, query, "school_material", candidate.id, limit=3,
                ))
            selected = []
            seen = set()
            for row in sorted(ranked, key=lambda item: item["score"], reverse=True):
                key = (row["document_id"], row["page"])
                if row["score"] <= 0.15 or key in seen or key not in by_key:
                    continue
                selected.append(by_key[key])
                seen.add(key)
                if len(selected) == 3:
                    break
            if selected:
                return selected
        except RetrievalError:
            pass
        return [page for _score, page in lexical[:3]]

    def retrieve(
        self,
        session_id: str,
        query: str,
        candidate_id: str | None = None,
        limit: int = 8,
    ) -> list[dict]:
        if not candidate_id:
            raise AnsweringError("school_not_selected", "請先從 Step 4 選擇一所學校。", 404)
        try:
            candidates = self.detail_service.selected_candidates(session_id, candidate_id)
            facts = self.detail_service.school_facts(session_id, candidate_id)
        except SchoolDetailError as exc:
            raise AnsweringError("school_not_selected", str(exc), exc.status_code) from exc

        fields = _question_fields(query)
        evidence = []
        private_pages = self.detail_service.linked_material_pages(session_id, candidate_id, candidates)
        for page in self._rank_private_pages(session_id, query, candidates, private_pages):
            evidence.append({
                "evidence_id": "uploaded-school:" + hashlib.sha256(
                    f"{session_id}\0{candidate_id}\0{page['source_id']}\0{page['content_hash']}".encode()
                ).hexdigest()[:24],
                "kind": "school_pdf", "title": page["title"],
                "excerpt": page["excerpt"], "candidate_id": candidates[0].id,
                "candidate_ids": [candidate.id for candidate in candidates],
                "document_id": page["document_id"], "program_id": None,
                "page": page["page_number"], "url": None,
                "version_at": page["observed_at"], "content_hash": page["content_hash"],
                "source_id": page["source_id"],
            })
        for fact in facts:
            if fields is not None and fact.field not in fields:
                continue
            evidence.append(
                {
                    "evidence_id": "school-fact:" + hashlib.sha256(
                        f"{candidate_id}\0{fact.id}\0{fact.content_hash}".encode()
                    ).hexdigest()[:24],
                    "kind": "school_information",
                    "title": fact.source_title,
                    "excerpt": fact.excerpt,
                    "candidate_id": candidates[0].id,
                    "candidate_ids": [candidate.id for candidate in candidates],
                    "document_id": None,
                    "program_id": None,
                    "page": fact.source_page,
                    "url": fact.source_url,
                    "version_at": fact.observed_at.isoformat() if fact.observed_at else fact.document_year,
                    "content_hash": fact.content_hash,
                    "source_id": fact.source_id,
                }
            )

        if fields is None or "programs" in fields:
            for candidate in candidates:
                excerpt = _candidate_excerpt(candidate)
                if not excerpt.strip():
                    continue
                evidence.append(
                    {
                        "evidence_id": "home-row:" + hashlib.sha256(
                            f"{candidate_id}\0{candidate.id}\0{excerpt}".encode()
                        ).hexdigest()[:24],
                        "kind": "home_pdf",
                        "title": f"{candidate.source_filename or '合作學校清單'}（第 {candidate.source_page or '?'} 頁）",
                        "excerpt": excerpt,
                        "candidate_id": candidate.id,
                        "candidate_ids": [candidate.id],
                        "document_id": candidate.document_id,
                        "program_id": candidate.id,
                        "page": candidate.source_page,
                        "url": None,
                        "source_id": f"home-row:{candidate.document_id}:{candidate.source_page or 0}",
                        "version_at": None,
                    }
                )
        return evidence[: min(limit, 8)]


class SchoolAnsweringService:
    def __init__(
        self,
        store: Store,
        detail_service: SchoolDetailService,
        *,
        answer_generator: Callable | object | None = None,
        summary_provider=None,
        section_retrieval: RetrievalService | None = None,
    ):
        self.store = store
        self.retrieval_service = _SchoolScopedRetriever(detail_service, section_retrieval)
        self.answering = AnsweringService(
            store,
            retrieval_service=self.retrieval_service,
            answer_generator=answer_generator,
            summary_provider=summary_provider,
        )

    def answer(self, session_id: str, school_id: str, question: str) -> dict:
        return self.answering.answer(session_id, question, candidate_id=school_id)

    def history(self, session_id: str, school_id: str) -> dict:
        try:
            selection = self.retrieval_service.detail_service.get_selection(session_id)
        except KeyError as exc:
            raise AnsweringError("session_not_found", "本次工作階段已不存在。", 404) from exc
        if school_id not in selection["school_ids"]:
            raise AnsweringError("school_not_selected", "這所學校尚未加入 Step 5 選校清單。", 404)
        try:
            version = self.retrieval_service.detail_service.conversation_version(session_id, school_id)
        except SchoolDetailError as exc:
            raise AnsweringError("school_not_selected", str(exc), exc.status_code) from exc
        return {"school_id": school_id, "data_version": version,
                "messages": self.retrieval_service.detail_service.school_store.list_detail_messages(
                    session_id, school_id, version
                )}

    def message(self, session_id: str, school_id: str, question: str) -> dict:
        scoped = self.history(session_id, school_id)
        previous = next((item["text"] for item in reversed(scoped["messages"])
                         if item["role"] == "user"), None)
        contextual_question = (f"上一題：{previous}\n接續追問：{question}"
                               if previous and len(question.strip()) <= 120 else question)
        result = self.answering.answer(session_id, contextual_question, candidate_id=school_id)
        if self.retrieval_service.detail_service.conversation_version(session_id, school_id) != scoped["data_version"]:
            raise AnsweringError("school_data_updated", "學校資料剛更新，請重新送出問題。", 409)
        messages = self.retrieval_service.detail_service.school_store.append_detail_exchange(
            session_id, school_id, scoped["data_version"], question, result
        )
        return {"school_id": school_id, "data_version": scoped["data_version"],
                "messages": messages}


def _question_fields(query: str) -> set[str] | None:
    value = query.casefold()
    fields = set()
    patterns = {
        "courses": ("課程", "course", "class", "授課", "學分"),
        "programs": ("方案", "交換", "program"),
        "housing": ("住宿", "宿舍", "housing", "dorm", "rent", "租屋"),
        "living_cost": ("生活費", "費用", "預算", "cost", "budget", "tuition", "學費"),
        "transport": ("交通", "接駁", "transport", "bus", "metro", "commute"),
        "student_life": ("社團", "學生生活", "student life", "club", "society", "活動"),
        "overview": ("位置", "地址", "在哪", "城市", "校區", "location", "address", "campus"),
    }
    for field, terms in patterns.items():
        if any(term in value for term in terms):
            fields.add(field)
    return fields or None


def _candidate_excerpt(candidate) -> str:
    cells = [f"{key}: {value}" for key, value in candidate.raw_cells.items()]
    values = [candidate.name, candidate.country, candidate.program, *cells]
    return "；".join(value.strip() for value in values if value and value.strip())


def _linked_score(query: str, excerpt: str) -> int:
    """Small lexical fallback for private PDFs when cloud embeddings are unavailable."""
    def tokens(text: str) -> set[str]:
        words = {word for word in re.findall(r"[a-z]{3,}", text.casefold())
                 if word not in {"the", "and", "for", "with", "from"}}
        for sequence in re.findall(r"[\u3400-\u9fff]{2,}", text):
            words.update(sequence[index:index + 2] for index in range(len(sequence) - 1))
        return words
    return len(tokens(query) & tokens(excerpt))
