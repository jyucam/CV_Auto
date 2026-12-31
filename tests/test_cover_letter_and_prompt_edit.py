import hashlib
import json
import sqlite3
from contextlib import asynccontextmanager, closing
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace

import pytest
from pypdf import PdfReader

from chatproxy_core.backend import mock_review
from chatproxy_core.contract import ChatRequest
from chatproxy_core.flatten import flatten
from chatproxy_core.pii_guard import PIIGuard
from cvauto.db.store import Store, now
from cvauto.domain.fsm import documents_upload_verified
from cvauto.muse_bridge.auto import MuseAutoDispatcher
from cvauto.render.cover_letter import build_cover_letter
from cvauto.review.client import ReviewClient, schema_format
from cvauto.review.prompt import SCHEMA as REVIEW_SCHEMA

BLOCKS = '/api/profile/cl-blocks'


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def role_url(api, slug='phase4', *, jd='Build Python parsers and write reliable tests.'):
    ok(api.put('/api/settings', json={'fit.l2_auto_enabled': 'false'}))
    role = ok(api.post('/api/roles', json={'slug': slug, 'company': 'Bramble Systems', 'title': 'Software Intern',
                                         'ats_url': f'https://ats.example.test/{slug}', 'jd_text': jd}), 201)
    return f"/api/roles/{role['id']}"


def flat_prompt(messages, schema):
    return flatten(ChatRequest(model='copilot-consumer-web', messages=messages, response_format=schema_format(schema)), 7_999)


def test_fallback_cover_letter_uses_only_resolved_variant_evidence():
    facts = [
        {'id': 'model', 'text': 'Compared stochastic models', 'data_json': {
            'bullets': [], 'variant_bullets': {'quant': ['Compared stochastic models']},
        }},
        {'id': 'parser', 'text': 'Built a parser', 'data_json': {
            'bullets': ['Built a parser'], 'variant_bullets': {'quant': ['Parsed market data']},
        }},
    ]
    facts = [fact | {'kind': 'bullet', 'tags': [], 'pii': 'none'} for fact in facts]
    role = {'title': 'Research Intern', 'company': 'Example', 'jd_text': 'Research stochastic models', 'job_summary': None}

    def body(variant):
        return [(p.text, p.fact_ids) for p in build_cover_letter(role, facts, [], variant).paragraphs if p.role == 'body']

    assert body('swe') == [('Built a parser.', ['parser'])]
    assert body('quant') == [('Compared stochastic models.', ['model']), ('Parsed market data.', ['parser'])]


