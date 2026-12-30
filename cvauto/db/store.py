import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_SETTINGS = {'review.provider': 'mock', 'review.base_url': '', 'review.model': '', 'muse.mode': 'manual',
                    'fit.l2_auto_enabled': 'true', 'fit.l2_auto_threshold': '75', 'fit.l2_daily_cap': '25'}
Row = dict[str, Any]


class DomainError(Exception):
    def __init__(self, message: str, status: int = 409, code: str = 'conflict'):
        super().__init__(message)
        self.status, self.code = status, code


def now() -> str:
    return datetime.now(UTC).isoformat(timespec='microseconds')


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def json_sha(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def encode(values: Row) -> Row:
    return {key: canonical_json(value) if (key.endswith('_json') or key == 'tags') and value is not None
            else value for key, value in values.items()}


def decode(row: sqlite3.Row) -> Row:
    return {key: json.loads(value) if (key.endswith('_json') or key == 'tags') and value is not None
            else value for key, value in dict(row).items()}


class Repository:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def one(self, sql: str, *params) -> Row | None:
        row = self.connection.execute(sql, params).fetchone()
        return decode(row) if row is not None else None

    def all(self, sql: str, *params) -> list[Row]:
        return [decode(row) for row in self.connection.execute(sql, params)]

    def get(self, table: str, row_id: str | int) -> Row:
        row = self.one(f'SELECT * FROM {table} WHERE id = ?', row_id)
        if row is None:
            raise DomainError(f'{table} record not found.', 404, 'not_found')
        return row

    # Table and column identifiers come from code or declared request models, never free-form input.
    def insert(self, table: str, **values) -> Row:
        fields = ', '.join(values)
        placeholders = ', '.join('?' for _ in values)
        result = self.connection.execute(f'INSERT INTO {table} ({fields}) VALUES ({placeholders})',
                                         tuple(encode(values).values()))
        return self.get(table, values.get('id', result.lastrowid))

    def update(self, table: str, row_id: str | int, **values) -> Row:
        if values:
            fields = ', '.join(f'{key} = ?' for key in values)
            self.connection.execute(f'UPDATE {table} SET {fields} WHERE id = ?',
                                    (*encode(values).values(), row_id))
        return self.get(table, row_id)

    def delete(self, table: str, row_id: str | int):
        if not self.connection.execute(f'DELETE FROM {table} WHERE id = ?', (row_id,)).rowcount:
            raise DomainError(f'{table} record not found.', 404, 'not_found')

    def latest_cv(self, role_id: str) -> Row | None:
        return self.one('SELECT * FROM cv_versions WHERE role_id = ? ORDER BY id DESC LIMIT 1', role_id)

    def latest_cover_letter(self, role_id: str) -> Row | None:
        return self.one('SELECT * FROM cover_letters WHERE role_id = ? ORDER BY id DESC LIMIT 1', role_id)

    def latest_application(self, role_id: str) -> Row | None:
        return self.one('SELECT * FROM applications WHERE role_id = ? ORDER BY attempt DESC LIMIT 1', role_id)

    def facts(self) -> list[Row]:
        return self.all('SELECT * FROM profile_facts ORDER BY id')

    def profile_section(self, key: str) -> dict[str, Any]:
        row = self.one('SELECT data_json FROM profile_sections WHERE key = ?', key)
        return row['data_json'] if row else {}

    def set_profile_section(self, key: str, data: dict[str, Any]):
        self.connection.execute('INSERT INTO profile_sections VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE '
                                'SET data_json=excluded.data_json, updated_at=excluded.updated_at',
                                (key, canonical_json(data), now()))

    def settings(self) -> dict[str, str]:
        return DEFAULT_SETTINGS | {r['key']: r['value'] for r in self.all('SELECT * FROM settings')}

    def set_settings(self, values: dict[str, str]):
        self.connection.executemany('INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                                    values.items())

    def event(self, entity: str, entity_id: str | int, kind: str, **payload):
        return self.insert('events', entity=entity, entity_id=str(entity_id), type=kind, payload_json=payload, at=now())


class Store:
    def __init__(self, path: str | Path, artifact_root: str | Path | None = None):
        self.path = Path(path).resolve()
        self.artifacts = Path(artifact_root).resolve() if artifact_root else self.path.parent

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys = ON')
        return conn

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            schema, indexes = Path(__file__).with_name('schema.sql').read_text(encoding='utf-8').split('\n-- Role identity indexes\n')
            conn.executescript(schema)
            legacy = 'ats_tenant' not in {row['name'] for row in conn.execute('PRAGMA table_info(roles)')}
            if legacy:
                # Dropping the old table must not cascade or rewrite its children's foreign keys.
                conn.execute('PRAGMA foreign_keys = OFF')
            conn.execute('BEGIN IMMEDIATE')
            if legacy:
                self._migrate_roles(conn, schema)
                if conn.execute('PRAGMA foreign_key_check').fetchone():
                    raise sqlite3.IntegrityError('Role migration would leave broken foreign keys.')
            for ddl in indexes.strip().splitlines():
                conn.execute(ddl)
            self._migrate_muse(conn)
            self._migrate_reviews(conn)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _migrate_roles(conn: sqlite3.Connection, schema: str):
        from cvauto.ingest.fetch_jd import extract_ats_tenant
        from cvauto.ingest.scraper.base import canonical_url_hash, make_dedup_key, web_url

        columns = [row['name'] for row in conn.execute('PRAGMA table_info(roles)')]
        if 'ats_tenant' in columns:
            return  # Another process may have migrated while this connection waited for the write lock.
        definition = schema.split('CREATE TABLE IF NOT EXISTS roles (', 1)[1].split('\n);', 1)[0]
        conn.execute(f'CREATE TABLE roles_new ({definition}\n)')
        fields = ', '.join(columns)
        conn.execute(f'INSERT INTO roles_new ({fields}) SELECT {fields} FROM roles')
        claimed = set()
        # Preserve duplicate legacy URLs as distinct roles, favoring progressed roles for future URL matches.
        for row in conn.execute("SELECT * FROM roles ORDER BY stage = 'INBOX', created_at, id"):
            url = row['ats_url'] or row['job_url']
            tenant = extract_ats_tenant(url, row['ats_vendor']) if url and web_url(url) else ''
            url_hash = canonical_url_hash(url)
            key = make_dedup_key(row['company'], row['title'], row['location'])
            conn.execute('UPDATE roles_new SET ats_tenant=?, url_hash=?, dedup_key=? WHERE id=?',
                         (tenant, None if url_hash in claimed else url_hash, key, row['id']))
            claimed.add(url_hash)
        conn.execute('DROP TABLE roles')
        conn.execute('ALTER TABLE roles_new RENAME TO roles')

    @staticmethod
    def _migrate_muse(conn: sqlite3.Connection):
        columns = {row['name'] for row in conn.execute('PRAGMA table_info(applications)')}
        if 'auth_strategy' not in columns:
            conn.execute("ALTER TABLE applications ADD COLUMN auth_strategy TEXT NOT NULL DEFAULT 'none' "
                         "CHECK (auth_strategy IN ('none','human_password_manager','human_passwordless','muse_secure_store'))")
            conn.execute("UPDATE applications SET auth_strategy='human_password_manager' WHERE account_policy != 'none'")
        for name in ('documents_json', 'outbound_fields_json'):
            if name not in columns:
                conn.execute(f'ALTER TABLE applications ADD COLUMN {name} TEXT')

        ddl = conn.execute("SELECT sql FROM sqlite_schema WHERE name='muse_jobs'").fetchone()[0]
        if "'RESUME_AUTH'" not in ddl:
            # Rebuild the CHECK constraint without changing job IDs, history, or foreign keys.
            conn.execute('ALTER TABLE muse_jobs RENAME TO muse_jobs_legacy')
            conn.execute(ddl.replace("'START_APPLICATION'", "'START_APPLICATION','RESUME_AUTH'", 1))
            conn.execute('INSERT INTO muse_jobs SELECT * FROM muse_jobs_legacy')
            conn.execute('DROP TABLE muse_jobs_legacy')
            conn.execute('CREATE INDEX muse_jobs_application ON muse_jobs(application_id, kind, id)')

    @staticmethod
    def _migrate_reviews(conn: sqlite3.Connection):
        for table, additions in {
            'cv_reviews': {'strict': 'INT NOT NULL DEFAULT 0', 'autofix_applied': 'INT NOT NULL DEFAULT 0',
                           'round': 'INT NOT NULL DEFAULT 1'},
            'cv_patches': {'fix_class': "TEXT NOT NULL DEFAULT 'needs_user_input'"},
        }.items():
            columns = {row['name'] for row in conn.execute(f'PRAGMA table_info({table})')}
            for name, definition in additions.items():
                if name not in columns:
                    conn.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
            if table == 'cv_reviews' and 'round' not in columns:
                conn.execute("""WITH rounds AS (
                    SELECT r.id, row_number() OVER (PARTITION BY v.role_id ORDER BY r.id) AS number
                    FROM cv_reviews r JOIN cv_versions v ON v.id = r.cv_version_id
                    WHERE r.status = 'done' AND r.prompt_ver LIKE 'cv_review.%'
                ) UPDATE cv_reviews SET round = (SELECT number FROM rounds WHERE rounds.id = cv_reviews.id)
                  WHERE id IN (SELECT id FROM rounds)""")

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[Repository]:
        conn = self._connect()
        try:
            conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            with conn:
                yield Repository(conn)
        finally:
            conn.close()
