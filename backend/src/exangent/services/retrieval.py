"""Evidence retrieval over session-private PDF rows and approved public pages."""

import hashlib
import math
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

from exangent.adapters.azure.openai_client import AzureEmbeddingProvider
from exangent.adapters.store import Store
from exangent.domain import geography
from exangent.domain.sources import PAGE_TOPIC_CLASSES, SharedOfficialPage

PRIVATE_KIND = "home_pdf"
SHARED_KIND = "host_web"
MAX_RESULTS = 50
PAGE_CHUNK_SIZE = 1200
PAGE_CHUNK_OVERLAP = 150
REGIONAL_TRAVEL_QUERY_MARKERS = (
    "附近國家",
    "鄰近國家",
    "鄰國",
    "周邊國家",
    "neighboring countr",
    "neighbouring countr",
    "nearby countr",
    "bordering countr",
    "adjacent countr",
    "land border",
)


class EmbeddingProvider(Protocol):
    @property
    def model_version(self) -> str: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class RetrievalError(RuntimeError):
    """A safe, typed retrieval failure suitable for the API boundary."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class RetrievalService:
    """Index and rank only evidence authorized for the requested session."""

    def __init__(
        self,
        store: Store,
        embeddings: EmbeddingProvider | None = None,
        *,
        now: Callable[[], datetime] | None = None,
    ):
        self.store = store
        self.embeddings = embeddings or AzureEmbeddingProvider()
        self._now = now or (lambda: datetime.now(UTC))

    def index_private_document_sections(
        self, session_id: str, document_id: str, scope: str,
        school_id: str | None, sections: list,
    ) -> list[dict]:
        """Index page text only inside its explicit home or linked-school scope."""
        documents = self.store.get_documents(session_id)
        document = next((item for item in documents if item["id"] == document_id), None)
        if document is None or scope not in {"home_rules", "school_material"}:
            raise RetrievalError("invalid_document_scope", "Document or scope is invalid.")
        if document["document_type"] != scope:
            raise RetrievalError("invalid_document_scope", "Document role does not match the scope.")
        if scope == "home_rules" and school_id is not None:
            raise RetrievalError("invalid_document_scope", "Home rules cannot be bound to a school.")
        if scope == "school_material":
            if not school_id:
                raise RetrievalError("school_link_required", "School material must be linked first.")
            links = [
                item for item in self.store.get_school_document_links(session_id, school_id)
                if item["document_id"] == document_id
            ]
            if not links:
                raise RetrievalError("school_link_required", "School material must be linked first.")
        else:
            links = []
        records = []
        version = self._embedding_version()
        cached = {
            (item["document_id"], item["page"]): item
            for item in self.store.get_private_document_sections(session_id, scope, school_id, version)
        }
        for section in sections:
            if not section.exact_text.strip() or not 1 <= section.page <= document["page_count"]:
                continue
            if links and not any(
                item["first_page"] <= section.page <= item["last_page"] for item in links
            ):
                continue
            digest = hashlib.sha256(section.exact_text.encode("utf-8")).hexdigest()
            old = cached.get((document_id, section.page))
            if old and old["content_hash"] == digest:
                records.append(old)
                continue
            record = {
                "session_id": session_id, "document_id": document_id,
                "scope": scope, "school_id": school_id or "", "page": section.page,
                "heading": section.heading, "excerpt": section.exact_text,
                "content_hash": digest, "embedding_version": version,
                "vector": self._embed([section.exact_text])[0],
            }
            self.store.save_private_document_section(record)
            records.append(record)
        return records

    def retrieve_private_document_sections(
        self, session_id: str, query: str, scope: str,
        school_id: str | None = None, limit: int = 8,
    ) -> list[dict]:
        if not query.strip() or scope not in {"home_rules", "school_material"}:
            raise RetrievalError("invalid_query", "Query or document scope is invalid.")
        if scope == "school_material" and not school_id:
            raise RetrievalError("school_link_required", "School ID is required.")
        rows = self.store.get_private_document_sections(
            session_id, scope, school_id, self._embedding_version()
        )
        if not rows:
            return []
        vector = self._embed([query])[0]
        ranked = [
            {**row, "score": _cosine_similarity(vector, row["vector"])}
            for row in rows
        ]
        return sorted(
            (row for row in ranked if row["score"] is not None),
            key=lambda row: row["score"], reverse=True,
        )[:limit]

    def index_private_pdf(self, session_id: str, reviewed_row: Mapping[str, Any]) -> dict | None:
        """Index one reviewed table row as a single evidence unit, never split by prose."""
        candidate_id = reviewed_row.get("id")
        if not isinstance(candidate_id, str) or not candidate_id:
            raise RetrievalError("candidate_not_reviewed", "A reviewed candidate ID is required.")
        try:
            candidates = self.store.get_reviewed_candidates(session_id)
        except KeyError as exc:
            raise RetrievalError("session_not_found", "The session does not exist.") from exc
        canonical = next((row for row in candidates if row.get("id") == candidate_id), None)
        if canonical is None:
            raise RetrievalError(
                "candidate_not_reviewed", "Only a reviewed candidate in this session can be indexed."
            )

        excerpt = _exact_candidate_excerpt(canonical)
        if not excerpt:
            return None
        document_id = canonical.get("document_id")
        if not isinstance(document_id, str) or not document_id:
            raise RetrievalError("candidate_not_reviewed", "The reviewed PDF row has no document ID.")

        row_payload = {
            "candidate_id": candidate_id,
            "document_id": document_id,
            "page": canonical.get("source_page"),
            "program_id": str(canonical.get("program_id") or candidate_id),
            "name": str(canonical.get("name") or "合作學校"),
            "program": str(canonical.get("program") or ""),
            "excerpt": excerpt,
            "document_created_at": str(canonical.get("document_created_at") or ""),
        }
        content_hash = _sha256_json(row_payload)
        embedding_version = self._embedding_version()
        cached = self.store.get_private_pdf_vectors(
            session_id, [candidate_id], embedding_version
        )
        if cached and cached[0]["content_hash"] == content_hash:
            return cached[0]

        embedding_text = (
            f"合作學校：{row_payload['name']}\n"
            f"交換方案：{row_payload['program']}\n"
            f"來源表格列：\n{excerpt}"
        )
        vector = self._embed([embedding_text])[0]
        indexed_at = _iso_utc(self._current_time())
        record = {
            "session_id": session_id,
            "candidate_id": candidate_id,
            "document_id": document_id,
            "program_id": row_payload["program_id"],
            "page": row_payload["page"],
            "source_filename": str(canonical.get("source_filename") or ""),
            "title": f"{row_payload['name']}｜{row_payload['program']}".strip("｜"),
            "excerpt": excerpt,
            "content_hash": content_hash,
            "embedding_version": embedding_version,
            "vector": vector,
            "version_at": row_payload["document_created_at"] or indexed_at,
            "indexed_at": indexed_at,
        }
        try:
            self.store.save_private_pdf_vector(record)
        except (KeyError, ValueError) as exc:
            raise RetrievalError("candidate_not_reviewed", str(exc)) from exc
        return record

    def index_shared_page(self, page_version: Mapping[str, Any] | SharedOfficialPage) -> list[dict]:
        """Chunk a public page while retaining exact offsets into its original text."""
        try:
            page = SharedOfficialPage.model_validate(page_version)
        except Exception as exc:
            raise RetrievalError("invalid_shared_page", "The shared page version is invalid.") from exc
        stored_page = self.store.get_shared_official_page(page.id)
        if stored_page is None or stored_page["content_hash"] != page.content_hash:
            raise RetrievalError(
                "invalid_shared_page", "Only a page version already stored in the public cache can be indexed."
            )
        page = SharedOfficialPage.model_validate(stored_page)

        chunks = _page_chunks(page.public_text)
        if not chunks:
            return []
        embedding_version = self._embedding_version()
        cached = self.store.get_shared_page_vectors([page.id], embedding_version)
        cached_by_index = {item["chunk_index"]: item for item in cached}
        missing: list[dict] = []
        for chunk in chunks:
            old = cached_by_index.get(chunk["chunk_index"])
            if old is None or old["content_hash"] != chunk["content_hash"]:
                missing.append(chunk)
        if not missing:
            return cached

        vectors = self._embed([chunk["excerpt"] for chunk in missing])
        indexed_at = _iso_utc(self._current_time())
        records = [
            {
                "page_id": page.id,
                **chunk,
                "embedding_version": embedding_version,
                "vector": vector,
                "indexed_at": indexed_at,
            }
            for chunk, vector in zip(missing, vectors, strict=True)
        ]
        try:
            self.store.save_shared_page_vectors(records)
        except Exception as exc:
            raise RetrievalError("vector_store_unavailable", "Could not save shared page vectors.") from exc
        return self.store.get_shared_page_vectors([page.id], embedding_version)

    def retrieve(
        self,
        session_id: str,
        query: str,
        candidate_id: str | None = None,
        limit: int = 8,
    ) -> list[dict]:
        """Rank current private rows and approved, fresh shared pages for this session."""
        if not isinstance(query, str) or not query.strip():
            raise RetrievalError("invalid_query", "A non-empty retrieval query is required.")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_RESULTS:
            raise RetrievalError("invalid_limit", f"limit must be between 1 and {MAX_RESULTS}.")

        try:
            reviewed = self.store.get_reviewed_candidates(session_id)
        except KeyError as exc:
            raise RetrievalError("session_not_found", "The session does not exist.") from exc
        if candidate_id is not None:
            reviewed = [row for row in reviewed if row.get("id") == candidate_id]
            if not reviewed:
                raise RetrievalError(
                    "candidate_not_reviewed", "The candidate is not reviewed in this session."
                )

        if _is_regional_travel_query(query):
            return self._geography_evidence(reviewed, limit)

        candidate_ids = [str(row["id"]) for row in reviewed]
        for row in reviewed:
            self.index_private_pdf(session_id, row)

        page_candidates: dict[str, set[str]] = {}
        page_payloads: dict[str, dict] = {}
        for row in reviewed:
            current_candidate_id = str(row["id"])
            for topic in PAGE_TOPIC_CLASSES:
                page = self.store.get_usable_page(
                    session_id,
                    current_candidate_id,
                    topic,
                    self._current_time(),
                )
                if page is None:
                    continue
                page_id = str(page["id"])
                page_candidates.setdefault(page_id, set()).add(current_candidate_id)
                page_payloads[page_id] = page
        for page in page_payloads.values():
            self.index_shared_page(page)

        embedding_version = self._embedding_version()
        evidence = self.store.get_private_pdf_vectors(
            session_id, candidate_ids, embedding_version
        )
        if page_candidates:
            evidence.extend(
                self.store.get_shared_page_vectors(list(page_candidates), embedding_version)
            )
        if not evidence:
            return []

        query_vector = self._embed([query.strip()])[0]
        retrieved_at = _iso_utc(self._current_time())
        ranked: list[dict] = []
        for item in evidence:
            score = _cosine_similarity(query_vector, item["vector"])
            if score is None:
                continue
            if "candidate_id" in item:
                result = {
                    "evidence_id": _private_evidence_id(item),
                    "kind": PRIVATE_KIND,
                    "title": item["title"],
                    "excerpt": item["excerpt"],
                    "candidate_id": item["candidate_id"],
                    "document_id": item["document_id"],
                    "program_id": item["program_id"],
                    "page": item["page"],
                    "url": None,
                    "retrieved_at": retrieved_at,
                    "version_at": item["version_at"],
                    "score": score,
                }
            else:
                associated_candidates = sorted(page_candidates.get(item["page_id"], set()))
                if not associated_candidates:
                    continue
                page = page_payloads[item["page_id"]]
                result = {
                    "evidence_id": _shared_evidence_id(item),
                    "kind": SHARED_KIND,
                    "title": page["school_name"],
                    "excerpt": item["excerpt"],
                    "candidate_id": associated_candidates[0],
                    "candidate_ids": associated_candidates,
                    "document_id": None,
                    "program_id": None,
                    "page": None,
                    "url": item["canonical_url"],
                    "start_char": item["start_char"],
                    "end_char": item["end_char"],
                    "retrieved_at": retrieved_at,
                    "version_at": page["fetched_at"],
                    "score": score,
                }
            ranked.append(result)
        ranked.sort(key=lambda item: (-item["score"], item["evidence_id"]))
        return ranked[:limit]

    def _geography_evidence(self, candidates: list[dict], limit: int) -> list[dict]:
        evidence = []
        for candidate in candidates[:limit]:
            candidate_id = candidate.get("id")
            country_input = candidate.get("country")
            if not isinstance(candidate_id, str) or not isinstance(country_input, str):
                continue
            country_code = geography.resolve_country_code(country_input)
            if country_code is None:
                continue
            signal = geography.neighboring_countries(country_code)
            if signal.status != "known":
                continue

            candidate_name = str(candidate.get("name") or "合作學校")
            country_label = signal.country_name or country_input
            adjacent = "、".join(
                f"{name} ({code})"
                for name, code in zip(
                    signal.adjacent_country_names,
                    signal.adjacent_country_codes,
                    strict=True,
                )
            )
            neighbor_text = (
                f"{adjacent}。"
                if adjacent
                else "資料集未記錄可確認的陸地鄰接國家。"
            )
            excerpt = (
                f"候選方案「{candidate_name}」（候選 ID {candidate_id}）的已核對目的地是 "
                f"{country_label} ({country_code})。依 {signal.dataset_name} "
                f"{signal.dataset_version}，該國的陸地相鄰國家為：{neighbor_text}"
                "這是以國家全域幾何彙整的粗略陸地鄰接代理，可能包含海外領地，不代表校區所在地或距離；"
                "它只表示邊界資料相接，不代表實際可抵達、存在交通路線、"
                "可取得簽證或旅費可負擔。"
            )
            identity = f"{candidate_id}:{country_code}:{signal.dataset_version}:{signal.source_sha256}"
            evidence.append(
                {
                    "evidence_id": "geo:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24],
                    "kind": "geo_reference",
                    "title": f"{candidate_name}｜鄰國地理參考",
                    "excerpt": excerpt,
                    "candidate_id": candidate_id,
                    "candidate_ids": [candidate_id],
                    "document_id": candidate.get("document_id"),
                    "program_id": str(candidate.get("program_id") or candidate_id),
                    "page": candidate.get("source_page"),
                    "url": signal.source_url,
                    "retrieved_at": _iso_utc(self._current_time()),
                    "version_at": signal.dataset_version,
                    "dataset_name": signal.dataset_name,
                    "dataset_version": signal.dataset_version,
                    "source_archive_url": signal.source_archive_url,
                    "source_sha256": signal.source_sha256,
                    "approximation_label": "rough_land_adjacency_proxy",
                    "interpretation_scope": "informational_only_not_eligibility",
                }
            )
        return evidence

    def _embedding_version(self) -> str:
        try:
            version = self.embeddings.model_version
        except Exception as exc:
            raise RetrievalError("embedding_unavailable", "Embedding model is unavailable.") from exc
        if not isinstance(version, str) or not version.strip():
            raise RetrievalError("embedding_unavailable", "Embedding model has no version identifier.")
        return version

    def _embed(self, texts: list[str]) -> list[list[float]]:
        try:
            vectors = self.embeddings.embed(texts)
        except Exception as exc:
            raise RetrievalError("embedding_unavailable", "Could not create evidence embeddings.") from exc
        if len(vectors) != len(texts):
            raise RetrievalError("embedding_unavailable", "Embedding service returned an incomplete batch.")
        normalized: list[list[float]] = []
        dimensions: int | None = None
        for vector in vectors:
            try:
                values = [float(value) for value in vector]
            except (TypeError, ValueError) as exc:
                raise RetrievalError("embedding_unavailable", "Embedding service returned an invalid vector.") from exc
            if not values or any(not math.isfinite(value) for value in values):
                raise RetrievalError("embedding_unavailable", "Embedding service returned an invalid vector.")
            if dimensions is None:
                dimensions = len(values)
            elif len(values) != dimensions:
                raise RetrievalError("embedding_unavailable", "Embedding dimensions do not match.")
            normalized.append(values)
        return normalized

    def _current_time(self) -> datetime:
        value = self._now()
        if value.tzinfo is None or value.utcoffset() is None:
            raise RetrievalError("invalid_clock", "Retrieval clock must return a timezone-aware datetime.")
        return value.astimezone(UTC)


def _exact_candidate_excerpt(candidate: Mapping[str, Any]) -> str:
    raw_cells = candidate.get("raw_cells")
    if isinstance(raw_cells, Mapping):
        cells = [
            f"{str(header).strip()}: {value}"
            for header, value in raw_cells.items()
            if isinstance(value, str) and value.strip()
        ]
        if cells:
            return "\n".join(cells)
    source_cells = candidate.get("source_cells")
    if isinstance(source_cells, list):
        cells = []
        for cell in source_cells:
            if not isinstance(cell, Mapping):
                continue
            value = cell.get("content")
            if isinstance(value, str) and value.strip():
                cells.append(f"{str(cell.get('header') or '欄位').strip()}: {value}")
        if cells:
            return "\n".join(cells)
    return ""


def _is_regional_travel_query(query: str) -> bool:
    folded = " ".join(query.casefold().split())
    return any(marker in folded for marker in REGIONAL_TRAVEL_QUERY_MARKERS)


def _page_chunks(text: str) -> list[dict]:
    chunks = []
    start = 0
    index = 0
    while start < len(text):
        end = min(start + PAGE_CHUNK_SIZE, len(text))
        excerpt = text[start:end]
        if excerpt.strip():
            chunks.append(
                {
                    "chunk_index": index,
                    "start_char": start,
                    "end_char": end,
                    "excerpt": excerpt,
                    "content_hash": hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
                }
            )
        index += 1
        if end == len(text):
            break
        start = end - PAGE_CHUNK_OVERLAP
    return chunks


def _sha256_json(value: dict) -> str:
    import json

    body = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _iso_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _cosine_similarity(left: list[float], right: list[float]) -> float | None:
    if len(left) != len(right) or not left:
        return None
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return None
    return sum(a * b for a, b in zip(left, right, strict=True)) / (left_norm * right_norm)


def _private_evidence_id(item: Mapping[str, Any]) -> str:
    identity = f"{item['document_id']}:{item['candidate_id']}:{item['content_hash']}"
    return "pdf:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]


def _shared_evidence_id(item: Mapping[str, Any]) -> str:
    identity = f"{item['page_id']}:{item['chunk_index']}:{item['content_hash']}"
    return "web:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