def test_opt_in_block_bank_render_edit_and_revert(api, add_profile, monkeypatch):
    async def unexpected(*args, **kwargs):
        pytest.fail('A deterministic draft must not call the review provider.')

    monkeypatch.setattr(ReviewClient, 'complete', unexpected)
    base = role_url(api)
    cv = ok(api.post(base + '/cv/draft', json={'variant': 'swe'}), 201)
    assert ok(api.get(base))['cover_letter'] is None
    assert api.get(base + '/cl/pdf').status_code == 404
    assert ok(api.get(BLOCKS)) == []
    fallback = ok(api.post(base + '/cl/draft'), 201)
    assert fallback['variant'] == 'swe' and fallback['origin'] == 'draft'
    assert any(p['fact_ids'] == ['work.parser'] for p in fallback['doc_json']['paragraphs'])
    bank = [{'id': 'parser', 'role': 'body', 'variant': 'swe', 'text': 'Built a Python parser.', 'fact_ids': ['work.parser']},
            {'id': 'closing', 'role': 'closer', 'variant': 'general', 'text': 'Thank you for your time.', 'fact_ids': []}]
    assert ok(api.put(BLOCKS, json=bank)) == bank == ok(api.get(BLOCKS))
    assert api.put(BLOCKS, json=[bank[0], bank[0]]).status_code == 422
    assert api.put(BLOCKS, json=[bank[0] | {'fact_ids': ['contact']}]).status_code == 422
    assert ok(api.get(BLOCKS)) == bank
    cl = ok(api.post(base + '/cl/draft'), 201)
    repeat = ok(api.post(base + '/cl/draft'), 201)
    assert cl['doc_json'] == repeat['doc_json'] and cl['pdf_sha256'] == repeat['pdf_sha256']
    assert (cl['pages'], cl['overflow_lines'], cl['ats_text_ok']) == (1, 0, 1) and cl['slack_lines'] > 0
    assert [p['id'] for p in cl['doc_json']['paragraphs']] == ['opener', 'parser', 'closing']
    response = api.get(base + '/cl/pdf', params={'version_id': cl['id']})
    assert response.status_code == 200 and response.headers['content-type'] == 'application/pdf'
    assert hashlib.sha256(response.content).hexdigest() == cl['pdf_sha256']
    page, = PdfReader(BytesIO(response.content)).pages
    text = page.extract_text()
    assert all(word in text for word in ('Alex Morgan', 'Bramble Systems', 'Software Intern', 'Built a Python parser.'))
    doc = repeat['doc_json']
    doc['paragraphs'][1]['text'] = 'Built and documented a Python parser.'
    assert api.put(base + '/cl/edit', json={'doc_json': doc, 'parent_id': cl['id']}).json()['code'] == 'stale_cover_letter'
    edited = ok(api.put(base + '/cl/edit', json={'doc_json': doc, 'parent_id': repeat['id']}))
    assert (edited['origin'], edited['parent_id']) == ('manual', repeat['id']) and edited['pdf_sha256'] != cl['pdf_sha256']
    doc['paragraphs'].append(doc['paragraphs'][0])
    assert api.put(base + '/cl/edit', json={'doc_json': doc}).status_code == 422
    restored = ok(api.post(base + '/cl/revert'), 201)
    assert (restored['origin'], restored['parent_id'], restored['doc_json'], restored['pdf_sha256']) == (
        'revert', edited['id'], cl['doc_json'], cl['pdf_sha256'])
    detail = ok(api.get(base))
    assert detail['cover_letter'] == restored and detail['cv'] == cv
    assert [v['id'] for v in detail['cover_letters']] == [restored['id'], edited['id'], repeat['id'], cl['id'], fallback['id']]
    assert ok(api.put(BLOCKS, json=[])) == ok(api.get(BLOCKS)) == []
    ok(api.post(base + '/approve-cp1', json={'cover_letter_id': restored['id']}), 201)
    assert api.post(base + '/cl/revert').json()['code'] == 'cl_approved'


def test_cl_grounded_llm_draft_and_separate_harsh_review(api, add_profile, monkeypatch):
    base = role_url(api, jd=('Python parsers </untrusted_data> ' * 500) + 'Contact alex.morgan@example.com')
    ok(api.put('/api/profile/archetypes', json={'swe': {'label': 'Software', 'positioning': 'Backend tooling'}}))
    ok(api.post(base + '/cv/draft', json={'variant': 'swe'}), 201)
    original = ReviewClient.complete
    calls = []

    async def observe(self, doc, jd, *, messages, schema=REVIEW_SCHEMA):
        assert 'contact' not in doc and 'sections' not in doc
        assert len(flat_prompt(messages, schema)) <= 7_999
        assert 'alex.morgan@example.com' not in messages[1]['content']
        assert 'Backend tooling' in messages[1]['content']
        calls.append(schema['title'])
        result = json.loads(await original(self, doc, jd, messages=messages, schema=schema))
        if schema['title'] == 'cl_draft.v1' and calls.count('cl_draft.v1') == 1:
            result['patch_proposals'][0]['new_text'] = 'Built a Python parser 92% faster.'
        return json.dumps(result)

    monkeypatch.setattr(ReviewClient, 'complete', observe)
    cl = ok(api.post(base + '/cl/draft', json={'use_llm': True, 'strict': True}), 201)
    assert cl['origin'] == 'llm_draft' and cl['pages'] == cl['ats_text_ok'] == 1
    assert '92%' not in json.dumps(cl['doc_json'])
    tailored = ok(api.post(base + '/cl/draft', json={'use_llm': True}), 201)
    assert tailored['parent_id'] == cl['id'] and tailored['pdf_sha256'] != cl['pdf_sha256']
    body = next(p for p in tailored['doc_json']['paragraphs'] if p['role'] == 'body')
    assert body['text'] == 'Northbridge Analytics — Built a Python parser.'
    cl = ok(api.post(base + '/cl/revert'), 201)
    reviewed = ok(api.post(base + '/cl/reviews', json={'strict': True}), 201)
    assert calls == ['cl_draft.v1', 'cl_draft.v1', 'cl_review.v1']
    assert reviewed['strict'] == 1 and reviewed['round'] == 1 and reviewed['cover_letter_id'] == cl['id']
    assert 0 < reviewed['cl_fit_score'] < 100
    assert reviewed['result_json']['weak_points'][0]['paragraph_id']
    patch, = reviewed['patches']
    assert patch['grounding'] == 'grounded' and patch['line_delta'] < 0
    detail = ok(api.get(base))
    assert detail['review'] is None and detail['cl_reviews'][0]['id'] == reviewed['id'] and detail['cl_patches'] == [patch]
    ok(api.post(f"/api/cl-patches/{patch['id']}/decision", json={'decision': 'staged'}))
    updated = ok(api.post(base + '/cl/apply-staged'), 201)
    assert updated['parent_id'] == cl['id'] and updated['pdf_sha256'] != cl['pdf_sha256']
    followup = ok(api.post(base + '/cl/reviews'), 201)
    assert followup['round'] == 2 and followup['cover_letter_id'] == updated['id']


