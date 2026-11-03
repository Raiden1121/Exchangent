import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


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

    def add_document(self, session_id: str, filename: str, content: bytes) -> dict:
        self._require_session(session_id)
        digest = hashlib.sha256(content).hexdigest()
        with self._db() as db:
            existing = db.execute(
                "SELECT id, filename, sha256 FROM documents WHERE session_id=? AND sha256=?",
                (session_id, digest),
            ).fetchone()
            if existing:
                return dict(existing)
            document_id = str(uuid4())
            directory = self.upload_dir / session_id
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / f"{document_id}.pdf"
            path.write_bytes(content)
            db.execute(
                "INSERT INTO documents(id, session_id, filename, sha256, path) VALUES (?,?,?,?,?)",
                (document_id, session_id, Path(filename).name, digest, str(path)),
            )
            return {"id": document_id, "filename": Path(filename).name, "sha256": digest}

    def get_documents(self, session_id: str) -> list[dict]:
        self._require_session(session_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT id, filename, sha256, created_at FROM documents WHERE session_id=? ORDER BY created_at, id",
                (session_id,),
            ).fetchall()
        return [dict(row) for row in rows]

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

    def get_candidates(self, session_id: str) -> list[dict]:
        self._require_session(session_id)
        with self._db() as db:
            rows = db.execute(
                "SELECT data FROM candidates WHERE session_id=? ORDER BY rowid", (session_id,)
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
