"""SQLite index for imported school material, separate from session records."""

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from exangent.domain.city_cost_index import CityCostIndex
from exangent.domain.living_cost import ExchangeRateSnapshot
from exangent.domain.school_identity import (
    SchoolMaterialIndex,
    country_code_for_label,
    normalize_identity_name,
)
from exangent.domain.school_information import SchoolFact, SchoolSource
from exangent.domain.school_summary import SchoolSummaryResult


class ExplorationConcurrencyError(RuntimeError):
    pass


class SchoolSelectionError(RuntimeError):
    pass


def is_failed_detail_research_job(job: dict) -> bool:
    return job.get("status") == "failed" or (
        job.get("status") == "partial"
        and any(isinstance(gap, str) and gap.startswith("深入研究失敗：")
                for gap in job.get("gaps", []))
    )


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
                    city_name TEXT,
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
                    excerpt_zh_hant TEXT,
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
            fact_columns = {row["name"] for row in db.execute("PRAGMA table_info(school_information_facts)")}
            if "excerpt_zh_hant" not in fact_columns:
                db.execute("ALTER TABLE school_information_facts ADD COLUMN excerpt_zh_hant TEXT")
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_public_search_attempts (
                    school_id TEXT PRIMARY KEY,
                    searched_on TEXT NOT NULL,
                    pipeline_version INTEGER NOT NULL DEFAULT 0
                )"""
            )
            search_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(school_public_search_attempts)")
            }
            if "pipeline_version" not in search_columns:
                db.execute(
                    "ALTER TABLE school_public_search_attempts "
                    "ADD COLUMN pipeline_version INTEGER NOT NULL DEFAULT 0"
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
                """CREATE TABLE IF NOT EXISTS school_information_summaries (
                    school_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    prompt_version INTEGER NOT NULL,
                    data TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(school_id, fingerprint, prompt_version)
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
                """CREATE TABLE IF NOT EXISTS school_exploration_activities (
                    job_id TEXT NOT NULL,
                    school_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(job_id, school_id, stage),
                    FOREIGN KEY(job_id) REFERENCES school_exploration_jobs(job_id) ON DELETE CASCADE
                )"""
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
                """CREATE TABLE IF NOT EXISTS school_detail_selections (
                    session_id TEXT PRIMARY KEY,
                    selection_version TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    school_ids TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS school_detail_messages (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    school_id TEXT NOT NULL,
                    data_version TEXT NOT NULL,
                    role TEXT NOT NULL,
                    data TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_school_detail_messages_scope "
                "ON school_detail_messages(session_id, school_id, data_version, created_at)"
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
            db.execute(
                """CREATE TABLE IF NOT EXISTS city_cost_indexes (
                    city_key TEXT NOT NULL,
                    metric TEXT NOT NULL,
                    period TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    data TEXT NOT NULL,
                    PRIMARY KEY(city_key, metric, period, provider)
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
                ("city_name", "TEXT"),
            ):
                if name not in source_columns:
                    db.execute(f"ALTER TABLE school_information_sources ADD COLUMN {name} {declaration}")

    def save_city_index(self, index: CityCostIndex) -> None:
        city_key = f"{normalize_identity_name(index.country)}:{normalize_identity_name(index.city)}"
        with self._db() as db:
            db.execute(
                "INSERT INTO city_cost_indexes(city_key,metric,period,provider,data) VALUES (?,?,?,?,?) "
                "ON CONFLICT(city_key,metric,period,provider) DO UPDATE SET data=excluded.data",
                (city_key, index.metric, index.period, index.provider,
                 index.model_dump_json()),
            )

    def get_city_index(self, country: str, city: str) -> CityCostIndex | None:
        city_key = f"{normalize_identity_name(country)}:{normalize_identity_name(city)}"
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM city_cost_indexes WHERE city_key=? "
                "ORDER BY period DESC LIMIT 1", (city_key,),
            ).fetchone()
        return CityCostIndex.model_validate_json(row["data"]) if row else None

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
                    source_id,school_id,source_type,school_name,country,aliases,campus_name,city_name,
                    content_hash,relative_path,page_number,url,title,observed_at,document_year,valid_period
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    source.source_id,
                    source.school_id,
                    source.source_type,
                    source.school_name,
                    source.country,
                    json.dumps(source.aliases, ensure_ascii=False),
                    source.campus_name,
                    source.city_name,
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
                    id,school_id,field,value,excerpt,excerpt_zh_hant,source_id,source_type,source_title,
                    source_url,source_page,content_hash,observed_at,document_year,valid_period,status
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (
                        fact.id,
                        fact.school_id,
                        fact.field,
                        fact.value,
                        fact.excerpt,
                        fact.excerpt_zh_hant,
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
                excerpt_zh_hant=row["excerpt_zh_hant"],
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

    def update_fact_translation(self, fact_id: str, original_excerpt: str, translated: str) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE school_information_facts SET excerpt_zh_hant=? "
                "WHERE id=? AND excerpt=? AND excerpt_zh_hant IS NULL",
                (translated, fact_id, original_excerpt),
            )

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
                city_name=row["city_name"],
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

    def get_school_summary(
        self, school_id: str, fingerprint: str, prompt_version: int
    ) -> SchoolSummaryResult | None:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM school_information_summaries "
                "WHERE school_id=? AND fingerprint=? AND prompt_version=?",
                (school_id, fingerprint, prompt_version),
            ).fetchone()
        return SchoolSummaryResult.model_validate_json(row["data"]) if row else None

    def list_recent_school_summaries(
        self, school_id: str, prompt_version: int, *, limit: int = 10
    ) -> list[SchoolSummaryResult]:
        with self._db() as db:
            rows = db.execute(
                "SELECT data FROM school_information_summaries "
                "WHERE school_id=? AND prompt_version=? "
                "ORDER BY updated_at DESC, rowid DESC LIMIT ?",
                (school_id, prompt_version, limit),
            ).fetchall()
        return [SchoolSummaryResult.model_validate_json(row["data"]) for row in rows]

    def save_school_summary(
        self, school_id: str, prompt_version: int, summary: SchoolSummaryResult
    ) -> None:
        with self._db() as db:
            db.execute(
                "INSERT OR REPLACE INTO school_information_summaries"
                "(school_id,fingerprint,prompt_version,data,updated_at) VALUES (?,?,?,?,?)",
                (school_id, summary.fingerprint, prompt_version,
                 summary.model_dump_json(), datetime.now(UTC).isoformat()),
            )

    def last_public_search_attempt(
        self, school_id: str, *, pipeline_version: int | None = None
    ) -> date | None:
        with self._db() as db:
            row = db.execute(
                "SELECT searched_on,pipeline_version FROM school_public_search_attempts WHERE school_id=?",
                (school_id,),
            ).fetchone()
        if row and pipeline_version is not None and row["pipeline_version"] != pipeline_version:
            return None
        return date.fromisoformat(row["searched_on"]) if row else None

    def record_public_search_attempt(
        self, school_id: str, searched_on: date, *, pipeline_version: int = 0
    ) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO school_public_search_attempts(school_id,searched_on,pipeline_version) VALUES (?,?,?) "
                "ON CONFLICT(school_id) DO UPDATE SET searched_on=excluded.searched_on, "
                "pipeline_version=excluded.pipeline_version",
                (school_id, searched_on.isoformat(), pipeline_version),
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
            db.execute("DELETE FROM school_exploration_activities WHERE job_id=?", (job_id,))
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

    def retry_exploration_job(self, session_id: str, job_id: str) -> dict:
        """Requeue incomplete schools while retaining verified facts and topics."""
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT data FROM school_exploration_jobs WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            ).fetchone()
            if row is None:
                raise KeyError("exploration job not found")
            job = json.loads(row["data"])
            if job.get("status") not in {"partial", "failed"}:
                raise ExplorationConcurrencyError("only a finished incomplete exploration can be retried")
            attempt = int(job.get("attempt", 1))
            if attempt >= 5:
                raise ExplorationConcurrencyError("exploration retry limit reached")
            failed_research_ids = {
                item["school_id"] for item in job.get("outcomes", [])
                if item.get("research_status") == "research_failed"
            }
            failed_ids = set(failed_research_ids)
            for school_id, facts in job.get("facts_by_school", {}).items():
                if any(topic.get("status") in {"partial", "missing", "conflict", "unavailable"}
                       for topic in facts.get("preference_topics", [])):
                    failed_ids.add(school_id)
            if job.get("plan_status") == "unavailable":
                failed_ids.update(
                    item["school_id"] for item in job.get("outcomes", [])
                    if item.get("research_status") != "skipped"
                )
                job.pop("research_intents", None)
                job["plan_status"] = "pending"
            estimate_retry = job.get("estimate_status") == "failed"
            if not failed_ids and not estimate_retry:
                raise ExplorationConcurrencyError("no failed school remains to retry")
            job["attempt_history"] = [*job.get("attempt_history", []), {
                "attempt": attempt, "status": job["status"], "finished_at": job.get("updated_at")
            }]
            job["attempt"] = attempt + 1
            job["status"] = "queued"
            job["phase"] = "research" if failed_ids else "estimating"
            job["lease_token"] = None
            job["lease_until"] = None
            job["outcomes"] = [
                {**item, "status": "home_met", "research_status": "pending",
                 "summary_status": "pending", "fact_count": 0}
                if item["school_id"] in failed_ids else item
                for item in job.get("outcomes", [])
            ]
            job["processed_schools"] = sum(
                item.get("research_status") in {"researched", "no_verified_facts", "skipped"}
                for item in job["outcomes"]
            )
            job["facts_by_school"] = {
                key: value for key, value in job.get("facts_by_school", {}).items()
                if key not in failed_research_ids
            }
            job["gaps"] = [
                gap for gap in job.get("gaps", [])
                if not isinstance(gap, dict) or gap.get("school_id") not in failed_ids
            ]
            job["updated_at"] = now
            db.executemany(
                "DELETE FROM school_exploration_activities WHERE job_id=? AND school_id=?",
                [(job_id, school_id) for school_id in failed_ids],
            )
            db.execute(
                "UPDATE school_exploration_jobs SET status='queued',data=?,updated_at=? "
                "WHERE session_id=? AND job_id=?",
                (json.dumps(job, ensure_ascii=False, allow_nan=False), now, session_id, job_id),
            )
        return job

    def upsert_exploration_activity(
        self, job_id: str, school_id: str, stage: str, status: str, detail: str,
        *, lease_token: str | None = None,
    ) -> None:
        positions = {
            "material": 1, "school_search": 2, "source_review": 3,
            "city": 4, "city_budget": 5, "summary": 7, "result": 9,
            "preference_estimate": 8,
        }
        if stage.startswith("preference:pref-") and len(stage) <= 96:
            positions[stage] = 6
        if stage not in positions or status not in {"running", "complete", "partial", "missing", "skipped", "failed"}:
            raise ValueError("invalid exploration activity")
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            if lease_token is not None:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT data FROM school_exploration_jobs WHERE job_id=?", (job_id,)
                ).fetchone()
                if row is None:
                    raise KeyError("exploration job not found")
                job = json.loads(row["data"])
                if job.get("lease_token") != lease_token or job.get("status") != "running":
                    raise ExplorationConcurrencyError("Exploration worker lease changed.")
            db.execute(
                """INSERT INTO school_exploration_activities
                   (job_id,school_id,stage,position,status,detail,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(job_id,school_id,stage) DO UPDATE SET
                     status=excluded.status,detail=excluded.detail,updated_at=excluded.updated_at""",
                (job_id, school_id, stage, positions[stage], status, detail, now, now),
            )

    def list_exploration_activities(self, job_id: str) -> dict[str, list[dict]]:
        with self._db() as db:
            rows = db.execute(
                "SELECT school_id,stage,status,detail,created_at,updated_at "
                "FROM school_exploration_activities WHERE job_id=? ORDER BY school_id,position",
                (job_id,),
            ).fetchall()
        by_school: dict[str, list[dict]] = {}
        for row in rows:
            by_school.setdefault(row["school_id"], []).append({
                key: row[key] for key in ("stage", "status", "detail", "created_at", "updated_at")
            })
        return by_school

    def latest_exploration_job(self, session_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute(
                "SELECT data FROM school_exploration_jobs WHERE session_id=? "
                "ORDER BY created_at DESC, job_id DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        return json.loads(row["data"]) if row else None

    def get_detail_selection(self, session_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute(
                "SELECT selection_version,revision,school_ids FROM school_detail_selections WHERE session_id=?",
                (session_id,),
            ).fetchone()
            used = [item[0] for item in db.execute(
                "SELECT DISTINCT school_id FROM school_detail_research_jobs WHERE session_id=? ORDER BY school_id",
                (session_id,),
            )]
        if row is None:
            return None
        return {"selection_version": row["selection_version"], "revision": row["revision"],
                "school_ids": json.loads(row["school_ids"]), "researched_school_ids": used,
                "remaining_slots": max(0, 5 - len(used))}

    def save_detail_selection(
        self, session_id: str, selection_version: str, expected_revision: int, school_ids: list[str]
    ) -> dict:
        if len(school_ids) > 5 or len(school_ids) != len(set(school_ids)):
            raise SchoolSelectionError("最多只能選擇五間不同學校。")
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT selection_version,revision,school_ids FROM school_detail_selections WHERE session_id=?",
                (session_id,),
            ).fetchone()
            new_version = bool(current and current["selection_version"] != selection_version)
            if new_version and expected_revision != 0:
                raise SchoolSelectionError("選校版本已更新，請重新載入清單。")
            if current and not new_version and current["revision"] != expected_revision:
                if json.loads(current["school_ids"]) == school_ids:
                    return self.get_detail_selection(session_id) or {}
                raise SchoolSelectionError("選校版本已更新，請重新載入清單。")
            if not current and expected_revision != 0:
                raise SchoolSelectionError("選校版本已更新，請重新載入清單。")
            used = {row[0] for row in db.execute(
                "SELECT DISTINCT school_id FROM school_detail_research_jobs WHERE session_id=?",
                (session_id,),
            )}
            if len(used | set(school_ids)) > 5:
                raise SchoolSelectionError("本次工作階段已啟動研究的學校名額不能換成第六間。")
            revision = (current["revision"] + 1) if current and not new_version else 1
            db.execute(
                "INSERT INTO school_detail_selections(session_id,selection_version,revision,school_ids,updated_at) "
                "VALUES (?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET "
                "selection_version=excluded.selection_version,revision=excluded.revision,"
                "school_ids=excluded.school_ids,updated_at=excluded.updated_at",
                (session_id, selection_version, revision, json.dumps(school_ids), now),
            )
        return self.get_detail_selection(session_id) or {}

    def append_detail_message(self, session_id: str, school_id: str, data_version: str,
                              role: str, data: dict) -> dict:
        now = datetime.now(UTC).isoformat()
        stored = {"id": str(uuid4()), "role": role, "created_at": now, **data}
        with self._db() as db:
            db.execute(
                "INSERT INTO school_detail_messages(id,session_id,school_id,data_version,role,data,created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (stored["id"], session_id, school_id, data_version, role,
                 json.dumps(stored, ensure_ascii=False, allow_nan=False), now),
            )
        return stored

    def list_detail_messages(self, session_id: str, school_id: str, data_version: str) -> list[dict]:
        with self._db() as db:
            rows = db.execute(
                "SELECT data FROM school_detail_messages WHERE session_id=? AND school_id=? "
                "AND data_version=? ORDER BY created_at,id",
                (session_id, school_id, data_version),
            ).fetchall()
        return [json.loads(row["data"]) for row in rows]

    def append_detail_exchange(self, session_id: str, school_id: str, data_version: str,
                               question: str, answer: dict) -> list[dict]:
        now = datetime.now(UTC).isoformat()
        messages = [
            {"id": str(uuid4()), "role": "user", "created_at": now, "text": question},
            {"id": str(uuid4()), "role": "assistant", "created_at": now,
             "text": answer["answer"], "citations": answer.get("citations", []),
             "insufficient_evidence": answer.get("insufficient_evidence", False)},
        ]
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            for message in messages:
                db.execute(
                    "INSERT INTO school_detail_messages(id,session_id,school_id,data_version,role,data,created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (message["id"], session_id, school_id, data_version, message["role"],
                     json.dumps(message, ensure_ascii=False, allow_nan=False), now),
                )
        return messages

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
            used = {row[0] for row in db.execute(
                "SELECT DISTINCT school_id FROM school_detail_research_jobs WHERE session_id=?",
                (session_id,),
            )}
            if len(used | {school_id}) > 5:
                raise SchoolSelectionError("本次工作階段最多只能深入研究五間不同學校。")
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

    def create_detail_research_jobs_batch(
        self, session_id: str, selection_version: str, jobs: list[tuple[str, str, dict]]
    ) -> list[tuple[dict, bool]]:
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            selection = db.execute(
                "SELECT selection_version,school_ids FROM school_detail_selections WHERE session_id=?",
                (session_id,),
            ).fetchone()
            if selection is None or selection["selection_version"] != selection_version:
                raise SchoolSelectionError("選校版本已更新，請重新載入清單。")
            selected = json.loads(selection["school_ids"])
            if [school_id for school_id, _version, _data in jobs] != selected:
                raise SchoolSelectionError("研究清單與已確認選校不一致。")
            used = {row[0] for row in db.execute(
                "SELECT DISTINCT school_id FROM school_detail_research_jobs WHERE session_id=?",
                (session_id,),
            )}
            if len(used | set(selected)) > 5:
                raise SchoolSelectionError("本次工作階段最多只能深入研究五間不同學校。")
            output = []
            for school_id, version_key, data in jobs:
                existing = db.execute(
                    "SELECT data FROM school_detail_research_jobs WHERE session_id=? AND school_id=? AND version_key=?",
                    (session_id, school_id, version_key),
                ).fetchone()
                if existing:
                    previous = json.loads(existing["data"])
                    if is_failed_detail_research_job(previous) or previous.get("status") == "stale":
                        restarted = {**previous, **data, "topic_status": None,
                                     "topic_outcomes": {}, "activity": [],
                                     "current_activity": None, "updated_at": now}
                        db.execute(
                            "UPDATE school_detail_research_jobs SET status='queued',data=?,updated_at=? "
                            "WHERE session_id=? AND school_id=? AND job_id=?",
                            (json.dumps(restarted, ensure_ascii=False, allow_nan=False),
                             now, session_id, school_id, previous["job_id"]),
                        )
                        output.append((restarted, True))
                    else:
                        output.append((previous, False))
                    continue
                stored = {**data, "job_id": str(uuid4()), "session_id": session_id,
                          "school_id": school_id, "version_key": version_key,
                          "created_at": now, "updated_at": now}
                db.execute(
                    "INSERT INTO school_detail_research_jobs(job_id,session_id,school_id,version_key,status,data,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (stored["job_id"], session_id, school_id, version_key,
                     stored.get("status", "queued"), json.dumps(stored, ensure_ascii=False, allow_nan=False), now, now),
                )
                output.append((stored, True))
        return output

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

    def save_exploration_explanations(
        self, session_id: str, job_id: str, explanations: dict[str, dict], *, lease_token: str
    ) -> dict:
        now = datetime.now(UTC).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            worker = db.execute(
                "SELECT data FROM school_exploration_jobs WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            ).fetchone()
            if worker is None or json.loads(worker["data"]).get("lease_token") != lease_token:
                raise ExplorationConcurrencyError("Exploration worker lease changed.")
            row = db.execute(
                "SELECT revision,data FROM school_exploration_snapshots WHERE session_id=? AND job_id=?",
                (session_id, job_id),
            ).fetchone()
            if row is None:
                raise KeyError("exploration snapshot not found")
            stored = json.loads(row["data"])
            stored["personalized"] = explanations
            stored["revision"] = int(row["revision"]) + 1
            stored["updated_at"] = now
            db.execute(
                "UPDATE school_exploration_snapshots SET revision=?,data=?,updated_at=? "
                "WHERE session_id=? AND job_id=?",
                (stored["revision"], json.dumps(stored, ensure_ascii=False, allow_nan=False),
                 now, session_id, job_id),
            )
        return stored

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