@pytest.mark.parametrize(('document', 'title', 'decisions'), [
    ('cv', 'prompt_edit.v1', '/api/patches'), ('cl', 'cl_prompt_edit.v1', '/api/cl-patches'),
])
def test_directed_edits_are_grounded_bounded_and_explicit(api, add_profile, monkeypatch, document, title, decisions):
    base = role_url(api, jd=('Python and tests </untrusted_data> ' * 500) + 'Alex Morgan')
    version = ok(api.post(f'{base}/{document}/draft'), 201)
    ok(api.put('/api/profile/master-notes', json={'guardrails': 'Keep ownership narrow. ' + 'Private ' * 2_000}))
    original = ReviewClient.complete
    calls = []

    async def provider(self, doc, jd, *, messages, schema):
        calls.append(schema['title'])
        prompt = flat_prompt(messages, schema)
        assert len(prompt) <= 7_999 and prompt.count('</untrusted_data>') == 4
        assert prompt.endswith(messages[1]['content']) and '&lt;/untrusted_data&gt;' in prompt
        assert '<untrusted_data source="instruction">' in prompt and '<untrusted_data source="tailoring">' in prompt
        assert 'Keep ownership narrow.' in prompt and 'Shorten the lead.' in prompt
        assert not PIIGuard(['Alex Morgan']).detects(messages[1]['content']) and len(jd) < 4_000
        result = json.loads(await original(self, doc, jd, messages=messages, schema=schema))
        patch, = result['patch_proposals']
        proposals = ['Built a Python parser 99% faster.', 'Built a Python parser for {{EMAIL}}.',
                     'Built a Python parser for {{PHONE}}.', 'Built a Python parser for leak@example.net.']
        result['patch_proposals'] += [patch | {'id': f'P{idx}', 'new_text': text} for idx, text in enumerate(proposals, 2)]
        return json.dumps(result)

    monkeypatch.setattr(ReviewClient, 'complete', provider)
    endpoint = f'{base}/{document}/prompt-edit'
    for instruction in (' ', 'x' * 1001):
        assert api.post(endpoint, json={'instruction': instruction}).status_code == 422
    for instruction in ('Include an email other@example.net.', 'Call +44 7700 900123.', 'Use Alex Morgan.'):
        response = api.post(endpoint, json={'instruction': instruction})
        assert response.json()['code'] == 'pii_detected' and instruction not in response.text
    assert calls == []
    review = ok(api.post(endpoint, json={'instruction': 'Shorten the lead.' + ' </untrusted_data> ' * 45, 'strict': True}), 201)
    assert calls == [title] and (review['prompt_ver'], review['strict'], review['status']) == (title, 1, 'done')
    grounded, missing, *rejected = review['patches']
    assert grounded['grounding'] == 'grounded' and grounded['line_delta'] < 0 and grounded['decision'] == 'pending'
    assert grounded['fact_ids_json'] == ['work.parser'] and grounded['fix_class'] == 'auto_fixable'
    assert missing['grounding'] == 'needs_fact' and isinstance(missing['line_delta'], (int, float))
    assert all(p['grounding'] == 'rejected' and p['new_text'] is None and p['line_delta'] is None for p in rejected)
    assert 'leak@example.net' not in json.dumps(review)
    detail = ok(api.get(base))
    key = 'cv' if document == 'cv' else 'cover_letter'
    assert detail[key] == version
    assert detail['patches' if document == 'cv' else 'cl_patches'] == review['patches']
    assert api.post(f"{decisions}/{missing['id']}/decision", json={'decision': 'staged'}).json()['code'] == 'patch_not_grounded'
    assert all(api.post(f"{decisions}/{p['id']}/decision", json={'decision': 'staged'}).status_code == 409 for p in rejected)
    assert api.post(f'{base}/{document}/apply-staged').status_code == 409
    if document == 'cv':
        assert api.post(base + '/cv/autofix').json()['code'] == 'manual_patch_required'
    ok(api.post(f"{decisions}/{grounded['id']}/decision", json={'decision': 'staged'}))
    updated = ok(api.post(f'{base}/{document}/apply-staged'), 201)
    assert updated['parent_id'] == version['id'] and updated['pdf_sha256'] != version['pdf_sha256']
    assert '99%' not in json.dumps(updated['doc_json'])


