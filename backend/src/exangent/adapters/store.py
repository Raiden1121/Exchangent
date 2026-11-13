import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


class DocumentQuotaError(Exception):
    def __init__(self, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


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
            raise

    def get_documents(self, session_id: str) -> list[dict]:
        self._require_session(session_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT id, filename, sha256, page_count, analysis_status, review_issues, "
                "extracted_text, home_requirements, rule_drafting_status, review_revision, created_at "
                "FROM documents "
                "WHERE session_id=? ORDER BY created_at, id",
                (session_id,),
            ).fetchall()
        documents = [dict(row) for row in rows]
        for document in documents:
            document["review_issues"] = json.loads(document["review_issues"])
            document["home_requirements"] = json.loads(document["home_requirements"])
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
        with self._db() as db:
            db.execute(
                "INSERT INTO profiles(session_id, data) VALUES (?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET data=excluded.data",
                (session_id, json.dumps(profile, ensure_ascii=False)),
            )

    def get_profile(self, session_id: str) -> dict | None:
        self._require_session(session_id)
        with self._db() as db:
            row = db.execute("SELECT data FROM profiles WHERE session_id=?", (session_id,)).fetchone()
        return json.loads(row["data"]) if row else None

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
    ) -> None:
        self._require_session(session_id)
        with self._db() as db:
            cursor = db.execute(
                "UPDATE documents SET analysis_status=?, review_issues=?, "
                "extracted_text=COALESCE(?, extracted_text), "
                "home_requirements=COALESCE(?, home_requirements), "
                "rule_drafting_status=COALESCE(?, rule_drafting_status) "
                "WHERE session_id=? AND id=?",
                (
                    status,
                    json.dumps(review_issues, ensure_ascii=False),
                    extracted_text,
                    json.dumps(home_requirements, ensure_ascii=False)
                    if home_requirements is not None
                    else None,
                    rule_drafting_status,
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
        return [json.loads(row["data"]) for row in rows]

    def delete_session(self, session_id: str) -> None:
        self._require_session(session_id)
        paths = [self.document_path(session_id, doc["id"]) for doc in self.get_documents(session_id)]
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE id=?", (session_id,))
        for path in paths:
            path.unlink(missing_ok=True)
        directory = self.upload_dir / session_id
        if directory.exists():
            directory.rmdir()

    def cleanup_expired(self, max_age_hours: int = 24) -> int:
        if max_age_hours < 0:
            raise ValueError("max_age_hours must be non-negative")

        with self._db() as db:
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
                f"SELECT path FROM documents WHERE session_id IN ({placeholders})",
                session_ids,
            ).fetchall()
            paths = [Path(row["path"]) for row in rows]
            db.execute(
                f"DELETE FROM sessions WHERE id IN ({placeholders})",
                session_ids,
            )

        for path in paths:
            path.unlink(missing_ok=True)
        for session_id in session_ids:
            directory = self.upload_dir / session_id
            if directory.exists():
                directory.rmdir()
        return len(session_ids)
