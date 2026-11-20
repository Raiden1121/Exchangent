import hashlib
import json
import re
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from exangent.domain.document_scope import (
    is_candidate_row_requirement,
    is_school_catalog,
)
from exangent.domain.source_trust import classify_candidate_link, is_usable_host_url
from exangent.domain.sources import (
    PAGE_TOPIC_CLASSES,
    PageTopic,
    SessionCandidateSource,
    SharedOfficialPage,
    SourceProvenance,
    canonicalize_https_url,
)

SESSION_TTL_HOURS = 24


class DocumentQuotaError(Exception):
    def __init__(self, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class AdvisorConcurrencyError(Exception):
    pass


class ResearchJobConflict(Exception):
    def __init__(self, job_id: str, status: str):
        super().__init__(f"research job {job_id} is already {status}")
        self.job_id = job_id
        self.status = status


class Store:
    def __init__(self, db_path: Path, upload_dir: Path):
        self.db_path = Path(db_path)
        self.upload_dir = Path(upload_dir)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY, session_id TEXT NOT NULL, filename TEXT NOT NULL,
                    sha256 TEXT NOT NULL, path TEXT NOT NULL,
                    page_count INTEGER NOT NULL DEFAULT 0,
                    analysis_status TEXT NOT NULL DEFAULT 'awaiting_analysis',
                    review_issues TEXT NOT NULL DEFAULT '[]',
                    extracted_text TEXT NOT NULL DEFAULT '',
                    home_requirements TEXT NOT NULL DEFAULT '[]',
                    rule_drafting_status TEXT NOT NULL DEFAULT 'not_configured',
                    review_revision INTEGER NOT NULL DEFAULT 0,
                    document_type TEXT NOT NULL DEFAULT 'other',
                    classification_reason TEXT NOT NULL DEFAULT '',
                    table_roles TEXT NOT NULL DEFAULT '[]',
                    layout_snapshot TEXT NOT NULL DEFAULT '{}',
                    last_reprocess_key TEXT NOT NULL DEFAULT '',
                    last_reprocess_result TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(session_id, sha256),
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS profiles (
                    session_id TEXT PRIMARY KEY, data TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS candidates (
                    id TEXT PRIMARY KEY, session_id TEXT NOT NULL, document_id TEXT NOT NULL,
                    data TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE,
                    FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS document_school_links (
                    session_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    school_id TEXT NOT NULL,
                    first_page INTEGER NOT NULL,
                    last_page INTEGER NOT NULL,
                    PRIMARY KEY(session_id, document_id, school_id, first_page, last_page),
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE,
                    FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE,
                    FOREIGN KEY(school_id) REFERENCES candidates(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS private_document_sections (
                    session_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    scope TEXT NOT NULL CHECK(scope IN ('home_rules','school_material')),
                    school_id TEXT NOT NULL DEFAULT '',
                    page INTEGER NOT NULL,
                    heading TEXT NOT NULL,
                    excerpt TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    embedding_version TEXT NOT NULL,
                    vector TEXT NOT NULL,
                    PRIMARY KEY(session_id,document_id,scope,school_id,page,embedding_version),
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE,
                    FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS shared_official_pages (
                    id TEXT PRIMARY KEY,
                    school_id TEXT NOT NULL,
                    school_name TEXT NOT NULL,
                    canonical_url TEXT NOT NULL,
                    topic_class TEXT NOT NULL CHECK(topic_class IN ('general','condition','quota','deadline')),
                    content_hash TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    public_text TEXT NOT NULL,
                    embedding_version TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    UNIQUE(school_id, canonical_url, topic_class, content_hash, embedding_version)
                );
                CREATE INDEX IF NOT EXISTS idx_shared_official_pages_identity
                    ON shared_official_pages(school_id, canonical_url, topic_class, fetched_at);
                CREATE TABLE IF NOT EXISTS session_candidate_sources (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    page_id TEXT NOT NULL,
                    approval_status TEXT NOT NULL CHECK(approval_status IN ('pending','approved','rejected')),
                    provenance TEXT CHECK(provenance IN ('reviewed_pdf_url','session_user_confirmation')),
                    authorized_at TEXT,
                    updated_at TEXT NOT NULL,
                    UNIQUE(session_id, candidate_id, page_id),
                    CHECK((approval_status='approved' AND provenance IS NOT NULL) OR
                          (approval_status!='approved' AND provenance IS NULL)),
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE,
                    FOREIGN KEY(candidate_id) REFERENCES candidates(id) ON DELETE CASCADE,
                    FOREIGN KEY(page_id) REFERENCES shared_official_pages(id) ON DELETE RESTRICT
                );
                CREATE INDEX IF NOT EXISTS idx_session_candidate_sources_lookup
                    ON session_candidate_sources(session_id, candidate_id, approval_status);
                CREATE TABLE IF NOT EXISTS private_pdf_vectors (
                    session_id TEXT NOT NULL,
                    candidate_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    program_id TEXT NOT NULL,
                    page INTEGER,
                    source_filename TEXT NOT NULL,
                    title TEXT NOT NULL,
                    excerpt TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    embedding_version TEXT NOT NULL,
                    vector TEXT NOT NULL,
                    version_at TEXT NOT NULL,
                    indexed_at TEXT NOT NULL,
                    PRIMARY KEY(session_id, candidate_id, embedding_version),
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE,
                    FOREIGN KEY(candidate_id) REFERENCES candidates(id) ON DELETE CASCADE,
                    FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_private_pdf_vectors_session
                    ON private_pdf_vectors(session_id, candidate_id, embedding_version);
                CREATE TABLE IF NOT EXISTS shared_page_vectors (
                    page_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    start_char INTEGER NOT NULL,
                    end_char INTEGER NOT NULL,
                    excerpt TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    embedding_version TEXT NOT NULL,
                    vector TEXT NOT NULL,
                    indexed_at TEXT NOT NULL,
                    PRIMARY KEY(page_id, chunk_index, embedding_version),
                    FOREIGN KEY(page_id) REFERENCES shared_official_pages(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_shared_page_vectors_page
                    ON shared_page_vectors(page_id, embedding_version);
                CREATE TABLE IF NOT EXISTS advisor_states (
                    session_id TEXT PRIMARY KEY, data TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS advisor_turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    question TEXT NOT NULL,
                    raw_text TEXT,
                    redacted_text TEXT,
                    skipped INTEGER NOT NULL DEFAULT 0,
                    field TEXT NOT NULL,
                    next_question TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(session_id, sequence),
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS pending_advisor_turns (
                    session_id TEXT PRIMARY KEY,
                    question TEXT NOT NULL,
                    field TEXT NOT NULL,
                    raw_text TEXT,
                    redacted_text TEXT,
                    skipped INTEGER NOT NULL DEFAULT 0,
                    revise_field TEXT,
                    expected_turn_count INTEGER NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS research_jobs (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    summary_revision INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    progress INTEGER NOT NULL DEFAULT 0,
                    data TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_research_jobs_session
                    ON research_jobs(session_id, created_at);
                """
            )
            document_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(documents)").fetchall()
            }
            if "page_count" not in document_columns:
                db.execute(
                    "ALTER TABLE documents ADD COLUMN page_count INTEGER NOT NULL DEFAULT 0"
                )
            if "analysis_status" not in document_columns:
                db.execute(
                    "ALTER TABLE documents ADD COLUMN analysis_status TEXT NOT NULL "
                    "DEFAULT 'awaiting_analysis'"
                )
            if "review_issues" not in document_columns:
                db.execute(
                    "ALTER TABLE documents ADD COLUMN review_issues TEXT NOT NULL DEFAULT '[]'"
                )
            if "extracted_text" not in document_columns:
                db.execute(
                    "ALTER TABLE documents ADD COLUMN extracted_text TEXT NOT NULL DEFAULT ''"
                )
            if "home_requirements" not in document_columns:
                db.execute(
                    "ALTER TABLE documents ADD COLUMN home_requirements TEXT NOT NULL DEFAULT '[]'"
                )
            if "rule_drafting_status" not in document_columns:
                db.execute(
                    "ALTER TABLE documents ADD COLUMN rule_drafting_status TEXT NOT NULL "
                    "DEFAULT 'not_configured'"
                )
            if "review_revision" not in document_columns:
                db.execute(
                    "ALTER TABLE documents ADD COLUMN review_revision INTEGER NOT NULL DEFAULT 0"
                )
            for column, definition in (
                ("document_type", "TEXT NOT NULL DEFAULT 'other'"),
                ("classification_reason", "TEXT NOT NULL DEFAULT ''"),
                ("table_roles", "TEXT NOT NULL DEFAULT '[]'"),
                ("layout_snapshot", "TEXT NOT NULL DEFAULT '{}'"),
                ("last_reprocess_key", "TEXT NOT NULL DEFAULT ''"),
                ("last_reprocess_result", "TEXT NOT NULL DEFAULT '{}'"),
            ):
                if column not in document_columns:
                    db.execute(f"ALTER TABLE documents ADD COLUMN {column} {definition}")
            # Restore roles for documents created before role metadata existed.
            # Ambiguous documents stay in manual review rather than becoming a catalog.
            legacy_documents = db.execute(
                "SELECT id,filename,extracted_text,home_requirements FROM documents "
                "WHERE document_type='other' AND classification_reason=''"
            ).fetchall()
            for document in legacy_documents:
                rows = [json.loads(row[0]) for row in db.execute(
                    "SELECT data FROM candidates WHERE document_id=?", (document["id"],)
                ).fetchall()]
                role = None
                if is_school_catalog(rows, filename=document["filename"],
                                     extracted_text=document["extracted_text"]):
                    role = "school_catalog"
                elif (json.loads(document["home_requirements"] or "[]")
                      or re.search(r"notice|簡章|甄選", document["filename"], re.IGNORECASE)):
                    role = "home_rules"
                if role:
                    db.execute("UPDATE documents SET document_type=?,classification_reason=? WHERE id=?",
                               (role, "由既有文件資料推定；可手動修正", document["id"]))
            source_columns = {
                row["name"]
                for row in db.execute(
                    "PRAGMA table_info(session_candidate_sources)"
                ).fetchall()
            }
            if "authorized_at" not in source_columns:
                db.execute(
                    "ALTER TABLE session_candidate_sources ADD COLUMN authorized_at TEXT"
                )
            vector_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(private_pdf_vectors)").fetchall()
            }
            if "version_at" not in vector_columns:
                db.execute(
                    "ALTER TABLE private_pdf_vectors ADD COLUMN version_at TEXT NOT NULL DEFAULT ''"
                )
                db.execute("UPDATE private_pdf_vectors SET version_at=indexed_at WHERE version_at=''")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def create_session(self) -> str:
        session_id = str(uuid4())
        with self._db() as db:
            db.execute("INSERT INTO sessions(id) VALUES (?)", (session_id,))
        return session_id

    def session_exists(self, session_id: str) -> bool:
        with self._db() as db:
            return db.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone() is not None

    def _require_session(self, session_id: str) -> None:
        if not self.session_exists(session_id):
            raise KeyError("session not found")

    def add_document(
        self,
        session_id: str,
        filename: str,
        content: bytes,
        page_count: int = 0,
        max_documents: int | None = None,
        max_pages: int | None = None,
    ) -> dict:
        self._require_session(session_id)
        digest = hashlib.sha256(content).hexdigest()
        safe_filename = filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
        created_path: Path | None = None
        try:
            with self._db() as db:
                # Serialize quota checks with inserts, including requests handled by
                # separate server workers that read the same earlier snapshot.
                db.execute("BEGIN IMMEDIATE")
                if db.execute(
                    "SELECT 1 FROM sessions WHERE id=?", (session_id,)
                ).fetchone() is None:
                    raise KeyError("session not found")
                documents = db.execute(
                    "SELECT id, filename, sha256, page_count FROM documents "
                    "WHERE session_id=?",
                    (session_id,),
                ).fetchall()
                if max_pages is not None and any(row["page_count"] <= 0 for row in documents):
                    raise DocumentQuotaError(
                        "existing_document_page_count_unknown",
                        "An existing document has no known page count. Reconcile it before uploading more PDFs.",
                        409,
                    )

                existing = next((row for row in documents if row["sha256"] == digest), None)
                if existing:
                    result = dict(existing)
                    result["created"] = False
                    return result

                if max_documents is not None and len(documents) >= max_documents:
                    raise DocumentQuotaError(
                        "document_limit_exceeded",
                        f"A session may contain at most {max_documents} PDFs.",
                        413,
                    )

                if max_pages is not None:
                    if page_count <= 0:
                        raise DocumentQuotaError(
                            "invalid_page_count",
                            "A new document must have a known positive page count.",
                            422,
                        )
                    existing_pages = sum(row["page_count"] for row in documents)
                    if existing_pages + page_count > max_pages:
                        raise DocumentQuotaError(
                            "page_limit_exceeded",
                            f"A session may contain at most {max_pages} PDF pages.",
                            413,
                        )

                document_id = str(uuid4())
                directory = self.upload_dir / session_id
                directory.mkdir(parents=True, exist_ok=True)
                created_path = directory / f"{document_id}.pdf"
                created_path.write_bytes(content)
                db.execute(
                    "INSERT INTO documents(id, session_id, filename, sha256, path, page_count) "
                    "VALUES (?,?,?,?,?,?)",
                    (document_id, session_id, safe_filename, digest, str(created_path), page_count),
                )
                return {
                    "id": document_id,
                    "filename": safe_filename,
                    "sha256": digest,
                    "page_count": page_count,
                    "created": True,
                }
        except BaseException:
            if created_path is not None:
                created_path.unlink(missing_ok=True)
                try:
                    created_path.parent.rmdir()
                except OSError:
                    pass
            raise

    def get_documents(self, session_id: str) -> list[dict]:
        self._require_session(session_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT id, filename, sha256, page_count, analysis_status, review_issues, "
                "extracted_text, home_requirements, rule_drafting_status, review_revision, "
                "document_type, classification_reason, table_roles, layout_snapshot, "
                "last_reprocess_key, last_reprocess_result, created_at "
                "FROM documents "
                "WHERE session_id=? ORDER BY created_at, id",
                (session_id,),
            ).fetchall()
        documents = [dict(row) for row in rows]
        for document in documents:
            document["review_issues"] = json.loads(document["review_issues"])
            document["home_requirements"] = json.loads(document["home_requirements"])
            document["table_roles"] = json.loads(document["table_roles"])
            document["layout_snapshot"] = json.loads(document["layout_snapshot"])
            document["last_reprocess_result"] = json.loads(document["last_reprocess_result"])
        return documents

    def get_document_text(self, session_id: str, document_id: str) -> str:
        self._require_session(session_id)
        with self._db() as db:
            row = db.execute(
                "SELECT extracted_text FROM documents WHERE session_id=? AND id=?",
                (session_id, document_id),
            ).fetchone()
        if row is None:
            raise KeyError("document not found")
        return row["extracted_text"]

    def save_school_document_links(
        self, session_id: str, document_id: str, expected_review_revision: int,
        links: list[dict],
    ) -> int:
        """Bind a private factsheet only to an exact, reviewed school in this session."""
        self._require_session(session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            document = db.execute(
                "SELECT document_type, extracted_text, page_count, review_revision,layout_snapshot,path "
                "FROM documents WHERE session_id=? AND id=?",
                (session_id, document_id),
            ).fetchone()
            if document is None:
                raise KeyError("document not found")
            if document["document_type"] != "school_material":
                raise ValueError("Only school material can be linked to a school.")
            if document["review_revision"] != expected_review_revision:
                raise RuntimeError("review_revision_conflict")
            snapshot = json.loads(document["layout_snapshot"] or "{}")
            page_texts = {
                int(page.get("page_number", 0)): str(page.get("text") or "")
                for page in snapshot.get("pages", []) if isinstance(page, dict)
            }
            if len(page_texts) < document["page_count"]:
                try:
                    reader = PdfReader(document["path"], strict=False)
                    for index, page in enumerate(reader.pages, start=1):
                        if not page_texts.get(index):
                            page_texts[index] = page.extract_text() or ""
                except (PdfReadError, OSError, ValueError):
                    pass
            if document["page_count"] == 1 and not page_texts.get(1):
                page_texts[1] = document["extracted_text"]
            for link in links:
                first, last = int(link["first_page"]), int(link["last_page"])
                if not 1 <= first <= last <= document["page_count"]:
                    raise ValueError("Linked pages are outside this document.")
                candidate = db.execute(
                    "SELECT candidates.data, documents.analysis_status FROM candidates "
                    "JOIN documents ON documents.id=candidates.document_id "
                    "WHERE candidates.session_id=? AND candidates.id=?",
                    (session_id, link["school_id"]),
                ).fetchone()
                if candidate is None:
                    raise ValueError("School is not a candidate in this session.")
                school = json.loads(candidate["data"])
                if candidate["analysis_status"] != "reviewed" or not school.get("home_reviewed"):
                    raise ValueError("School selection must be reviewed before linking material.")
                content = "\n".join(page_texts.get(page, "")
                                    for page in range(first, last + 1)).casefold()
                if not school.get("name") or school["name"].casefold() not in content:
                    raise ValueError("The linked pages do not name this school.")
                if not school.get("country") or school["country"].casefold() not in content:
                    raise ValueError("The linked pages do not identify this school's country.")
            db.execute(
                "DELETE FROM document_school_links WHERE session_id=? AND document_id=?",
                (session_id, document_id),
            )
            for link in links:
                db.execute(
                    "INSERT INTO document_school_links(session_id,document_id,school_id,first_page,last_page) "
                    "VALUES (?,?,?,?,?)",
                    (session_id, document_id, link["school_id"], link["first_page"], link["last_page"]),
                )
            revision = expected_review_revision + 1
            db.execute(
                "UPDATE documents SET review_revision=? WHERE session_id=? AND id=?",
                (revision, session_id, document_id),
            )
            return revision

    def get_school_document_links(self, session_id: str, school_id: str) -> list[dict]:
        self._require_session(session_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT links.document_id, links.school_id, links.first_page, links.last_page, "
                "documents.filename, documents.extracted_text FROM document_school_links AS links "
                "JOIN documents ON documents.id=links.document_id "
                "WHERE links.session_id=? AND links.school_id=? ORDER BY links.document_id, links.first_page",
                (session_id, school_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_document_school_links(self, session_id: str, document_id: str) -> list[dict]:
        self._require_session(session_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT school_id,first_page,last_page FROM document_school_links "
                "WHERE session_id=? AND document_id=? ORDER BY school_id,first_page",
                (session_id, document_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_private_document_section(self, record: dict) -> None:
        self._require_session(record["session_id"])
        with self._db() as db:
            db.execute(
                "INSERT INTO private_document_sections(" 
                "session_id,document_id,scope,school_id,page,heading,excerpt,content_hash,embedding_version,vector) "
                "VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(session_id,document_id,scope,school_id,page,embedding_version) "
                "DO UPDATE SET heading=excluded.heading,excerpt=excluded.excerpt,"
                "content_hash=excluded.content_hash,vector=excluded.vector",
                (
                    record["session_id"], record["document_id"], record["scope"],
                    record.get("school_id") or "", record["page"], record["heading"],
                    record["excerpt"], record["content_hash"], record["embedding_version"],
                    json.dumps(record["vector"]),
                ),
            )

    def get_private_document_sections(
        self, session_id: str, scope: str, school_id: str | None, embedding_version: str,
    ) -> list[dict]:
        self._require_session(session_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT sections.* FROM private_document_sections AS sections "
                "JOIN documents AS documents ON documents.id=sections.document_id "
                "WHERE sections.session_id=? AND sections.scope=? AND sections.school_id=? "
                "AND sections.embedding_version=? AND documents.document_type=? "
                "AND (sections.scope='home_rules' OR EXISTS ("
                "SELECT 1 FROM document_school_links AS links "
                "WHERE links.session_id=sections.session_id AND links.document_id=sections.document_id "
                "AND links.school_id=sections.school_id "
                "AND sections.page BETWEEN links.first_page AND links.last_page)) "
                "ORDER BY sections.document_id,sections.page",
                (session_id, scope, school_id or "", embedding_version, scope),
            ).fetchall()
        return [{**dict(row), "vector": json.loads(row["vector"])} for row in rows]

    def update_document_classification(
        self, session_id: str, document_id: str, document_type: str,
        expected_review_revision: int,
    ) -> int:
        if document_type not in {"home_rules", "school_catalog", "school_material", "other"}:
            raise ValueError("Unknown document type.")
        self._require_session(session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT review_revision FROM documents WHERE session_id=? AND id=?",
                (session_id, document_id),
            ).fetchone()
            if row is None:
                raise KeyError("document not found")
            if row["review_revision"] != expected_review_revision:
                raise RuntimeError("review_revision_conflict")
            revision = expected_review_revision + 1
            db.execute(
                "UPDATE documents SET document_type=?,classification_reason=?,review_revision=?,"
                "last_reprocess_key='',last_reprocess_result='{}' WHERE session_id=? AND id=?",
                (document_type, "使用者手動指定文件類別", revision, session_id, document_id),
            )
            return revision

    def reprocess_document_candidates(
        self, session_id: str, document_id: str, expected_review_revision: int,
        candidates: list[dict], reprocess_key: str, table_roles: list[str],
        home_requirements: list[dict] | None = None,
        extracted_text: str | None = None,
        rule_coverage: dict | None = None,
        analysis_source: str = "saved_layout",
    ) -> dict:
        """Replace one document's parsed rows without transferring ambiguous reviews."""
        self._require_session(session_id)

        def identity(candidate: dict) -> tuple[str, str, str, int | None]:
            def normal(value: object) -> str:
                return re.sub(r"\s+", " ", str(value or "")).strip().casefold()
            return (
                normal(candidate.get("country")), normal(candidate.get("name")),
                normal(candidate.get("program")), candidate.get("source_page"),
            )

        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            document = db.execute(
                "SELECT review_revision,last_reprocess_key,last_reprocess_result,analysis_status "
                "FROM documents WHERE session_id=? AND id=?",
                (session_id, document_id),
            ).fetchone()
            if document is None:
                raise KeyError("document not found")
            if document["last_reprocess_key"] == reprocess_key:
                return json.loads(document["last_reprocess_result"])
            if document["review_revision"] != expected_review_revision:
                raise RuntimeError("review_revision_conflict")
            old_rows = [
                json.loads(row["data"]) for row in db.execute(
                    "SELECT data FROM candidates WHERE session_id=? AND document_id=?",
                    (session_id, document_id),
                ).fetchall()
            ]
            old_by_key: dict[tuple, list[dict]] = {}
            new_by_key: dict[tuple, list[dict]] = {}
            for row in old_rows:
                old_by_key.setdefault(identity(row), []).append(row)
            for row in candidates:
                new_by_key.setdefault(identity(row), []).append(row)
            retained_ids = set()
            preserved = 0
            result_rows = []
            for row in candidates:
                row = dict(row)
                key = identity(row)
                old_matches = old_by_key.get(key, [])
                if len(old_matches) == 1 and len(new_by_key[key]) == 1:
                    prior = old_matches[0]
                    row["id"] = prior["id"]
                    row["home_reviewed"] = prior.get("home_reviewed", False)
                    retained_ids.add(prior["id"])
                    if row["home_reviewed"]:
                        preserved += 1
                result_rows.append(row)
            for old in old_rows:
                if old["id"] not in retained_ids:
                    db.execute("DELETE FROM candidates WHERE session_id=? AND id=?", (session_id, old["id"]))
            for row in result_rows:
                db.execute(
                    "INSERT INTO candidates(id,session_id,document_id,data) VALUES (?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                    (row["id"], session_id, document_id, json.dumps(row, ensure_ascii=False)),
                )
            pending = sum(not row.get("home_reviewed") for row in result_rows)
            unmatched_reviewed = sum(bool(row.get("home_reviewed")) and row["id"] not in retained_ids
                                     for row in old_rows)
            revision = expected_review_revision + 1
            result = {
                "review_revision": revision, "candidates": result_rows,
                "candidate_count": len(result_rows),
                "preserved_selection_count": preserved,
                "pending_review_count": pending,
                "unmatched_reviewed_count": unmatched_reviewed,
                "rule_coverage": rule_coverage,
                "analysis_source": analysis_source,
            }
            db.execute(
                "UPDATE documents SET review_revision=?,analysis_status=?,table_roles=?,"
                "home_requirements=COALESCE(?,home_requirements),"
                "extracted_text=COALESCE(?,extracted_text),"
                "rule_drafting_status=CASE WHEN ? IS NOT NULL THEN 'drafted' ELSE rule_drafting_status END,"
                "last_reprocess_key=?,last_reprocess_result=? WHERE session_id=? AND id=?",
                (
                    revision, "reviewed" if pending == 0 and home_requirements is None and document["analysis_status"] == "reviewed"
                    else "review_required", json.dumps(table_roles),
                    json.dumps(home_requirements, ensure_ascii=False) if home_requirements is not None else None,
                    extracted_text,
                    json.dumps(home_requirements) if home_requirements is not None else None,
                    reprocess_key, json.dumps(result, ensure_ascii=False), session_id, document_id,
                ),
            )
            return result

    def document_path(self, session_id: str, document_id: str) -> Path:
        self._require_session(session_id)
        with self._db() as db:
            row = db.execute(
                "SELECT path FROM documents WHERE session_id=? AND id=?",
                (session_id, document_id),
            ).fetchone()
        if row is None:
            raise KeyError("document not found")
        return Path(row["path"])

    def save_profile(self, session_id: str, profile: dict) -> None:
        self._require_session(session_id)
        profile = self._strip_applicant_gpa(profile)
        with self._db() as db:
            db.execute(
                "INSERT INTO profiles(session_id, data) VALUES (?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET data=excluded.data",
                (session_id, json.dumps(profile, ensure_ascii=False)),
            )

    def get_profile(self, session_id: str) -> dict | None:
        self._require_session(session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM profiles WHERE session_id=?", (session_id,)).fetchone()
            if row is None:
                return None
            profile = json.loads(row["data"])
            cleaned = self._strip_applicant_gpa(profile)
            if cleaned != profile:
                db.execute(
                    "UPDATE profiles SET data=? WHERE session_id=?",
                    (json.dumps(cleaned, ensure_ascii=False), session_id),
                )
        return cleaned

    @staticmethod
    def _strip_applicant_gpa(profile: dict) -> dict:
        """Drop legacy applicant GPA fields without touching source requirements."""
        cleaned = {key: value for key, value in profile.items() if key not in {"grade", "grade_scale"}}
        nested_facts = cleaned.get("facts")
        if isinstance(nested_facts, dict):
            nested_facts = dict(nested_facts)
            nested_facts.pop("grade", None)
            nested_facts.pop("grade_scale", None)
            cleaned["facts"] = nested_facts
        return cleaned

    @classmethod
    def _migrate_advisor_gpa(cls, state: dict) -> tuple[dict, bool, bool]:
        """Remove applicant GPA from a stored advisor state while preserving source rules."""
        changed = False
        facts_changed = False

        def strip_facts(value: object) -> None:
            nonlocal changed, facts_changed
            if not isinstance(value, dict):
                return
            for key in ("grade", "grade_scale"):
                if key in value:
                    del value[key]
                    changed = True
                    facts_changed = True

        draft = state.get("draft")
        if isinstance(draft, dict):
            strip_facts(draft.get("facts"))
        strip_facts(state.get("confirmed_facts"))

        for key in ("pending_prompts", "deferred_prompts"):
            prompts = state.get(key)
            if isinstance(prompts, list):
                kept = [
                    prompt for prompt in prompts
                    if not isinstance(prompt, dict)
                    or prompt.get("field") not in {"grade", "grade_scale"}
                ]
                if len(kept) != len(prompts):
                    state[key] = kept
                    changed = True

        unresolved = state.get("unresolved")
        if isinstance(unresolved, list):
            kept = [field for field in unresolved if field not in {"grade", "grade_scale"}]
            if kept != unresolved:
                state["unresolved"] = kept
                changed = True

        history = state.get("history")
        if isinstance(history, list):
            for turn in history:
                if not isinstance(turn, dict):
                    continue
                if turn.get("field") in {"grade", "grade_scale"}:
                    turn["field"] = "additional_info"
                    changed = True
                if turn.get("revised_field") in {"grade", "grade_scale"}:
                    turn["revised_field"] = None
                    changed = True

        pending_field = state.get("pending_field")
        resume_field = state.get("resume_field")
        cleared_pending = pending_field in {"grade", "grade_scale"}
        if cleared_pending:
            state["pending_question"] = None
            state["pending_field"] = None
            state["revision_mode"] = False
            state["revision_preference_key"] = None
            state["resume_question"] = None
            state["resume_field"] = None
            state["resume_phase"] = None
            state["agent_status"] = "available"
            state["service_error"] = None
            state["retry_available"] = False
            changed = True
        if resume_field in {"grade", "grade_scale"}:
            state["resume_question"] = None
            state["resume_field"] = None
            state["resume_phase"] = None
            state["revision_mode"] = False
            state["revision_preference_key"] = None
            state["agent_status"] = "available"
            state["service_error"] = None
            state["retry_available"] = False
            changed = True

        pending_prompts = state.get("pending_prompts")
        if cleared_pending and state.get("phase") == "follow_up" and pending_prompts:
            first = pending_prompts[0]
            state["pending_question"] = first.get("question")
            state["pending_field"] = first.get("field")
        elif cleared_pending and state.get("phase") in {"intake", "follow_up"}:
            state["phase"] = "review"
            state["service_error"] = None
            state["retry_available"] = False
            if state.get("confirmed_at"):
                state["pending_confirmation"] = True
                state["research_status"] = "stale"
                state["research_revision"] = None

        if facts_changed:
            state["summary_revision"] = int(state.get("summary_revision", 0)) + 1

        return state, changed, facts_changed

    def get_advisor_state(self, session_id: str) -> dict | None:
        self._require_session(session_id)
        facts_changed = False
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT data FROM advisor_states WHERE session_id=?", (session_id,)
            ).fetchone()
            if row is None:
                return None
            state = json.loads(row["data"])
            pending = db.execute(
                "SELECT field, revise_field FROM pending_advisor_turns WHERE session_id=?",
                (session_id,),
            ).fetchone()
            history = state.get("history") or []
            last_history = history[-1] if history and isinstance(history[-1], dict) else {}
            failed_state = (
                state.get("agent_status") == "unavailable"
                or bool(state.get("service_error"))
            )
            failed_review = (
                failed_state
                and state.get("phase") in {"review", "follow_up"}
                and not (state.get("phase") == "review" and state.get("confirmed_at"))
                and pending is None
            )
            latest_turn = db.execute(
                "SELECT sequence, question, field FROM advisor_turns "
                "WHERE session_id=? ORDER BY sequence DESC LIMIT 1",
                (session_id,),
            ).fetchone()
            legacy_failed_gpa_turn = bool(
                failed_review
                and last_history.get("field") in {"grade", "grade_scale"}
                and latest_turn is not None
                and latest_turn["sequence"] == state.get("turn_count")
                and latest_turn["question"] == last_history.get("question")
                and latest_turn["field"] in {"grade", "grade_scale"}
            )
            migrated, changed, facts_changed = self._migrate_advisor_gpa(state)
            turn_rows = db.execute(
                "UPDATE advisor_turns SET field='additional_info' "
                "WHERE session_id=? AND field IN ('grade', 'grade_scale')",
                (session_id,),
            )
            if turn_rows.rowcount:
                changed = True
            if pending is not None and (
                pending["field"] in {"grade", "grade_scale"}
                or pending["revise_field"] in {"grade", "grade_scale"}
            ):
                db.execute("DELETE FROM pending_advisor_turns WHERE session_id=?", (session_id,))
                migrated["retry_available"] = False
                migrated["service_error"] = None
                migrated["agent_status"] = "available"
                if migrated.get("phase") in {"intake", "follow_up"}:
                    migrated["phase"] = "review"
                    migrated["pending_question"] = None
                    migrated["pending_field"] = None
                if migrated.get("confirmed_at"):
                    migrated["pending_confirmation"] = True
                    migrated["research_status"] = "stale"
                    migrated["research_revision"] = None
                    facts_changed = True
                changed = True
            if legacy_failed_gpa_turn:
                migrated["agent_status"] = "available"
                migrated["service_error"] = None
                migrated["retry_available"] = False
                if migrated.get("phase") == "review":
                    migrated["pending_question"] = None
                    migrated["pending_field"] = None
                elif migrated.get("phase") == "follow_up":
                    remaining_prompts = migrated.get("pending_prompts") or []
                    if remaining_prompts:
                        migrated["pending_question"] = remaining_prompts[0].get("question")
                        migrated["pending_field"] = remaining_prompts[0].get("field")
                    else:
                        migrated["phase"] = "ready"
                        migrated["pending_question"] = None
                        migrated["pending_field"] = None
                changed = True
            if changed and migrated.get("confirmed_at"):
                if not facts_changed:
                    migrated["summary_revision"] = int(migrated.get("summary_revision", 0)) + 1
                migrated["pending_confirmation"] = True
                migrated["research_status"] = "stale"
                migrated["research_revision"] = None
                if migrated.get("phase") == "research":
                    migrated["phase"] = "review"
                facts_changed = True
            if changed:
                db.execute(
                    "UPDATE advisor_states SET data=?, updated_at=CURRENT_TIMESTAMP WHERE session_id=?",
                    (json.dumps(migrated, ensure_ascii=False, allow_nan=False), session_id),
                )
        if facts_changed:
            self.invalidate_research_jobs(session_id, int(migrated.get("summary_revision", 0)))
        return migrated

    def create_advisor_state(self, session_id: str, state: dict) -> dict:
        """Create initial state once, returning the winner if requests race."""
        self._require_session(session_id)
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO advisor_states(session_id, data) VALUES (?,?)",
                (session_id, json.dumps(state, ensure_ascii=False, allow_nan=False)),
            )
            row = db.execute(
                "SELECT data FROM advisor_states WHERE session_id=?", (session_id,)
            ).fetchone()
        return json.loads(row["data"])

    def save_advisor_state(
        self,
        session_id: str,
        state: dict,
        *,
        expected_summary_revision: int | None = None,
        expected_turn_count: int | None = None,
        expected_state: dict | None = None,
    ) -> None:
        self._require_session(session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if expected_summary_revision is not None or expected_turn_count is not None or expected_state is not None:
                current = db.execute(
                    "SELECT data FROM advisor_states WHERE session_id=?", (session_id,)
                ).fetchone()
                if current is None:
                    raise AdvisorConcurrencyError("advisor summary state changed concurrently")
                current_state = json.loads(current["data"])
                if expected_state is not None and current_state != expected_state:
                    raise AdvisorConcurrencyError("advisor state changed concurrently")
                if expected_summary_revision is not None and current_state.get("summary_revision") != expected_summary_revision:
                    raise AdvisorConcurrencyError("advisor summary state changed concurrently")
                if expected_turn_count is not None and current_state.get("turn_count") != expected_turn_count:
                    raise AdvisorConcurrencyError("advisor turn state changed concurrently")
            db.execute(
                "INSERT INTO advisor_states(session_id, data) VALUES (?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET data=excluded.data, "
                "updated_at=CURRENT_TIMESTAMP",
                (session_id, json.dumps(state, ensure_ascii=False, allow_nan=False)),
            )

    def get_advisor_turns(self, session_id: str) -> list[dict]:
        self._require_session(session_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT sequence, question, raw_text, redacted_text, skipped, field, "
                "next_question, created_at FROM advisor_turns "
                "WHERE session_id=? ORDER BY sequence",
                (session_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_pending_advisor_turn(self, session_id: str) -> dict | None:
        self._require_session(session_id)
        with self._db() as db:
            row = db.execute(
                "SELECT question, field, raw_text, redacted_text, skipped, "
                "revise_field, expected_turn_count FROM pending_advisor_turns WHERE session_id=?",
                (session_id,),
            ).fetchone()
        return dict(row) if row else None

    def abandon_pending_advisor_turn(
        self, session_id: str, state: dict, *, expected_state: dict
    ) -> None:
        """Discard one unsaved private answer and update its state in one transaction."""
        self._require_session(session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT data FROM advisor_states WHERE session_id=?", (session_id,)
            ).fetchone()
            if row is None or json.loads(row["data"]) != expected_state:
                raise AdvisorConcurrencyError("advisor state changed concurrently")
            deleted = db.execute(
                "DELETE FROM pending_advisor_turns WHERE session_id=?", (session_id,)
            )
            if deleted.rowcount != 1:
                raise AdvisorConcurrencyError("pending advisor answer changed concurrently")
            db.execute(
                "UPDATE advisor_states SET data=?, updated_at=CURRENT_TIMESTAMP WHERE session_id=?",
                (json.dumps(state, ensure_ascii=False, allow_nan=False), session_id),
            )

    def save_pending_advisor_turn(
        self,
        session_id: str,
        turn: dict,
        state: dict,
        *,
        expected_turn_count: int,
        expected_summary_revision: int | None = None,
        expected_state: dict | None = None,
    ) -> None:
        """Persist a failed submission without advancing completed-turn history."""
        self._require_session(session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT COUNT(*) AS count FROM advisor_turns WHERE session_id=?", (session_id,)
            ).fetchone()
            if int(row["count"]) != expected_turn_count or state.get("turn_count") != expected_turn_count:
                raise AdvisorConcurrencyError("advisor turn state changed concurrently")
            if expected_summary_revision is not None or expected_state is not None:
                current = db.execute(
                    "SELECT data FROM advisor_states WHERE session_id=?", (session_id,)
                ).fetchone()
                if current is None:
                    raise AdvisorConcurrencyError("advisor state changed concurrently")
                current_state = json.loads(current["data"])
                if expected_state is not None and current_state != expected_state:
                    raise AdvisorConcurrencyError("advisor state changed concurrently")
                if expected_summary_revision is not None and current_state.get("summary_revision") != expected_summary_revision:
                    raise AdvisorConcurrencyError("advisor summary state changed concurrently")
            db.execute(
                "INSERT INTO pending_advisor_turns(session_id, question, field, raw_text, "
                "redacted_text, skipped, revise_field, expected_turn_count) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET question=excluded.question, "
                "field=excluded.field, raw_text=excluded.raw_text, redacted_text=excluded.redacted_text, "
                "skipped=excluded.skipped, revise_field=excluded.revise_field, "
                "expected_turn_count=excluded.expected_turn_count, created_at=CURRENT_TIMESTAMP",
                (
                    session_id, turn["question"], turn["field"], turn.get("raw_text"),
                    turn.get("redacted_text"), 1 if turn.get("skipped") else 0,
                    turn.get("revise_field"), expected_turn_count,
                ),
            )
            db.execute(
                "UPDATE advisor_states SET data=?, updated_at=CURRENT_TIMESTAMP WHERE session_id=?",
                (json.dumps(state, ensure_ascii=False, allow_nan=False), session_id),
            )

    def recover_failed_advisor_turn(self, session_id: str) -> dict | None:
        """Move one legacy failed completed turn to pending, atomically and once."""
        self._require_session(session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            state_row = db.execute(
                "SELECT data FROM advisor_states WHERE session_id=?", (session_id,)
            ).fetchone()
            if state_row is None:
                return None
            state = json.loads(state_row["data"])
            failed_state = (
                state.get("agent_status") == "unavailable"
                or bool(state.get("service_error"))
            )
            if (
                not failed_state
                or state.get("phase") not in {"review", "follow_up"}
                or (state.get("phase") == "review" and state.get("confirmed_at"))
                or db.execute(
                    "SELECT 1 FROM pending_advisor_turns WHERE session_id=?", (session_id,)
                ).fetchone() is not None
            ):
                return state
            history = state.get("history") or []
            count = state.get("turn_count", 0)
            if not history or not count:
                return state
            last = history[-1]
            row = db.execute(
                "SELECT sequence, question, field, raw_text, redacted_text, skipped "
                "FROM advisor_turns WHERE session_id=? ORDER BY sequence DESC LIMIT 1",
                (session_id,),
            ).fetchone()
            if row is None or row["sequence"] != count or row["question"] != last.get("question") or row["field"] != last.get("field"):
                return state
            phase = "follow_up" if state.get("phase") == "follow_up" else "intake"
            state.update(
                phase=phase,
                pending_question=row["question"],
                pending_field=row["field"],
                history=history[:-1],
                turn_count=count - 1,
                follow_up_turn_count=max(0, state.get("follow_up_turn_count", 0) - (1 if phase == "follow_up" else 0)),
                retry_available=bool(row["raw_text"] or row["skipped"]),
            )
            db.execute(
                "DELETE FROM advisor_turns WHERE session_id=? AND sequence=?", (session_id, count)
            )
            db.execute(
                "INSERT INTO pending_advisor_turns(session_id, question, field, raw_text, "
                "redacted_text, skipped, revise_field, expected_turn_count) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(session_id) DO NOTHING",
                (
                    session_id, row["question"], row["field"], row["raw_text"],
                    row["redacted_text"], row["skipped"], last.get("revised_field"), count - 1,
                ),
            )
            db.execute(
                "UPDATE advisor_states SET data=?, updated_at=CURRENT_TIMESTAMP WHERE session_id=?",
                (json.dumps(state, ensure_ascii=False, allow_nan=False), session_id),
            )
            return state

    def save_advisor_turn(
        self,
        session_id: str,
        turn: dict,
        state: dict,
        *,
        expected_turn_count: int,
        expected_summary_revision: int | None = None,
        expected_state: dict | None = None,
    ) -> None:
        """Atomically append a private turn and its corresponding state revision."""
        self._require_session(session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT COUNT(*) AS count FROM advisor_turns WHERE session_id=?",
                (session_id,),
            ).fetchone()
            if int(row["count"]) != expected_turn_count:
                raise AdvisorConcurrencyError("advisor turn state changed concurrently")
            if expected_summary_revision is not None or expected_state is not None:
                current = db.execute(
                    "SELECT data FROM advisor_states WHERE session_id=?", (session_id,)
                ).fetchone()
                if current is None:
                    raise AdvisorConcurrencyError("advisor state changed concurrently")
                current_state = json.loads(current["data"])
                if expected_state is not None and current_state != expected_state:
                    raise AdvisorConcurrencyError("advisor state changed concurrently")
                if expected_summary_revision is not None and current_state.get("summary_revision") != expected_summary_revision:
                    raise AdvisorConcurrencyError("advisor summary state changed concurrently")
            if int(state.get("turn_count", -1)) != expected_turn_count + 1:
                raise ValueError("advisor state turn count must advance by one")
            db.execute(
                "INSERT INTO advisor_turns(session_id, sequence, question, raw_text, "
                "redacted_text, skipped, field, next_question) VALUES (?,?,?,?,?,?,?,?)",
                (
                    session_id,
                    expected_turn_count + 1,
                    turn["question"],
                    turn.get("raw_text"),
                    turn.get("redacted_text"),
                    1 if turn.get("skipped") else 0,
                    turn["field"],
                    turn.get("next_question"),
                ),
            )
            db.execute("DELETE FROM pending_advisor_turns WHERE session_id=?", (session_id,))
            db.execute(
                "INSERT INTO advisor_states(session_id, data) VALUES (?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET data=excluded.data, "
                "updated_at=CURRENT_TIMESTAMP",
                (session_id, json.dumps(state, ensure_ascii=False, allow_nan=False)),
            )

    def save_candidates(self, session_id: str, document_id: str, candidates: list[dict]) -> None:
        self.document_path(session_id, document_id)
        with self._db() as db:
            db.execute(
                "DELETE FROM candidates WHERE session_id=? AND document_id=?",
                (session_id, document_id),
            )
            for candidate in candidates:
                db.execute(
                    "INSERT INTO candidates(id, session_id, document_id, data) VALUES (?,?,?,?)",
                    (candidate["id"], session_id, document_id, json.dumps(candidate, ensure_ascii=False)),
                )

    def set_document_analysis(
        self,
        session_id: str,
        document_id: str,
        status: str,
        review_issues: list[str],
        *,
        extracted_text: str | None = None,
        home_requirements: list[dict] | None = None,
        rule_drafting_status: str | None = None,
        document_type: str | None = None,
        classification_reason: str | None = None,
        table_roles: list[str] | None = None,
        layout_snapshot: dict | None = None,
    ) -> None:
        self._require_session(session_id)
        with self._db() as db:
            cursor = db.execute(
                "UPDATE documents SET analysis_status=?, review_issues=?, "
                "extracted_text=COALESCE(?, extracted_text), "
                "home_requirements=COALESCE(?, home_requirements), "
                "rule_drafting_status=COALESCE(?, rule_drafting_status), "
                "document_type=COALESCE(?, document_type), "
                "classification_reason=COALESCE(?, classification_reason), "
                "table_roles=COALESCE(?, table_roles), "
                "layout_snapshot=COALESCE(?, layout_snapshot) "
                "WHERE session_id=? AND id=?",
                (
                    status,
                    json.dumps(review_issues, ensure_ascii=False),
                    extracted_text,
                    json.dumps(home_requirements, ensure_ascii=False)
                    if home_requirements is not None
                    else None,
                    rule_drafting_status,
                    document_type,
                    classification_reason,
                    json.dumps(table_roles) if table_roles is not None else None,
                    json.dumps(layout_snapshot, ensure_ascii=False) if layout_snapshot is not None else None,
                    session_id,
                    document_id,
                ),
            )
            if cursor.rowcount == 0:
                raise KeyError("document not found")

    def save_document_review(
        self,
        session_id: str,
        document_id: str,
        candidates: list[dict],
        home_requirements: list[dict],
        review_issues: list[str],
    ) -> int:
        """Atomically replace the reviewed candidate set and bump its revision."""
        self._require_session(session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            exists = db.execute(
                "SELECT 1 FROM documents WHERE session_id=? AND id=?",
                (session_id, document_id),
            ).fetchone()
            if exists is None:
                raise KeyError("document not found")
            db.execute(
                "DELETE FROM candidates WHERE session_id=? AND document_id=?",
                (session_id, document_id),
            )
            for candidate in candidates:
                db.execute(
                    "INSERT INTO candidates(id, session_id, document_id, data) VALUES (?,?,?,?)",
                    (
                        candidate["id"],
                        session_id,
                        document_id,
                        json.dumps(candidate, ensure_ascii=False),
                    ),
                )
            db.execute(
                "UPDATE documents SET analysis_status='reviewed', review_issues=?, "
                "home_requirements=?, rule_drafting_status='reviewed', "
                "review_revision=review_revision+1 WHERE session_id=? AND id=?",
                (
                    json.dumps(review_issues, ensure_ascii=False),
                    json.dumps(home_requirements, ensure_ascii=False),
                    session_id,
                    document_id,
                ),
            )
            row = db.execute(
                "SELECT review_revision FROM documents WHERE session_id=? AND id=?",
                (session_id, document_id),
            ).fetchone()
        return int(row["review_revision"])

    def claim_document_analysis(self, session_id: str, document_id: str) -> bool:
        self._require_session(session_id)
        with self._db() as db:
            cursor = db.execute(
                "UPDATE documents SET analysis_status='analysis_running' "
                "WHERE session_id=? AND id=? "
                "AND analysis_status IN ('awaiting_analysis', 'analysis_failed')",
                (session_id, document_id),
            )
            if cursor.rowcount == 0:
                exists = db.execute(
                    "SELECT 1 FROM documents WHERE session_id=? AND id=?",
                    (session_id, document_id),
                ).fetchone()
                if exists is None:
                    raise KeyError("document not found")
                return False
            return True

    def get_candidates(self, session_id: str, document_id: str | None = None) -> list[dict]:
        self._require_session(session_id)
        with self._db() as db:
            if document_id is None:
                rows = db.execute(
                    "SELECT data FROM candidates WHERE session_id=? ORDER BY rowid", (session_id,)
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT data FROM candidates WHERE session_id=? AND document_id=? ORDER BY rowid",
                    (session_id, document_id),
                ).fetchall()
        return [self._normalize_candidate_url_fields(json.loads(row["data"])) for row in rows]

    def get_reviewed_candidates(self, session_id: str) -> list[dict]:
        """Return only candidate rows explicitly reviewed for this session."""
        self._require_session(session_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT candidates.data, candidates.document_id, documents.filename, "
                "documents.created_at FROM candidates "
                "JOIN documents ON documents.id=candidates.document_id "
                "AND documents.session_id=candidates.session_id "
                "WHERE candidates.session_id=? AND documents.analysis_status='reviewed' "
                "ORDER BY candidates.rowid",
                (session_id,),
            ).fetchall()
        candidates = []
        for row in rows:
            data = self._normalize_candidate_url_fields(json.loads(row["data"]))
            if data.get("home_reviewed") is not True:
                continue
            data.setdefault("document_id", row["document_id"])
            data.setdefault("source_filename", row["filename"])
            data.setdefault("document_created_at", row["created_at"])
            candidates.append(data)
        return candidates

    def get_candidate_eligibility_context(
        self, session_id: str, candidate_id: str, *, now: datetime | None = None
    ) -> dict:
        """Assemble reviewed rules and current evidence metadata for one session candidate."""
        self._require_session(session_id)
        now = now or datetime.now(UTC)
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must include a timezone")
        now = now.astimezone(UTC)

        with self._db() as db:
            row = db.execute(
                "SELECT candidates.data, candidates.document_id, documents.filename, "
                "documents.sha256, documents.analysis_status, documents.rule_drafting_status, "
                "documents.review_revision, documents.home_requirements, documents.created_at "
                "FROM candidates JOIN documents ON documents.id=candidates.document_id "
                "AND documents.session_id=candidates.session_id "
                "WHERE candidates.session_id=? AND candidates.id=?",
                (session_id, candidate_id),
            ).fetchone()
            if row is None:
                raise KeyError("candidate not found")

            candidate = self._normalize_candidate_url_fields(json.loads(row["data"]))
            candidate.update(
                {
                    "document_id": row["document_id"],
                    "source_filename": row["filename"],
                    "document_created_at": row["created_at"],
                }
            )
            candidate_reviewed = (
                row["analysis_status"] == "reviewed"
                and candidate.get("home_reviewed") is True
            )
            home_document_rows = db.execute(
                "SELECT id, filename, sha256, analysis_status, rule_drafting_status, "
                "review_revision, home_requirements, extracted_text, document_type FROM documents "
                "WHERE session_id=? ORDER BY created_at, id",
                (session_id,),
            ).fetchall()
            candidate_rows = db.execute(
                "SELECT document_id, data FROM candidates WHERE session_id=?",
                (session_id,),
            ).fetchall()
            candidates_by_document: dict[str, list[dict]] = {}
            for candidate_row in candidate_rows:
                candidates_by_document.setdefault(candidate_row["document_id"], []).append(
                    json.loads(candidate_row["data"])
                )
            catalog_document_ids = {
                document["id"]
                for document in home_document_rows
                if document["document_type"] == "school_catalog" or (
                    document["document_type"] == "other" and is_school_catalog(
                    candidates_by_document.get(document["id"], []),
                    filename=document["filename"],
                    extracted_text=document["extracted_text"],
                    )
                )
            }
            linked_sources = db.execute(
                "SELECT link.page_id, link.approval_status, link.provenance, "
                "link.authorized_at, page.canonical_url, page.school_id, page.topic_class, "
                "page.content_hash, page.fetched_at, page.public_text "
                "FROM session_candidate_sources AS link "
                "JOIN shared_official_pages AS page ON page.id=link.page_id "
                "WHERE link.session_id=? AND link.candidate_id=? "
                "ORDER BY page.topic_class, page.fetched_at DESC, page.id DESC",
                (session_id, candidate_id),
            ).fetchall()

            host_sources = []
            for source in linked_sources:
                if not is_usable_host_url(source["canonical_url"]):
                    continue
                latest = db.execute(
                    "SELECT content_hash, topic_class FROM shared_official_pages "
                    "WHERE school_id=? AND canonical_url=? "
                    "ORDER BY fetched_at DESC, recorded_at DESC, id DESC LIMIT 1",
                    (source["school_id"], source["canonical_url"]),
                ).fetchone()
                try:
                    fetched_at = datetime.fromisoformat(source["fetched_at"])
                except (TypeError, ValueError):
                    fetched_at = None
                freshness = self._page_freshness(source["topic_class"], fetched_at, now)
                host_sources.append(
                    {
                        "page_id": source["page_id"],
                        "source_id": f"host_web:{source['canonical_url']}",
                        "canonical_url": source["canonical_url"],
                        "topic_class": source["topic_class"],
                        "content_hash": source["content_hash"],
                        "fetched_at": source["fetched_at"],
                        "approval_status": source["approval_status"],
                        "provenance": source["provenance"],
                        "authorized_at": source["authorized_at"],
                        "readable": bool(source["public_text"].strip()),
                        "requirements_covered": source["topic_class"] == "condition",
                        "current_version": (
                            latest is not None
                            and latest["content_hash"] == source["content_hash"]
                            and latest["topic_class"] == source["topic_class"]
                        ),
                        "freshness": freshness,
                    }
                )

        home_sources = []
        home_rules = []
        for document in home_document_rows:
            if document["id"] in catalog_document_ids:
                continue
            if document["document_type"] not in {"home_rules", "other"}:
                continue
            if document["document_type"] == "other" and not (
                document["home_requirements"] != "[]"
                or "notice" in document["filename"].casefold()
                or "簡章" in document["filename"]
            ):
                continue
            home_sources.append(
                {
                    "document_id": document["id"],
                    "source_id": f"home_pdf:document:{document['id']}",
                    "filename": document["filename"],
                    "content_hash": document["sha256"],
                    "review_revision": int(document["review_revision"]),
                    "reviewed": document["analysis_status"] == "reviewed",
                    "rules_reviewed": (
                        document["analysis_status"] == "reviewed"
                        and document["rule_drafting_status"] == "reviewed"
                    ),
                }
            )
            candidate_rows = candidates_by_document.get(document["id"], [])
            home_rules.extend(
                self._bind_home_rule_sources(
                    [
                        rule for rule in json.loads(document["home_requirements"])
                        if not is_candidate_row_requirement(rule, candidate_rows)
                    ],
                    document["id"],
                )
            )
        candidate_rules = (
            [] if row["document_id"] in catalog_document_ids
            else candidate.get("requirements", [])
        )
        home_rules.extend(
            self._bind_home_rule_sources(
                [
                    rule
                    for rule in candidate_rules
                    if isinstance(rule, dict)
                    and rule.get("side") == "home"
                    and not is_candidate_row_requirement(rule, [candidate])
                ],
                row["document_id"],
            )
        )
        host_rules = [
            rule for rule in candidate_rules if isinstance(rule, dict) and rule.get("side") == "host"
        ]
        home_notice_state = (
            "missing" if not home_sources
            else "review_ready" if any(source["rules_reviewed"] for source in home_sources)
            and any(
                rule.get("home_rule_classification") == "eligibility"
                and rule.get("home_rule_classification_confirmed") is True
                for rule in home_rules
            )
            else "uploaded_insufficient"
        )
        return {
            "candidate": candidate,
            "home_rules": home_rules,
            "host_rules": host_rules,
            "home_notice_state": home_notice_state,
            "evidence_state": {
                "candidate_reviewed": candidate_reviewed,
                "home_sources": home_sources,
                "host_sources": host_sources,
            },
        }

    @classmethod
    def _bind_home_rule_sources(
        cls, rules: list[dict], document_id: str
    ) -> list[dict]:
        source_id = f"home_pdf:document:{document_id}"
        bound_rules = []
        for raw_rule in rules:
            if not isinstance(raw_rule, dict):
                continue
            rule = dict(raw_rule)
            evidence = rule.get("evidence")
            if (
                rule.get("side") == "home"
                and isinstance(evidence, dict)
                and evidence.get("kind") == "home_pdf"
            ):
                rule["source_id"] = source_id
            for group_name in ("all_of", "any_of"):
                children = rule.get(group_name)
                if isinstance(children, list):
                    rule[group_name] = cls._bind_home_rule_sources(children, document_id)
            bound_rules.append(rule)
        return bound_rules

    @staticmethod
    def _page_freshness(topic_class: str, fetched_at: datetime | None, now: datetime) -> str:
        if fetched_at is None or fetched_at.tzinfo is None or fetched_at.utcoffset() is None:
            return "unknown"
        age = now.astimezone(UTC) - fetched_at.astimezone(UTC)
        if age < timedelta(0):
            return "unknown"
        max_age = timedelta(days=30) if topic_class == "general" else timedelta(hours=24)
        return "fresh" if age <= max_age else "stale"

    def get_private_pdf_vectors(
        self, session_id: str, candidate_ids: list[str], embedding_version: str
    ) -> list[dict]:
        """Read current-session vectors for the supplied reviewed candidates only."""
        self._require_session(session_id)
        if not candidate_ids:
            return []
        placeholders = ",".join("?" for _ in candidate_ids)
        with self._db() as db:
            rows = db.execute(
                "SELECT vectors.* FROM private_pdf_vectors AS vectors "
                "JOIN candidates ON candidates.id=vectors.candidate_id "
                "AND candidates.session_id=vectors.session_id "
                "JOIN documents ON documents.id=candidates.document_id "
                "AND documents.session_id=candidates.session_id "
                "WHERE vectors.session_id=? AND vectors.candidate_id IN (" + placeholders + ") "
                "AND vectors.embedding_version=? AND documents.analysis_status='reviewed' "
                "AND json_extract(candidates.data, '$.home_reviewed')=1 "
                "ORDER BY vectors.candidate_id",
                (session_id, *candidate_ids, embedding_version),
            ).fetchall()
        return [self._vector_dict(row) for row in rows]

    def save_private_pdf_vector(self, vector: dict) -> None:
        """Upsert a vector only for a currently reviewed, session-owned PDF row."""
        session_id = vector["session_id"]
        self._require_session(session_id)
        with self._db() as db:
            candidate = db.execute(
                "SELECT candidates.document_id, candidates.data, documents.analysis_status "
                "FROM candidates JOIN documents ON documents.id=candidates.document_id "
                "AND documents.session_id=candidates.session_id "
                "WHERE candidates.session_id=? AND candidates.id=?",
                (session_id, vector["candidate_id"]),
            ).fetchone()
            if (
                candidate is None
                or candidate["analysis_status"] != "reviewed"
                or json.loads(candidate["data"]).get("home_reviewed") is not True
            ):
                raise ValueError("private PDF vector requires a reviewed candidate in this session")
            if vector["document_id"] != candidate["document_id"]:
                raise ValueError("private PDF vector document does not match its candidate")
            db.execute(
                "INSERT INTO private_pdf_vectors(session_id, candidate_id, document_id, "
                "program_id, page, source_filename, title, excerpt, content_hash, "
                "embedding_version, vector, version_at, indexed_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(session_id, candidate_id, embedding_version) DO UPDATE SET "
                "document_id=excluded.document_id, program_id=excluded.program_id, "
                "page=excluded.page, source_filename=excluded.source_filename, "
                "title=excluded.title, excerpt=excluded.excerpt, content_hash=excluded.content_hash, "
                "vector=excluded.vector, version_at=excluded.version_at, indexed_at=excluded.indexed_at",
                (
                    session_id,
                    vector["candidate_id"],
                    vector["document_id"],
                    vector["program_id"],
                    vector.get("page"),
                    vector.get("source_filename", ""),
                    vector["title"],
                    vector["excerpt"],
                    vector["content_hash"],
                    vector["embedding_version"],
                    json.dumps(vector["vector"], allow_nan=False),
                    vector["version_at"],
                    vector["indexed_at"],
                ),
            )

    def get_shared_page_vectors(
        self, page_ids: list[str], embedding_version: str
    ) -> list[dict]:
        """Read reusable public vectors; session authorization is checked separately."""
        if not page_ids:
            return []
        placeholders = ",".join("?" for _ in page_ids)
        with self._db() as db:
            rows = db.execute(
                "SELECT vectors.*, page.school_id, page.school_name, page.canonical_url, "
                "page.topic_class, page.content_hash AS page_content_hash, page.fetched_at "
                "FROM shared_page_vectors AS vectors "
                "JOIN shared_official_pages AS page ON page.id=vectors.page_id "
                "WHERE vectors.page_id IN (" + placeholders + ") "
                "AND vectors.embedding_version=? ORDER BY vectors.page_id, vectors.chunk_index",
                (*page_ids, embedding_version),
            ).fetchall()
        return [
            self._vector_dict(row)
            for row in rows
            if is_usable_host_url(row["canonical_url"])
        ]

    def save_shared_page_vectors(self, vectors: list[dict]) -> None:
        """Save public page chunks atomically so a failed batch cannot be partial."""
        if not vectors:
            return
        with self._db() as db:
            db.executemany(
                "INSERT INTO shared_page_vectors(page_id, chunk_index, start_char, end_char, "
                "excerpt, content_hash, embedding_version, vector, indexed_at) "
                "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(page_id, chunk_index, embedding_version) "
                "DO UPDATE SET start_char=excluded.start_char, end_char=excluded.end_char, "
                "excerpt=excluded.excerpt, content_hash=excluded.content_hash, "
                "vector=excluded.vector, indexed_at=excluded.indexed_at",
                [
                    (
                        vector["page_id"],
                        vector["chunk_index"],
                        vector["start_char"],
                        vector["end_char"],
                        vector["excerpt"],
                        vector["content_hash"],
                        vector["embedding_version"],
                        json.dumps(vector["vector"], allow_nan=False),
                        vector["indexed_at"],
                    )
                    for vector in vectors
                ],
            )

    @staticmethod
    def _vector_dict(row: sqlite3.Row) -> dict:
        result = dict(row)
        result["vector"] = json.loads(result["vector"])
        return result

    def create_research_job(self, session_id: str, data: dict) -> dict:
        self._require_session(session_id)
        now = datetime.now(UTC).isoformat()
        job_id = str(uuid4())
        stored = {**data, "job_id": job_id, "created_at": now, "updated_at": now}
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute(
                "SELECT id, status FROM research_jobs WHERE session_id=? "
                "AND status IN ('queued', 'running', 'awaiting_approval') "
                "ORDER BY created_at, id LIMIT 1",
                (session_id,),
            ).fetchone()
            if active is not None:
                raise ResearchJobConflict(active["id"], active["status"])
            db.execute(
                "INSERT INTO research_jobs(id, session_id, summary_revision, status, phase, "
                "progress, data, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    job_id,
                    session_id,
                    int(stored.get("summary_revision", 0)),
                    stored.get("status", "queued"),
                    stored.get("phase", "research"),
                    int(stored.get("progress", 0)),
                    json.dumps(stored, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        return stored

    def update_research_job(self, session_id: str, job_id: str, data: dict) -> dict:
        self._require_session(session_id)
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT data FROM research_jobs WHERE id=? AND session_id=?",
                (job_id, session_id),
            ).fetchone()
            if row is None:
                raise KeyError("research job not found")
            previous = json.loads(row["data"])
            if previous.get("status") == "stale" and data.get("status") != "stale":
                return previous
            stored = {**previous, **data, "job_id": job_id, "updated_at": now}
            db.execute(
                "UPDATE research_jobs SET status=?, phase=?, progress=?, data=?, updated_at=? "
                "WHERE id=? AND session_id=?",
                (
                    stored.get("status", "queued"),
                    stored.get("phase", "research"),
                    int(stored.get("progress", 0)),
                    json.dumps(stored, ensure_ascii=False),
                    now,
                    job_id,
                    session_id,
                ),
            )
        return stored

    @staticmethod
    def _migrate_research_job_gpa(job: dict) -> tuple[dict, bool]:
        """Remove obsolete applicant-GPA follow-ups while retaining source outcomes."""
        migrated = dict(job)
        changed = False
        fields = migrated.get("missing_fields")
        if isinstance(fields, list):
            kept = [
                field for field in fields
                if not isinstance(field, dict)
                or field.get("field") not in {"grade", "grade_scale"}
            ]
            if len(kept) != len(fields):
                migrated["missing_fields"] = kept
                changed = True
        facts = migrated.get("missing_facts")
        if isinstance(facts, list):
            kept = [field for field in facts if field not in {"grade", "grade_scale"}]
            if kept != facts:
                migrated["missing_facts"] = kept
                changed = True
        if changed:
            migrated.update(
                {
                    "status": "stale",
                    "phase": "review",
                    "message": "舊版 GPA 追問已移除，請重新開始研究。",
                    "updated_at": datetime.now(UTC).isoformat(),
                }
            )
        return migrated, changed

    def get_research_job(self, session_id: str, job_id: str) -> dict:
        self._require_session(session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT data FROM research_jobs WHERE id=? AND session_id=?",
                (job_id, session_id),
            ).fetchone()
            if row is None:
                raise KeyError("research job not found")
            job, changed = self._migrate_research_job_gpa(json.loads(row["data"]))
            if changed:
                db.execute(
                    "UPDATE research_jobs SET status=?, phase=?, progress=?, data=?, updated_at=? "
                    "WHERE id=? AND session_id=?",
                    (
                        job["status"],
                        job["phase"],
                        int(job.get("progress", 0)),
                        json.dumps(job, ensure_ascii=False, allow_nan=False),
                        job["updated_at"],
                        job_id,
                        session_id,
                    ),
                )
        return job

    def get_research_jobs(self, session_id: str) -> list[dict]:
        self._require_session(session_id)
        migrated_jobs = []
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT id, data FROM research_jobs WHERE session_id=? ORDER BY created_at, id",
                (session_id,),
            ).fetchall()
            for row in rows:
                job, changed = self._migrate_research_job_gpa(json.loads(row["data"]))
                if changed:
                    db.execute(
                        "UPDATE research_jobs SET status=?, phase=?, progress=?, data=?, updated_at=? "
                        "WHERE id=? AND session_id=?",
                        (
                            job["status"],
                            job["phase"],
                            int(job.get("progress", 0)),
                            json.dumps(job, ensure_ascii=False, allow_nan=False),
                            job["updated_at"],
                            row["id"],
                            session_id,
                        ),
                    )
                migrated_jobs.append(job)
        return migrated_jobs

    def invalidate_research_jobs(self, session_id: str, current_revision: int) -> None:
        """Mark prior-revision jobs stale so they cannot be mistaken for current results."""
        self._require_session(session_id)
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT id, data FROM research_jobs WHERE session_id=? AND summary_revision<?",
                (session_id, current_revision),
            ).fetchall()
            for row in rows:
                stored = json.loads(row["data"])
                if stored.get("status") in {"stale", "failed"}:
                    continue
                stored.update(
                    {
                        "status": "stale",
                        "phase": "review",
                        "message": "已確認摘要變動，這份研究結果已失效。",
                        "updated_at": now,
                    }
                )
                db.execute(
                    "UPDATE research_jobs SET status='stale', phase='review', data=?, updated_at=? "
                    "WHERE id=? AND session_id=?",
                    (
                        json.dumps(stored, ensure_ascii=False),
                        now,
                        row["id"],
                        session_id,
                    ),
                )

    def get_shared_official_page(self, page_id: str) -> dict | None:
        """Return one public payload by id for a checked approval workflow."""
        with self._db() as db:
            row = db.execute(
                "SELECT * FROM shared_official_pages WHERE id=?", (page_id,)
            ).fetchone()
        if row is None or not is_usable_host_url(row["canonical_url"]):
            return None
        return self._shared_page_dict(row)

    def get_latest_shared_pages(self, school_id: str, topic_class: str | None = None) -> list[dict]:
        """Read public cache entries for proposal purposes; this grants no session access."""
        with self._db() as db:
            if topic_class is None:
                rows = db.execute(
                    "SELECT * FROM shared_official_pages WHERE school_id=? "
                    "ORDER BY fetched_at DESC, recorded_at DESC, id DESC",
                    (school_id,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM shared_official_pages WHERE school_id=? AND topic_class=? "
                    "ORDER BY fetched_at DESC, recorded_at DESC, id DESC",
                    (school_id, topic_class),
                ).fetchall()
        seen: set[tuple[str, str]] = set()
        pages = []
        for row in rows:
            key = (row["canonical_url"], row["topic_class"])
            if key not in seen:
                seen.add(key)
                pages.append(self._shared_page_dict(row))
        return [page for page in pages if is_usable_host_url(page["canonical_url"])]

    def get_candidate_source_proposal(
        self, session_id: str, candidate_id: str, canonical_url: str
    ) -> dict | None:
        """Fetch one pending page proposal tied to this reviewed candidate and session."""
        self._require_session(session_id)
        canonical_url = canonicalize_https_url(canonical_url)
        if not is_usable_host_url(canonical_url):
            return None
        with self._db() as db:
            self._require_reviewed_candidate_for_source(db, session_id, candidate_id)
            row = db.execute(
                "SELECT link.*, page.canonical_url FROM session_candidate_sources AS link "
                "JOIN shared_official_pages AS page ON page.id=link.page_id "
                "WHERE link.session_id=? AND link.candidate_id=? AND link.approval_status='pending' "
                "AND page.canonical_url=? ORDER BY page.fetched_at DESC, page.id DESC LIMIT 1",
                (session_id, candidate_id, canonical_url),
            ).fetchone()
        return dict(row) if row else None

    def reject_candidate_source(self, session_id: str, candidate_id: str, page_id: str) -> dict:
        """Reject a pending proposal without changing any other session's approval."""
        self._require_session(session_id)
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_reviewed_candidate_for_source(db, session_id, candidate_id)
            cursor = db.execute(
                "UPDATE session_candidate_sources SET approval_status='rejected', provenance=NULL, "
                "authorized_at=NULL, updated_at=? WHERE session_id=? AND candidate_id=? "
                "AND page_id=? AND approval_status='pending'",
                (now, session_id, candidate_id, page_id),
            )
            if cursor.rowcount == 0:
                raise ValueError("source proposal is not pending for this candidate")
            row = db.execute(
                "SELECT * FROM session_candidate_sources WHERE session_id=? AND candidate_id=? "
                "AND page_id=?",
                (session_id, candidate_id, page_id),
            ).fetchone()
        return self._candidate_source_dict(row)

    def save_shared_official_page(self, page: SharedOfficialPage | dict) -> dict:
        """Save or refresh one immutable public page version across sessions."""
        page_model = SharedOfficialPage.model_validate(page)
        with self._db() as db:
            db.execute(
                "INSERT INTO shared_official_pages(id, school_id, school_name, canonical_url, "
                "topic_class, content_hash, fetched_at, public_text, embedding_version, recorded_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(school_id, canonical_url, topic_class, content_hash, embedding_version) "
                "DO UPDATE SET fetched_at=MAX(shared_official_pages.fetched_at, excluded.fetched_at), "
                "school_name=excluded.school_name, public_text=excluded.public_text",
                (
                    page_model.id,
                    page_model.school_id,
                    page_model.school_name,
                    page_model.canonical_url,
                    page_model.topic_class,
                    page_model.content_hash,
                    page_model.fetched_at.isoformat(),
                    page_model.public_text,
                    page_model.embedding_version,
                    page_model.recorded_at.isoformat(),
                ),
            )
            row = db.execute(
                "SELECT * FROM shared_official_pages WHERE school_id=? AND canonical_url=? "
                "AND topic_class=? AND content_hash=? AND embedding_version=?",
                (
                    page_model.school_id,
                    page_model.canonical_url,
                    page_model.topic_class,
                    page_model.content_hash,
                    page_model.embedding_version,
                ),
            ).fetchone()
        return self._shared_page_dict(row)

    def link_candidate_source(self, source: SessionCandidateSource | dict) -> dict:
        """Record a pending or rejected proposal without granting access."""
        source_model = SessionCandidateSource.model_validate(source)
        if source_model.approval_status == "approved":
            raise ValueError(
                "approved sources require explicit source approval; use a dedicated approval method"
            )
        self._require_session(source_model.session_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_reviewed_candidate_for_source(
                db, source_model.session_id, source_model.candidate_id
            )
            page = db.execute(
                "SELECT id FROM shared_official_pages WHERE id=?", (source_model.page_id,)
            ).fetchone()
            if page is None:
                raise ValueError("shared official page does not exist")
            db.execute(
                "INSERT INTO session_candidate_sources(id, session_id, candidate_id, page_id, "
                "approval_status, provenance, authorized_at, updated_at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(session_id, candidate_id, page_id) DO UPDATE SET "
                "approval_status=excluded.approval_status, provenance=excluded.provenance, "
                "authorized_at=NULL, "
                "updated_at=excluded.updated_at",
                (
                    source_model.id,
                    source_model.session_id,
                    source_model.candidate_id,
                    source_model.page_id,
                    source_model.approval_status,
                    source_model.provenance,
                    None,
                    source_model.updated_at.isoformat(),
                ),
            )
            row = db.execute(
                "SELECT * FROM session_candidate_sources WHERE session_id=? AND candidate_id=? "
                "AND page_id=?",
                (source_model.session_id, source_model.candidate_id, source_model.page_id),
            ).fetchone()
        return self._candidate_source_dict(row)

    def confirm_candidate_source(
        self, session_id: str, candidate_id: str, page_id: str
    ) -> dict:
        """Record this session's explicit confirmation of one candidate/page pair."""
        return self._approve_candidate_source(
            session_id,
            candidate_id,
            page_id,
            provenance="session_user_confirmation",
        )

    def approve_candidate_source_from_pdf_url(
        self, session_id: str, candidate_id: str, page_id: str
    ) -> dict:
        """Approve only when the page URL matches this reviewed row's PDF hyperlink."""
        return self._approve_candidate_source(
            session_id,
            candidate_id,
            page_id,
            provenance="reviewed_pdf_url",
        )

    def _approve_candidate_source(
        self,
        session_id: str,
        candidate_id: str,
        page_id: str,
        *,
        provenance: SourceProvenance,
    ) -> dict:
        self._require_session(session_id)
        authorized_at = datetime.now(UTC)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            candidate_data = self._require_reviewed_candidate_for_source(
                db, session_id, candidate_id
            )
            page = db.execute(
                "SELECT id, canonical_url FROM shared_official_pages WHERE id=?",
                (page_id,),
            ).fetchone()
            if page is None:
                raise ValueError("shared official page does not exist")
            if not is_usable_host_url(page["canonical_url"]):
                raise ValueError("material portal URLs cannot be approved as host sources")
            if provenance == "reviewed_pdf_url":
                pdf_url = candidate_data.get("official_url")
                if not isinstance(pdf_url, str) or not pdf_url.strip():
                    raise ValueError("candidate has no official URL extracted from its PDF")
                try:
                    canonical_pdf_url = canonicalize_https_url(pdf_url)
                except ValueError as exc:
                    raise ValueError("candidate PDF URL is invalid") from exc
                if canonical_pdf_url != page["canonical_url"]:
                    raise ValueError("page URL does not match the reviewed PDF URL")

            source_model = SessionCandidateSource(
                session_id=session_id,
                candidate_id=candidate_id,
                page_id=page_id,
                approval_status="approved",
                provenance=provenance,
                authorized_at=authorized_at,
                updated_at=authorized_at,
            )
            db.execute(
                "INSERT INTO session_candidate_sources(id, session_id, candidate_id, page_id, "
                "approval_status, provenance, authorized_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(session_id, candidate_id, page_id) DO UPDATE SET "
                "approval_status=excluded.approval_status, provenance=excluded.provenance, "
                "authorized_at=excluded.authorized_at, updated_at=excluded.updated_at",
                (
                    source_model.id,
                    source_model.session_id,
                    source_model.candidate_id,
                    source_model.page_id,
                    source_model.approval_status,
                    source_model.provenance,
                    source_model.authorized_at.isoformat(),
                    source_model.updated_at.isoformat(),
                ),
            )
            row = db.execute(
                "SELECT * FROM session_candidate_sources WHERE session_id=? AND candidate_id=? "
                "AND page_id=?",
                (session_id, candidate_id, page_id),
            ).fetchone()
        return self._candidate_source_dict(row)

    @staticmethod
    def _require_reviewed_candidate_for_source(
        db: sqlite3.Connection, session_id: str, candidate_id: str
    ) -> dict:
        candidate = db.execute(
            "SELECT candidates.data, documents.analysis_status FROM candidates "
            "JOIN documents ON documents.id=candidates.document_id "
            "AND documents.session_id=candidates.session_id "
            "WHERE candidates.session_id=? AND candidates.id=?",
            (session_id, candidate_id),
        ).fetchone()
        if (
            candidate is None
            or candidate["analysis_status"] != "reviewed"
            or json.loads(candidate["data"]).get("home_reviewed") is not True
        ):
            raise ValueError("source can only be linked to a reviewed candidate in this session")
        return json.loads(candidate["data"])

    def get_usable_page(
        self,
        session_id: str,
        candidate_id: str,
        topic: PageTopic,
        now: datetime | None = None,
    ) -> dict | None:
        """Return only the current, fresh page approved for this reviewed candidate."""
        self._require_session(session_id)
        if topic not in PAGE_TOPIC_CLASSES:
            raise ValueError(f"unsupported page topic: {topic}")
        now = now or datetime.now(UTC)
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must include a timezone")
        now = now.astimezone(UTC)

        with self._db() as db:
            candidate = db.execute(
                "SELECT candidates.data, documents.analysis_status FROM candidates "
                "JOIN documents ON documents.id=candidates.document_id "
                "AND documents.session_id=candidates.session_id "
                "WHERE candidates.session_id=? AND candidates.id=?",
                (session_id, candidate_id),
            ).fetchone()
            if (
                candidate is None
                or candidate["analysis_status"] != "reviewed"
                or json.loads(candidate["data"]).get("home_reviewed") is not True
            ):
                return None
            candidate_data = json.loads(candidate["data"])
            approved_sources = db.execute(
                "SELECT DISTINCT page.id AS approved_page_id, page.school_id, "
                "page.canonical_url, page.topic_class, page.content_hash AS approved_content_hash, "
                "link.provenance, link.authorized_at "
                "FROM session_candidate_sources AS link "
                "JOIN shared_official_pages AS page ON page.id=link.page_id "
                "WHERE link.session_id=? AND link.candidate_id=? "
                "AND link.approval_status='approved' AND link.provenance IS NOT NULL "
                "AND link.authorized_at IS NOT NULL "
                "AND page.topic_class=?",
                (session_id, candidate_id, topic),
            ).fetchall()

            current_pages = []
            for source in approved_sources:
                if not is_usable_host_url(source["canonical_url"]):
                    continue
                if source["provenance"] == "reviewed_pdf_url":
                    pdf_url = candidate_data.get("official_url")
                    if not isinstance(pdf_url, str) or not pdf_url.strip():
                        continue
                    try:
                        if canonicalize_https_url(pdf_url) != source["canonical_url"]:
                            continue
                    except ValueError:
                        continue
                elif source["provenance"] != "session_user_confirmation":
                    continue
                row = db.execute(
                    "SELECT * FROM shared_official_pages WHERE school_id=? AND canonical_url=? "
                    "ORDER BY fetched_at DESC, recorded_at DESC, id DESC LIMIT 1",
                    (source["school_id"], source["canonical_url"]),
                ).fetchone()
                # Approval follows an exact fetched content version. A later read of the
                # same URL is usable only when its content hash is unchanged.
                if (
                    row is None
                    or row["content_hash"] != source["approved_content_hash"]
                    or row["topic_class"] != source["topic_class"]
                    or not row["public_text"].strip()
                ):
                    continue
                page_model = self._shared_page_model(row)
                max_age = (
                    timedelta(days=30)
                    if page_model.topic_class == "general"
                    else timedelta(hours=24)
                )
                age = now - page_model.fetched_at
                if timedelta(0) <= age <= max_age:
                    current_pages.append(page_model)

        if not current_pages:
            return None
        newest = max(current_pages, key=lambda page: (page.fetched_at, page.recorded_at, page.id))
        return newest.model_dump(mode="json")

    def get_usable_preference_pages(
        self, session_id: str, candidate_id: str, *, now: datetime | None = None
    ) -> list[dict]:
        """All current official pages approved for this reviewed candidate's preferences."""
        self._require_session(session_id)
        now = now or datetime.now(UTC)
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must include a timezone")
        now = now.astimezone(UTC)
        with self._db() as db:
            candidate = db.execute(
                "SELECT candidates.data, documents.analysis_status FROM candidates "
                "JOIN documents ON documents.id=candidates.document_id "
                "AND documents.session_id=candidates.session_id "
                "WHERE candidates.session_id=? AND candidates.id=?",
                (session_id, candidate_id),
            ).fetchone()
            if (
                candidate is None
                or candidate["analysis_status"] != "reviewed"
                or json.loads(candidate["data"]).get("home_reviewed") is not True
            ):
                return []
            candidate_data = json.loads(candidate["data"])
            approved = db.execute(
                "SELECT page.school_id, page.canonical_url, page.topic_class, "
                "page.content_hash, link.provenance FROM session_candidate_sources AS link "
                "JOIN shared_official_pages AS page ON page.id=link.page_id "
                "WHERE link.session_id=? AND link.candidate_id=? "
                "AND link.approval_status='approved' AND link.provenance IS NOT NULL "
                "AND link.authorized_at IS NOT NULL "
                "AND page.topic_class IN ('general', 'condition')",
                (session_id, candidate_id),
            ).fetchall()
            pages = {}
            for source in approved:
                if not is_usable_host_url(source["canonical_url"]):
                    continue
                if source["provenance"] == "reviewed_pdf_url":
                    pdf_url = candidate_data.get("official_url")
                    try:
                        if canonicalize_https_url(pdf_url) != source["canonical_url"]:
                            continue
                    except (ValueError, TypeError):
                        continue
                elif source["provenance"] != "session_user_confirmation":
                    continue
                latest = db.execute(
                    "SELECT * FROM shared_official_pages WHERE school_id=? AND canonical_url=? "
                    "ORDER BY fetched_at DESC, recorded_at DESC, id DESC LIMIT 1",
                    (source["school_id"], source["canonical_url"]),
                ).fetchone()
                if (
                    latest is None
                    or latest["content_hash"] != source["content_hash"]
                    or latest["topic_class"] != source["topic_class"]
                    or not latest["public_text"].strip()
                ):
                    continue
                page = self._shared_page_model(latest)
                max_age = timedelta(days=30) if page.topic_class == "general" else timedelta(hours=24)
                if timedelta(0) <= now - page.fetched_at <= max_age:
                    pages[page.id] = page.model_dump(mode="json")
        return list(pages.values())

    def get_shared_official_page_versions(
        self,
        school_id: str,
        canonical_url: str,
        topic_class: PageTopic,
    ) -> list[dict]:
        """List immutable versions for audit; this does not grant session access."""
        if topic_class not in PAGE_TOPIC_CLASSES:
            raise ValueError(f"unsupported page topic: {topic_class}")
        canonical_url = canonicalize_https_url(canonical_url)
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM shared_official_pages WHERE school_id=? AND canonical_url=? "
                "AND topic_class=? ORDER BY fetched_at, recorded_at, content_hash, embedding_version",
                (school_id, canonical_url, topic_class),
            ).fetchall()
        return [
            self._shared_page_dict(row)
            for row in rows
            if is_usable_host_url(row["canonical_url"])
        ]

    def get_session_candidate_sources(
        self, session_id: str, candidate_id: str | None = None
    ) -> list[dict]:
        """Return this session's source approvals without exposing page payloads."""
        self._require_session(session_id)
        with self._db() as db:
            if candidate_id is None:
                rows = db.execute(
                    "SELECT * FROM session_candidate_sources WHERE session_id=? "
                    "ORDER BY updated_at, id",
                    (session_id,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM session_candidate_sources WHERE session_id=? AND candidate_id=? "
                    "ORDER BY updated_at, id",
                    (session_id, candidate_id),
                ).fetchall()
        return [self._candidate_source_dict(row) for row in rows]

    @staticmethod
    def _shared_page_model(row: sqlite3.Row) -> SharedOfficialPage:
        data = dict(row)
        data.pop("created_at", None)
        return SharedOfficialPage.model_validate(data)

    @classmethod
    def _shared_page_dict(cls, row: sqlite3.Row) -> dict:
        return cls._shared_page_model(row).model_dump(mode="json")

    @staticmethod
    def _candidate_source_dict(row: sqlite3.Row) -> dict:
        return SessionCandidateSource.model_validate(dict(row)).model_dump(mode="json")

    @staticmethod
    def _normalize_candidate_url_fields(candidate: dict) -> dict:
        """Quarantine legacy material links stored in the official_url field."""
        url = candidate.get("official_url")
        if not isinstance(url, str) or not url.strip():
            return candidate
        link_kind = classify_candidate_link(url)
        if link_kind == "material_portal":
            candidate["material_url"] = candidate.get("material_url") or url
            candidate["official_url"] = None
        elif link_kind == "unsupported":
            candidate["official_url"] = None
        return candidate

    def _remove_session_uploads(self, session_id: str, paths: list[Path]) -> None:
        for path in paths:
            path.unlink(missing_ok=True)
        directory = self.upload_dir / session_id
        if directory.is_symlink():
            directory.unlink(missing_ok=True)
        elif directory.exists():
            shutil.rmtree(directory)

    def delete_session(self, session_id: str) -> None:
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM sessions WHERE id=?", (session_id,)
            ).fetchone() is None:
                raise KeyError("session not found")
            rows = db.execute(
                "SELECT path FROM documents WHERE session_id=?", (session_id,)
            ).fetchall()
            paths = [Path(row["path"]) for row in rows]
            db.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self._remove_session_uploads(session_id, paths)

    def cleanup_expired(self, max_age_hours: int = SESSION_TTL_HOURS) -> int:
        if max_age_hours < 0:
            raise ValueError("max_age_hours must be non-negative")

        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            expired = db.execute(
                "SELECT id FROM sessions "
                "WHERE datetime(created_at) <= datetime('now', ?)",
                (f"-{max_age_hours} hours",),
            ).fetchall()
            session_ids = [row["id"] for row in expired]
            if not session_ids:
                return 0

            placeholders = ",".join("?" for _ in session_ids)
            rows = db.execute(
                f"SELECT session_id, path FROM documents WHERE session_id IN ({placeholders})",
                session_ids,
            ).fetchall()
            paths_by_session: dict[str, list[Path]] = {session_id: [] for session_id in session_ids}
            for row in rows:
                paths_by_session[row["session_id"]].append(Path(row["path"]))
            db.execute(
                f"DELETE FROM sessions WHERE id IN ({placeholders})",
                session_ids,
            )
            for session_id in session_ids:
                self._remove_session_uploads(session_id, paths_by_session[session_id])
        return len(session_ids)
