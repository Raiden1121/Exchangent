"""Question answering over only the selected school and its sourced facts."""

from __future__ import annotations

import hashlib
from collections.abc import Callable

from exangent.adapters.store import Store
from exangent.services.answering import AnsweringError, AnsweringService
from exangent.services.school_detail import SchoolDetailError, SchoolDetailService


class _SchoolScopedRetriever:
    def __init__(self, detail_service: SchoolDetailService):
        self.detail_service = detail_service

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
    ):
        self.store = store
        self.retrieval_service = _SchoolScopedRetriever(detail_service)
        self.answering = AnsweringService(
            store,
            retrieval_service=self.retrieval_service,
            answer_generator=answer_generator,
            summary_provider=summary_provider,
        )

    def answer(self, session_id: str, school_id: str, question: str) -> dict:
        return self.answering.answer(session_id, question, candidate_id=school_id)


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
