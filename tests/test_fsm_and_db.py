import sqlite3

import pytest

from cvauto.db.store import DomainError, Store, now
from cvauto.domain.fsm import Event, transition_role


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / 'fsm.db')
    store.initialize()
    return store


def make_role(repo, stage):
    return repo.insert('roles', id='acme', company='Acme', title='Intern', region='UK', stage=stage,
                       created_at=now(), updated_at=now())


def make_cv(repo, pages=1):
    return repo.insert('cv_versions', role_id='acme', doc_json={'contact': {}, 'sections': []},
                       origin='template', created_at=now(), pages=pages, ats_text_ok=1,
                       pdf_sha256='a' * 64, approved_at=now())


def test_initialize_upgrades_existing_muse_jobs_and_consent(tmp_path):
    path = tmp_path / 'pre-phase-0.db'
    with sqlite3.connect(path) as db:
        db.executescript('''
            CREATE TABLE applications (id INTEGER PRIMARY KEY, account_policy TEXT NOT NULL);
            CREATE TABLE muse_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                application_id INT NOT NULL REFERENCES applications(id),
                kind TEXT NOT NULL CHECK (kind IN ('START_APPLICATION','CONFIRM_SUBMIT','STATUS')),
                transport TEXT NOT NULL, nonce TEXT UNIQUE NOT NULL, side_chat_ref TEXT, status TEXT NOT NULL
            );
            CREATE INDEX muse_jobs_application ON muse_jobs(application_id, kind, id);
            INSERT INTO applications VALUES (1, 'create_allowed');
            INSERT INTO muse_jobs VALUES (42, 1, 'START_APPLICATION', 'auto', 'original', 'https://muse.example/chat/1', 'blocked');
        ''')
    store = Store(path)
    for _ in range(2):
        store.initialize()
    with store.transaction(write=True) as repo:
        assert repo.get('applications', 1) == {'id': 1, 'account_policy': 'create_allowed',
            'auth_strategy': 'human_password_manager', 'documents_json': None, 'outbound_fields_json': None}
        original = repo.get('muse_jobs', 42)
        assert original['side_chat_ref'] == 'https://muse.example/chat/1' and original['nonce'] == 'original'
        resume = repo.insert('muse_jobs', application_id=1, kind='RESUME_AUTH', transport='manual', nonce='resume', status='sent')
        assert resume['id'] == 43 and not repo.all('PRAGMA foreign_key_check')
        assert not repo.all('SELECT * FROM ats_accounts')
        assert repo.one("SELECT name FROM sqlite_schema WHERE name='muse_jobs_application'")


def test_wal_archive_restore_and_append_only_event_log(store):
    with store.transaction(write=True) as repo:
        assert repo.connection.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        make_role(repo, 'INBOX')
        transition_role(repo, 'acme', Event.SHORTLIST)
        archived = transition_role(repo, 'acme', Event.ARCHIVE, reason='Deadline passed')
        assert archived['stage'] == 'ARCHIVED' and archived['archived_from'] == 'SHORTLIST'
        assert archived['archive_reason'] == 'Deadline passed'
        restored = transition_role(repo, 'acme', Event.RESTORE)
        assert restored['stage'] == 'SHORTLIST' and restored['archive_reason'] is None
        events = repo.all('SELECT * FROM events ORDER BY id')
        assert [event['type'] for event in events] == ['shortlist', 'archive', 'restore']
        assert events[1]['payload_json']['from_stage'] == 'SHORTLIST'
        with pytest.raises(sqlite3.IntegrityError, match='append-only'):
            repo.delete('events', events[0]['id'])


def test_cp1_blocks_even_an_approved_two_page_cv(store):
    with store.transaction(write=True) as repo:
        make_role(repo, 'CV_REVIEW')
        cv = make_cv(repo, pages=2)
        with pytest.raises(DomainError) as error:
            transition_role(repo, 'acme', Event.APPROVE_CV, cv_version_id=cv['id'])
        assert error.value.code == 'cv_not_approved'
        assert repo.get('roles', 'acme')['stage'] == 'CV_REVIEW'
        assert not repo.all('SELECT * FROM events')


@pytest.mark.parametrize(('approval_hash', 'upload', 'approved_at', 'error_code'), [
    ('old', 'a' * 64, True, 'stale_report_approval'),
    ('report', 'b' * 64, True, 'cv_upload_mismatch'),
    ('report', 'a' * 64, False, 'stale_report_approval'),
    ('report', 'a' * 64, True, None),
])
def test_cp2_guard_uses_current_report_and_exact_uploaded_pdf(store, approval_hash, upload, approved_at, error_code):
    with store.transaction(write=True) as repo:
        make_role(repo, 'PRESUBMIT_REVIEW')
        cv = make_cv(repo)
        app = repo.insert('applications', role_id='acme', cv_version_id=cv['id'], account_policy='none',
                          report_sha='report', approved_report_sha=approval_hash,
                          submission_approved_at=now() if approved_at else None,
                          report_json={'cv_upload': {'uploaded_ok': True, 'sha256': upload}})
        if error_code:
            with pytest.raises(DomainError) as error:
                transition_role(repo, 'acme', Event.APPROVE_SUBMISSION, application_id=app['id'])
            assert error.value.code == error_code
            assert repo.get('roles', 'acme')['stage'] == 'PRESUBMIT_REVIEW'
        else:
            assert transition_role(repo, 'acme', Event.APPROVE_SUBMISSION, application_id=app['id'])['stage'] == 'SUBMITTING'