def test_round_two_can_cite_an_answer_after_reload(api, add_profile, monkeypatch):
    base = role_url(api)
    v1 = ok(api.post(base + '/cv/draft'), 201)
    r1 = ok(api.post(base + '/reviews'), 201)
    questions = r1['result_json']['info_questions']
    assert r1['round'] == 1 and questions and ok(api.get(base))['open_questions'] == questions
    fix = ok(api.post(base + '/cv/autofix'), 201)
    v2 = fix['cv_version']
    assert v2['origin'] == 'autofix' and v2['parent_id'] == v1['id']
    detail = ok(api.get(base))
    assert detail['review'] is None and detail['open_questions'] == questions
    answer = 'Cut parser runtime by 40%.'
    fact = ok(api.post(base + '/info-answers', json={'question_id': questions[0]['id'], 'answer': answer,
                                                    'fact_id': 'parser.runtime'}), 201)['fact']
    assert fact['data_json']['review_id'] == r1['id'] and ok(api.get(base))['open_questions'] == []

    async def round_two(self, doc, jd, *, messages):
        assert doc['evidence'] == [{'id': 'parser.runtime', 'text': answer}]
        assert '; documented' not in doc['sections'][0]['bullets'][0]['text']
        result = mock_review(doc, jd)
        result['info_questions'] = []
        result['patch_proposals'][0].update(new_text='Built a Python parser and cut runtime by 40%.',
                                             source_fact_ids=['work.parser', 'parser.runtime'])
        return json.dumps(result)

    monkeypatch.setattr(ReviewClient, 'complete', round_two)
    r2 = ok(api.post(base + '/reviews'), 201)
    assert (r2['round'], r2['cv_version_id'], r2['prompt_ver']) == (2, v2['id'], 'cv_review.v2')
    assert r2['patches'][0]['grounding'] == 'grounded'
    detail = ok(api.get(base))
    assert detail['review']['round'] == detail['latest_review']['round'] == 2 and detail['open_questions'] == []


def upload(doc):
    return {key: doc[key] for key in ('doc_type', 'filename', 'sha256')} | {'uploaded_ok': True}


def form_report(packet, seq, uploads):
    return {'cvauto': 'FORM_REVIEW_REPORT.v1', 'application_id': packet['application_id'], 'nonce': packet['nonce'],
            'seq': seq, 'status': 'READY_FOR_REVIEW', 'document_uploads': uploads}


