"""SQLite index for imported school material, separate from session records."""

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from exangent.domain.living_cost import ExchangeRateSnapshot
from exangent.domain.school_identity import (
    SchoolMaterialIndex,
    country_code_for_label,
    normalize_identity_name,
)
from exangent.domain.school_information import SchoolFact, SchoolSource


class ExplorationConcurrencyError(RuntimeError):
    pass


class SchoolStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_material_index (
                    root_key TEXT NOT NULL,
                    relative_path TEXT NOT NULL,
                    country TEXT,
                    country_code TEXT,
                    school_name TEXT,
                    aliases TEXT NOT NULL,
                    identity_key TEXT,
                    source_type TEXT NOT NULL,
                    sha256 TEXT,
                    page_count INTEGER,
                    page_numbers TEXT NOT NULL,
                    data_year TEXT,
                    status TEXT NOT NULL,
                    message TEXT,
                    PRIMARY KEY(root_key, relative_path)
                )"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_school_material_identity "
                "ON school_material_index(identity_key, status, relative_path)"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_material_roots (
                    root_key TEXT PRIMARY KEY,
                    root_path TEXT NOT NULL,
                    registered_at TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_information_sources (
                    source_id TEXT PRIMARY KEY,
                    school_id TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    school_name TEXT NOT NULL DEFAULT '',
                    country TEXT NOT NULL DEFAULT '',
                    aliases TEXT NOT NULL DEFAULT '[]',
                    campus_name TEXT,
                    content_hash TEXT NOT NULL,
                    relative_path TEXT,
                    page_number INTEGER,
                    url TEXT,
                    title TEXT NOT NULL,
                    observed_at TEXT,
                    document_year TEXT,
                    valid_period TEXT
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_information_facts (
                    id TEXT PRIMARY KEY,
                    school_id TEXT NOT NULL,
                    field TEXT NOT NULL,
                    value TEXT NOT NULL,
                    excerpt TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_title TEXT NOT NULL,
                    source_url TEXT,
                    source_page INTEGER,
                    content_hash TEXT NOT NULL,
                    observed_at TEXT,
                    document_year TEXT,
                    valid_period TEXT,
                    status TEXT NOT NULL,
                    UNIQUE(source_id, field, value, excerpt)
                )"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_school_information_school "
                "ON school_information_facts(school_id, field, status)"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_public_search_attempts (
                    school_id TEXT PRIMARY KEY,
                    searched_on TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_information_gaps (
                    school_id TEXT NOT NULL,
                    code TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(school_id, code)
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_exchange_rate_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    saved_at TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_exploration_jobs (
                    job_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    version_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    data TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(session_id, version_key),
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_school_exploration_jobs_session "
                "ON school_exploration_jobs(session_id, created_at)"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_detail_research_jobs (
                    job_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    school_id TEXT NOT NULL,
                    version_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    data TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(session_id, school_id, version_key),
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_school_detail_jobs_session "
                "ON school_detail_research_jobs(session_id, school_id, created_at)"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_host_status (
                    session_id TEXT NOT NULL,
                    school_id TEXT NOT NULL,
                    data TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(session_id, school_id),
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_exploration_snapshots (
                    session_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    snapshot_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    data TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(session_id, job_id),
                    UNIQUE(session_id, snapshot_id),
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE,
                    FOREIGN KEY(job_id) REFERENCES school_exploration_jobs(job_id) ON DELETE CASCADE
                )"""
            )
            source_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(school_information_sources)")
            }
            for name, declaration in (
                ("school_name", "TEXT NOT NULL DEFAULT ''"),
                ("country", "TEXT NOT NULL DEFAULT ''"),
                ("aliases", "TEXT NOT NULL DEFAULT '[]'"),
                ("campus_name", "TEXT"),
            ):
                if name not in source_columns:
                    db.execute(f"ALTER TABLE school_information_sources ADD COLUMN {name} {declaration}")

    def replace_root_materials(self, root_key: str, items: list[SchoolMaterialIndex]) -> None:
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM school_material_index WHERE root_key=?", (root_key,))
            db.executemany(
                "INSERT INTO school_material_index(root_key,relative_path,country,country_code,"
                "school_name,aliases,identity_key,source_type,sha256,page_count,page_numbers,"
                "data_year,status,message) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        item.root_key,
                        item.relative_path,
                        item.country,
                        item.country_code,
                        item.school_name,
                        json.dumps(item.aliases, ensure_ascii=False),
                        item.identity_key,
                        item.source_type,
                        item.sha256,
                        item.page_count,
                        json.dumps(item.page_numbers),
                        item.data_year,
                        item.status,
                        item.message,
                    )
                    for item in items
                ],
            )

    def register_root(self, root_key: str, root_path: Path) -> None:
        resolved = Path(root_path).resolve(strict=True)
        with self._db() as db:
            db.execute(
                "INSERT INTO school_material_roots(root_key,root_path,registered_at) VALUES (?,?,?) "
                "ON CONFLICT(root_key) DO UPDATE SET root_path=excluded.root_path, "
                "registered_at=excluded.registered_at",
                (root_key, str(resolved), datetime.now(UTC).isoformat()),
            )

    def material_root(self, root_key: str) -> Path | None:
        with self._db() as db:
            row = db.execute(
                "SELECT root_path FROM school_material_roots WHERE root_key=?", (root_key,)
            ).fetchone()
        return Path(row["root_path"]) if row else None

    def get_material(self, identity_key: str, relative_path: str) -> SchoolMaterialIndex | None:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM school_material_index WHERE identity_key=? AND relative_path=? "
                "AND status='indexed'",
                (identity_key, relative_path),
            ).fetchall()
        if len(rows) != 1:
            return None
        return self._to_index(rows[0])

    def save_school_information(self, source: SchoolSource, facts: list[SchoolFact]) -> None:
        observed_at = source.observed_at.isoformat() if source.observed_at else None
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """INSERT OR REPLACE INTO school_information_sources(
                    source_id,school_id,source_type,school_name,country,aliases,campus_name,
                    content_hash,relative_path,page_number,url,title,observed_at,document_year,valid_period
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    source.source_id,
                    source.school_id,
                    source.source_type,
                    source.school_name,
                    source.country,
                    json.dumps(source.aliases, ensure_ascii=False),
                    source.campus_name,
                    source.content_hash,
                    source.relative_path,
                    source.page_number,
                    source.url,
                    source.title,
                    observed_at,
                    source.document_year,
                    source.valid_period,
                ),
            )
            db.execute(
                "DELETE FROM school_information_facts WHERE source_id=?", (source.source_id,)
            )
            db.executemany(
                """INSERT OR IGNORE INTO school_information_facts(
                    id,school_id,field,value,excerpt,source_id,source_type,source_title,
                    source_url,source_page,content_hash,observed_at,document_year,valid_period,status
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (
                        fact.id,
                        fact.school_id,
                        fact.field,
                        fact.value,
                        fact.excerpt,
                        fact.source_id,
                        fact.source_type,
                        fact.source_title,
                        fact.source_url,
                        fact.source_page,
                        fact.content_hash,
                        fact.observed_at.isoformat() if fact.observed_at else None,
                        fact.document_year,
                        fact.valid_period,
                        fact.status,
                    )
                    for fact in facts
                ],
            )

    def list_school_information_facts(self, school_id: str) -> list[SchoolFact]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM school_information_facts WHERE school_id=? ORDER BY field, id",
                (school_id,),
            ).fetchall()
        return [
            SchoolFact(
                id=row["id"],
                school_id=row["school_id"],
                field=row["field"],
                value=row["value"],
                excerpt=row["excerpt"],
                source_id=row["source_id"],
                source_type=row["source_type"],
                source_title=row["source_title"],
                source_url=row["source_url"],
                source_page=row["source_page"],
                content_hash=row["content_hash"],
                observed_at=date.fromisoformat(row["observed_at"]) if row["observed_at"] else None,
                document_year=row["document_year"],
                valid_period=row["valid_period"],
                status=row["status"],
            )
            for row in rows
        ]

    def list_school_information_sources(self, school_id: str) -> list[SchoolSource]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM school_information_sources WHERE school_id=? ORDER BY source_id",
                (school_id,),
            ).fetchall()
        return [
            SchoolSource(
                source_id=row["source_id"],
                source_type=row["source_type"],
                school_id=row["school_id"],
                school_name=row["school_name"] or school_id,
                country=row["country"] or "unknown",
                aliases=json.loads(row["aliases"]),
                campus_name=row["campus_name"],
                content_hash=row["content_hash"],
                relative_path=row["relative_path"],
                page_number=row["page_number"],
                url=row["url"],
                title=row["title"],
                observed_at=date.fromisoformat(row["observed_at"]) if row["observed_at"] else None,
                document_year=row["document_year"],
                valid_period=row["valid_period"],
            )
            for row in rows
        ]

    def set_school_information_gap(self, school_id: str, code: str, detail: str) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO school_information_gaps(school_id,code,detail,updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(school_id,code) DO UPDATE SET detail=excluded.detail, updated_at=excluded.updated_at",
                (school_id, code, detail, datetime.now(UTC).isoformat()),
            )

    def clear_school_information_gap(self, school_id: str, code: str | None = None) -> None:
        with self._db() as db:
            if code is None:
                db.execute("DELETE FROM school_information_gaps WHERE school_id=?", (school_id,))
            else:
                db.execute(
                    "DELETE FROM school_information_gaps WHERE school_id=? AND code=?",
                    (school_id, code),
                )

    def clear_school_information_source_gaps(self, school_id: str, source_id: str) -> None:
        prefixes = (
            "source_school_mismatch",
            "source_unavailable",
            "source_empty",
            "source_not_relevant",
            "extractor_unavailable",
            "no_verified_facts",
            "fact_storage_failed",
        )
        with self._db() as db:
            db.executemany(
                "DELETE FROM school_information_gaps WHERE school_id=? AND code=?",
                [(school_id, f"{prefix}:{source_id}") for prefix in prefixes],
            )

    def list_school_information_gaps(self, school_id: str) -> list[str]:
        with self._db() as db:
            rows = db.execute(
                "SELECT detail FROM school_information_gaps WHERE school_id=? ORDER BY code",
                (school_id,),
            ).fetchall()
        return [str(row["detail"]) for row in rows]

    def last_public_search_attempt(self, school_id: str) -> date | None:
        with self._db() as db:
            row = db.execute(
                "SELECT searched_on FROM school_public_search_attempts WHERE school_id=?",
                (school_id,),
            ).fetchone()
        return date.fromisoformat(row["searched_on"]) if row else None

    def record_public_search_attempt(self, school_id: str, searched_on: date) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO school_public_search_attempts(school_id,searched_on) VALUES (?,?) "
                "ON CONFLICT(school_id) DO UPDATE SET searched_on=excluded.searched_on",
                (school_id, searched_on.isoformat()),
            )

    def has_retryable_school_information_gap(self, school_id: str) -> bool:
        with self._db() as db:
            rows = db.execute(
                "SELECT code,detail FROM school_information_gaps WHERE school_id=?",
                (school_id,),
            ).fetchall()
        return any(
            row["code"].startswith(("extractor_unavailable:", "fact_storage_failed:"))
            or (
                row["code"].startswith("source_unavailable:")
                and any(code in row["detail"] for code in ("network_error", "timeout", "dns_error", "HTTP 429", "HTTP 5"))
            )
            for row in rows
        )

    def has_school_research_failure(self, school_id: str) -> bool:
        with self._db() as db:
            rows = db.execute(
                "SELECT code FROM school_information_gaps WHERE school_id=?",
                (school_id,),
            ).fetchall()
        return any(
            row["code"] == "public_search_unavailable"
            or row["code"].startswith(("extractor_unavailable:", "fact_storage_failed:"))
            for row in rows
        ) or self.has_retryable_school_information_gap(school_id)

    def save_exchange_rate_snapshot(self, snapshot: ExchangeRateSnapshot) -> str:
        """Persist a dated exchange-rate payload as an immutable version."""
        snapshot = ExchangeRateSnapshot.model_validate(snapshot)
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO school_exchange_rate_snapshots(snapshot_id,payload,saved_at) "
                "VALUES (?,?,?)",
                (
                    snapshot.snapshot_id,
                    json.dumps(snapshot.model_dump(mode="json"), ensure_ascii=False, sort_keys=True),
                    datetime.now(UTC).isoformat(),
                ),
            )
        return snapshot.snapshot_id

    def get_exchange_rate_snapshot(self, snapshot_id: str) -> ExchangeRateSnapshot | None:
        with self._db() as db:
            row = db.execute(
                "SELECT payload FROM school_exchange_rate_snapshots WHERE snapshot_id=?",
                (snapshot_id,),
            ).fetchone()
        return ExchangeRateSnapshot.model_validate(json.loads(row["payload"])) if row else None

    def latest_exchange_rate_snapshot(self) -> ExchangeRateSnapshot | None:
        with self._db() as db:
            row = db.execute(
                "SELECT payload FROM school_exchange_rate_snapshots ORDER BY saved_at DESC LIMIT 1"
            ).fetchone()
        return ExchangeRateSnapshot.model_validate(json.loads(row["payload"])) if row else None

    def create_exploration_job(
        self, session_id: str, version_key: str, data: dict
    ) -> tuple[dict, bool]:
        now = datetime.now(UTC).isoformat()
        job_id = str(uuid4())
        stored = {
            **data,
            "job_id": job_id,
            "version_key": version_key,
            "created_at": now,
            "updated_at": now,
        }
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT data FROM school_exploration_jobs WHERE session_id=? AND version_key=?",
                (session_id, version_key),
            ).fetchone()
            if existing is not None:
                return json.loads(existing["data"]), False
            db.execute(
                "INSERT INTO school_exploration_jobs(job_id,session_id,version_key,status,data,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    job_id,
                    session_id,
                    version_key,
                    stored.get("status", "queued"),
                    json.dumps(stored, ensure_ascii=False, allow_nan=False),
                    now,
                    now,
                ),
            )
        return stored, True

    def get_exploration_job(self, session_id: str, job_id: str) -> dict:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM school_exploration_jobs WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            ).fetchone()
        if row is None:
            raise KeyError("exploration job not found")
        return json.loads(row["data"])

    def get_exploration_job_by_version(self, session_id: str, version_key: str) -> dict | None:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM school_exploration_jobs WHERE session_id=? AND version_key=?",
                (session_id, version_key),
            ).fetchone()
        return json.loads(row["data"]) if row else None

    def restart_stale_exploration_job(
        self, session_id: str, job_id: str, version_key: str, data: dict
    ) -> dict:
        """Reuse a stale version row after the user restores the exact same inputs."""
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT status FROM school_exploration_jobs WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            ).fetchone()
            if row is None:
                raise KeyError("exploration job not found")
            if row["status"] != "stale":
                raise ExplorationConcurrencyError("exploration job is no longer stale")
            restarted = {
                **data,
                "job_id": job_id,
                "version_key": version_key,
                "created_at": now,
                "updated_at": now,
            }
            db.execute(
                "DELETE FROM school_exploration_snapshots WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            )
            db.execute(
                "UPDATE school_exploration_jobs SET status='queued',data=?,created_at=?,updated_at=? "
                "WHERE session_id=? AND job_id=?",
                (
                    json.dumps(restarted, ensure_ascii=False, allow_nan=False),
                    now,
                    now,
                    session_id,
                    job_id,
                ),
            )
        return restarted

    def latest_exploration_job(self, session_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM school_exploration_jobs WHERE session_id=? "
                "ORDER BY created_at DESC, job_id DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        return json.loads(row["data"]) if row else None

    def create_detail_research_job(
        self, session_id: str, school_id: str, version_key: str, data: dict
    ) -> tuple[dict, bool]:
        now = datetime.now(UTC).isoformat()
        job_id = str(uuid4())
        stored = {
            **data,
            "job_id": job_id,
            "session_id": session_id,
            "school_id": school_id,
            "version_key": version_key,
            "created_at": now,
            "updated_at": now,
        }
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT data FROM school_detail_research_jobs "
                "WHERE session_id=? AND school_id=? AND version_key=?",
                (session_id, school_id, version_key),
            ).fetchone()
            if existing is not None:
                return json.loads(existing["data"]), False
            db.execute(
                "INSERT INTO school_detail_research_jobs(job_id,session_id,school_id,version_key,status,data,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    job_id,
                    session_id,
                    school_id,
                    version_key,
                    stored.get("status", "queued"),
                    json.dumps(stored, ensure_ascii=False, allow_nan=False),
                    now,
                    now,
                ),
            )
        return stored, True

    def get_detail_research_job(self, session_id: str, school_id: str, job_id: str) -> dict:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM school_detail_research_jobs "
                "WHERE session_id=? AND school_id=? AND job_id=?",
                (session_id, school_id, job_id),
            ).fetchone()
        if row is None:
            raise KeyError("school detail research job not found")
        return json.loads(row["data"])

    def get_detail_research_job_by_version(
        self, session_id: str, school_id: str, version_key: str
    ) -> dict | None:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM school_detail_research_jobs "
                "WHERE session_id=? AND school_id=? AND version_key=?",
                (session_id, school_id, version_key),
            ).fetchone()
        return json.loads(row["data"]) if row else None

    def latest_detail_research_job(self, session_id: str, school_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM school_detail_research_jobs "
                "WHERE session_id=? AND school_id=? "
                "ORDER BY created_at DESC, job_id DESC LIMIT 1",
                (session_id, school_id),
            ).fetchone()
        return json.loads(row["data"]) if row else None

    def claim_detail_research_job(self, session_id: str, school_id: str, job_id: str) -> bool:
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT data,status FROM school_detail_research_jobs "
                "WHERE session_id=? AND school_id=? AND job_id=?",
                (session_id, school_id, job_id),
            ).fetchone()
            if row is None:
                raise KeyError("school detail research job not found")
            if row["status"] != "queued":
                return False
            data = json.loads(row["data"])
            data.update({"status": "running", "phase": "research", "updated_at": now})
            db.execute(
                "UPDATE school_detail_research_jobs SET status='running',data=?,updated_at=? "
                "WHERE session_id=? AND school_id=? AND job_id=?",
                (json.dumps(data, ensure_ascii=False, allow_nan=False), now, session_id, school_id, job_id),
            )
        return True

    def update_detail_research_job(
        self, session_id: str, school_id: str, job_id: str, updates: dict
    ) -> dict:
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT data FROM school_detail_research_jobs "
                "WHERE session_id=? AND school_id=? AND job_id=?",
                (session_id, school_id, job_id),
            ).fetchone()
            if row is None:
                raise KeyError("school detail research job not found")
            previous = json.loads(row["data"])
            stored = {**previous, **updates, "updated_at": now}
            db.execute(
                "UPDATE school_detail_research_jobs SET status=?,data=?,updated_at=? "
                "WHERE session_id=? AND school_id=? AND job_id=?",
                (
                    stored.get("status", "queued"),
                    json.dumps(stored, ensure_ascii=False, allow_nan=False),
                    now,
                    session_id,
                    school_id,
                    job_id,
                ),
            )
        return stored

    def save_host_status(self, session_id: str, school_id: str, data: dict) -> dict:
        now = datetime.now(UTC).isoformat()
        stored = {**data, "school_id": school_id, "updated_at": now}
        with self._db() as db:
            db.execute(
                "INSERT INTO school_host_status(session_id,school_id,data,updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(session_id,school_id) DO UPDATE SET data=excluded.data,updated_at=excluded.updated_at",
                (session_id, school_id, json.dumps(stored, ensure_ascii=False, allow_nan=False), now),
            )
        return stored

    def get_host_status(self, session_id: str, school_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM school_host_status WHERE session_id=? AND school_id=?",
                (session_id, school_id),
            ).fetchone()
        return json.loads(row["data"]) if row else None

    def claim_exploration_job(self, session_id: str, job_id: str) -> bool:
        current_time = datetime.now(UTC)
        now = current_time.isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT data FROM school_exploration_jobs WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            ).fetchone()
            if row is None:
                raise KeyError("exploration job not found")
            data = json.loads(row["data"])
            lease_until = data.get("lease_until")
            lease_expired = lease_until is None or datetime.fromisoformat(lease_until) <= current_time
            if data.get("status") != "queued" and not (
                data.get("status") == "running" and lease_expired
            ):
                return False
            data.update({
                "status": "running", "phase": "research", "updated_at": now,
                "lease_token": str(uuid4()),
                "lease_until": (current_time + timedelta(minutes=5)).isoformat(),
            })
            db.execute(
                "UPDATE school_exploration_jobs SET status='running',data=?,updated_at=? "
                "WHERE session_id=? AND job_id=?",
                (json.dumps(data, ensure_ascii=False, allow_nan=False), now, session_id, job_id),
            )
        return True

    def update_exploration_job(
        self, session_id: str, job_id: str, updates: dict, *, lease_token: str | None = None
    ) -> dict:
        current_time = datetime.now(UTC)
        now = current_time.isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT data FROM school_exploration_jobs WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            ).fetchone()
            if row is None:
                raise KeyError("exploration job not found")
            previous = json.loads(row["data"])
            if lease_token is not None and previous.get("lease_token") != lease_token:
                raise ExplorationConcurrencyError("Exploration worker lease changed.")
            if previous.get("status") == "stale" and updates.get("status") != "stale":
                return previous
            stored = {**previous, **updates, "job_id": job_id, "updated_at": now}
            if lease_token is not None:
                stored["lease_until"] = (current_time + timedelta(minutes=5)).isoformat()
            db.execute(
                "UPDATE school_exploration_jobs SET status=?,data=?,updated_at=? "
                "WHERE session_id=? AND job_id=?",
                (
                    stored.get("status", "queued"),
                    json.dumps(stored, ensure_ascii=False, allow_nan=False),
                    now,
                    session_id,
                    job_id,
                ),
            )
        return stored

    def save_exploration_snapshot(
        self,
        session_id: str,
        job_id: str,
        snapshot_id: str,
        data: dict,
        *,
        expected_revision: int | None = None,
        lease_token: str | None = None,
    ) -> dict:
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if lease_token is not None:
                worker = db.execute(
                    "SELECT data FROM school_exploration_jobs WHERE session_id=? AND job_id=?",
                    (session_id, job_id),
                ).fetchone()
                if worker is None or json.loads(worker["data"]).get("lease_token") != lease_token:
                    raise ExplorationConcurrencyError("Exploration worker lease changed.")
            row = db.execute(
                "SELECT snapshot_id,revision,data FROM school_exploration_snapshots "
                "WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            ).fetchone()
            if row is None:
                if expected_revision not in (None, -1):
                    raise ExplorationConcurrencyError("exploration snapshot revision changed")
                revision = 0
                created_at = now
            else:
                if expected_revision is not None and int(row["revision"]) != expected_revision:
                    raise ExplorationConcurrencyError("exploration snapshot revision changed")
                revision = int(row["revision"]) + 1
                created_at = db.execute(
                    "SELECT created_at FROM school_exploration_snapshots WHERE session_id=? AND job_id=?",
                    (session_id, job_id),
                ).fetchone()["created_at"]
            stored = {
                **data,
                "snapshot_id": snapshot_id,
                "revision": revision,
                "created_at": created_at,
                "updated_at": now,
            }
            db.execute(
                "INSERT INTO school_exploration_snapshots(session_id,job_id,snapshot_id,revision,data,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(session_id,job_id) DO UPDATE SET "
                "snapshot_id=excluded.snapshot_id, revision=excluded.revision, data=excluded.data, updated_at=excluded.updated_at",
                (
                    session_id,
                    job_id,
                    snapshot_id,
                    revision,
                    json.dumps(stored, ensure_ascii=False, allow_nan=False),
                    created_at,
                    now,
                ),
            )
        return stored

    def get_exploration_snapshot(self, session_id: str, job_id: str) -> dict:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM school_exploration_snapshots WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            ).fetchone()
        if row is None:
            raise KeyError("exploration snapshot not found")
        return json.loads(row["data"])

    def update_exploration_weights(
        self,
        session_id: str,
        job_id: str,
        *,
        snapshot_id: str,
        expected_revision: int,
        weights: dict[str, int],
        ranking: dict,
    ) -> dict:
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT snapshot_id,revision,data FROM school_exploration_snapshots "
                "WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            ).fetchone()
            if (
                row is None
                or row["snapshot_id"] != snapshot_id
                or int(row["revision"]) != expected_revision
            ):
                raise ExplorationConcurrencyError("exploration snapshot or revision changed")
            stored = json.loads(row["data"])
            stored.update(
                {
                    "weights": weights,
                    "ranking": ranking,
                    "revision": expected_revision + 1,
                    "updated_at": now,
                }
            )
            db.execute(
                "UPDATE school_exploration_snapshots SET revision=?,data=?,updated_at=? "
                "WHERE session_id=? AND job_id=?",
                (
                    expected_revision + 1,
                    json.dumps(stored, ensure_ascii=False, allow_nan=False),
                    now,
                    session_id,
                    job_id,
                ),
            )
        return stored

    def list_materials(self, identity_key: str) -> list[SchoolMaterialIndex]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM school_material_index WHERE identity_key=? AND status='indexed' "
                "ORDER BY data_year DESC, relative_path",
                (identity_key,),
            ).fetchall()
        return [self._to_index(row) for row in rows]

    def find_materials(self, country: str, school_alias: str) -> list[SchoolMaterialIndex]:
        """Resolve only an exact normalized school alias within the requested country."""
        country_code = country_code_for_label(country)
        school_key = normalize_identity_name(school_alias)
        if not country_code or not school_key:
            return []
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM school_material_index WHERE country_code=? AND status='indexed' "
                "ORDER BY relative_path",
                (country_code,),
            ).fetchall()
        matches = []
        for row in rows:
            item = self._to_index(row)
            names = [item.school_name or "", *item.aliases]
            if any(normalize_identity_name(name) == school_key for name in names):
                matches.append(item)
        return matches

    def list_root_materials(self, root_key: str) -> list[SchoolMaterialIndex]:
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM school_material_index WHERE root_key=? ORDER BY relative_path",
                (root_key,),
            ).fetchall()
        return [self._to_index(row) for row in rows]

    @staticmethod
    def _to_index(row: sqlite3.Row) -> SchoolMaterialIndex:
        return SchoolMaterialIndex(
            root_key=row["root_key"],
            relative_path=row["relative_path"],
            country=row["country"],
            country_code=row["country_code"],
            school_name=row["school_name"],
            aliases=json.loads(row["aliases"]),
            identity_key=row["identity_key"],
            source_type=row["source_type"],
            sha256=row["sha256"],
            page_count=row["page_count"],
            page_numbers=json.loads(row["page_numbers"]),
            data_year=row["data_year"],
            status=row["status"],
            message=row["message"],
        )

    def _db(self):
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return _ConnectionContext(connection)


class _ConnectionContext:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, exc_type, exc, traceback):
        if exc_type is None:
            self.connection.commit()
        else:
            self.connection.rollback()
        self.connection.close()