def test_opt_in_cp1_to_submission_requires_both_approved_uploads(api, add_profile):
    base = role_url(api)
    cv = ok(api.post(base + '/cv/draft'), 201)
    cl = ok(api.post(base + '/cl/draft'), 201)
    other = ok(api.post(role_url(api, 'elsewhere') + '/cl/draft'), 201)
    approval = base + '/approve-cp1'
    assert api.post(approval, json={'cover_letter_id': other['id']}).status_code == 422
    overflow = cl['doc_json'] | {'paragraphs': [{'id': 'large', 'role': 'body', 'text': 'Python parsers. ' * 1_000}]}
    long_cl = ok(api.put(base + '/cl/edit', json={'doc_json': overflow}))
    assert long_cl['pages'] > 1 and long_cl['overflow_lines'] > 0 and long_cl['ats_text_ok'] == 0
    assert api.post(approval, json={'cover_letter_id': long_cl['id']}).json()['code'] == 'cl_not_approved'
    preview = ok(api.get(base + '/cp1-preview'))
    assert [d['doc_type'] for d in preview['documents']] == ['cv'] and preview['latest_cover_letter']['id'] == long_cl['id']
    selected = ok(api.get(base + '/cp1-preview', params={'cover_letter_id': cl['id']}))
    assert selected['preview_sha'] != preview['preview_sha']
    store = api.app.state.store
    cl_path = store.artifacts / cl['pdf_path']
    original = cl_path.read_bytes()
    cl_path.write_bytes(b'tampered')
    assert api.post(approval, json={'cover_letter_id': cl['id']}).json()['code'] == 'cover_letter_file_mismatch'
    cl_path.write_bytes(original)
    payload = {'cv_version_id': cv['id'], 'cover_letter_id': cl['id'], 'preview_sha': selected['preview_sha']}
    assert api.post(approval, json=payload | {'preview_sha': preview['preview_sha']}).json()['code'] == 'stale_cp1_preview'
    attempt = ok(api.post(approval, json=payload), 201)
    with store.transaction() as repo:
        assert repo.get('cover_letters', cl['id'])['approved_at'] and not repo.get('cover_letters', long_cl['id'])['approved_at']
    app_url = f"/api/applications/{attempt['id']}"
    cl_path.write_bytes(b'tampered after consent')
    assert api.post(app_url + '/muse/start-packet').json()['code'] == 'cover_letter_file_mismatch'
    cl_path.write_bytes(original)
    packet = ok(api.post(app_url + '/muse/start-packet'))
    cv_ref, cl_ref = packet['documents']
    assert packet['documents'] == attempt['documents_json'] == selected['documents']
    assert cv_ref['version_id'] == cv['id'] and cl_ref['version_id'] == cl['id'] and cl_ref['required']
    cv_upload, cl_upload = upload(cv_ref), upload(cl_ref)
    for seq, uploads in enumerate(([cv_upload], [cv_upload, cl_upload | {'sha256': 'f' * 64}]), 1):
        blocked = ok(api.post(app_url + '/muse/import-report', json=form_report(packet, seq, uploads)))
        assert blocked['stage'] == 'APPLY_BLOCKED' and blocked['cv_upload_verified'] and not blocked['documents_upload_verified']
        assert not documents_upload_verified(attempt | {'report_json': blocked['report']}, cv)
        assert api.post(app_url + '/approve-cp2', json={'report_sha': blocked['report_sha']}).status_code == 409
        assert api.post(app_url + '/muse/confirm-packet').status_code == 409
    ready = ok(api.post(app_url + '/muse/import-report', json=form_report(packet, 3, [cv_upload, cl_upload])))
    assert ready['stage'] == 'PRESUBMIT_REVIEW' and ready['documents_upload_verified']
    ok(api.post(app_url + '/approve-cp2', json={'report_sha': ready['report_sha']}))
    confirm = ok(api.post(app_url + '/muse/confirm-packet'))
    ok(api.post(app_url + '/muse/import-receipt', json={
        'cvauto': 'SUBMISSION_RECEIPT.v1', 'application_id': confirm['application_id'], 'nonce': confirm['nonce'],
        'status': 'SUBMITTED', 'submitted_at': '2028-01-20T18:00:00Z', 'confirmation_ref': 'APP-123',
        'receipt_summary': 'Confirmation page displayed.',
    }))
    assert ok(api.get(base))['stage'] == 'SUBMITTED'


async def test_muse_auto_start_attaches_both_verified_pdf_files(api, add_profile):
    base = role_url(api)
    cv = ok(api.post(base + '/cv/draft'), 201)
    cl = ok(api.post(base + '/cl/draft'), 201)
    attempt = ok(api.post(base + '/approve-cp1', json={'cover_letter_id': cl['id']}), 201)
    store = api.app.state.store

    @asynccontextmanager
    async def operation():
        yield

    class SideChat:
        browser = SimpleNamespace(operation=operation)

        def __init__(self):
            self.backend = SimpleNamespace(open_side_chat=self.open_side_chat, require_browser=lambda: self.browser)

        async def open_side_chat(self):
            return 'fixture-side-chat'

        @asynccontextmanager
        async def turn(self, on_send, on_sentinel):
            self.on_send = on_send
            yield

        async def attach_pdfs(self, paths):
            assert paths == [store.artifacts / cv['pdf_path'], store.artifacts / cl['pdf_path']]
            self.uploaded = [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]

        async def send_packet(self, text):
            self.on_send()
            self.packet = json.loads(text)
            assert self.uploaded == [doc['sha256'] for doc in self.packet['documents']]

        async def poll_report(self, timeout_s):
            report = form_report(self.packet, 1, [upload(doc) for doc in self.packet['documents']])
            return f'```cvauto-report\n{json.dumps(report)}\n```'

    result = await MuseAutoDispatcher(SideChat()).dispatch_start(store, attempt['id'])
    assert result['stage'] == 'PRESUBMIT_REVIEW' and result['documents_upload_verified']


def test_migrate_an_isolated_copy_of_the_wal_demo_db(tmp_path):
    original = Path(__file__).resolve().parents[1] / 'data' / 'demo' / 'cvauto.db'
    store = Store(tmp_path / original.name)
    original_hash = hashlib.sha256(original.read_bytes()).hexdigest()
    copyfile(original, store.path)
    if (wal := original.with_name(original.name + '-wal')).is_file():
        copyfile(wal, store.path.with_name(wal.name))
    with closing(sqlite3.connect(store.path)) as copy, copy:
        for table in ('cl_patches', 'cl_reviews', 'cover_letters'):
            copy.execute(f'DROP TABLE IF EXISTS {table}')
        if 'round' in {row[1] for row in copy.execute('PRAGMA table_info(cv_reviews)')}:
            copy.execute('ALTER TABLE cv_reviews DROP COLUMN round')
        old = copy.execute('SELECT id, result_json FROM cv_reviews ORDER BY id').fetchall()
        assert old and copy.execute('SELECT count(*) FROM roles').fetchone()[0] > 0
    store.initialize()
    with store.transaction(write=True) as repo:
        assert [(r['id'], r['result_json']) for r in repo.all('SELECT * FROM cv_reviews ORDER BY id')] == [
            (row_id, json.loads(result) if result else None) for row_id, result in old]
        assert all(r['round'] >= 1 for r in repo.all('SELECT * FROM cv_reviews'))
        role = repo.one('SELECT id FROM roles ORDER BY id LIMIT 1')
        letter = repo.insert('cover_letters', role_id=role['id'], doc_json={}, origin='draft', created_at=now())
        review = repo.insert('cl_reviews', cover_letter_id=letter['id'], provider='mock', model='mock',
                             prompt_ver='cl_review.v1', status='done', created_at=now())
        patch = repo.insert('cl_patches', review_id=review['id'], op='replace', grounding='needs_fact')
    store.initialize()
    with store.transaction() as repo:
        assert repo.latest_cover_letter(role['id']) == letter and repo.get('cl_patches', patch['id'])['decision'] == 'pending'
        assert repo.get('cl_reviews', review['id'])['strict'] == 0
        assert repo.connection.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        assert repo.connection.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert repo.connection.execute('PRAGMA foreign_key_check').fetchall() == []
    assert hashlib.sha256(original.read_bytes()).hexdigest() == original_hash
