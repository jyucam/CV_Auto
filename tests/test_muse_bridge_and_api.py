import hashlib
import json
import socket
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from cvauto.api.app import create_app
from cvauto.db.store import DomainError, Store, now
from cvauto.domain.models import NewRole
from cvauto.domain.roles import create_role, draft_role
from cvauto.ingest.fetch_jd import JDParser, detect_ats, detect_deadline, fetch_jd
from cvauto.muse_bridge import manual
from cvauto.muse_bridge.auto import MuseAutoDispatcher
from cvauto.muse_bridge.schemas import CP1, StartApplication
from cvauto.review.service import queue_review


def json_ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def enter_application(api, *, review=True):
    role = json_ok(api.post('/api/roles', json={'slug': 'northbridge-swe', 'company': 'Northbridge Systems',
        'title': 'Software Engineering Intern', 'region': 'UK', 'fit_total': 84,
        'ats_url': 'https://boards.greenhouse.io/northbridge/jobs/314159', 'jd_text': 'Build Python data parsers.'}), 201)
    assert role['ats_vendor'] == 'greenhouse' and role['ats_req_id'] == '314159'
    base = '/api/roles/' + role['id']
    cv = json_ok(api.post(base + '/cv/draft', json={'variant': 'swe'}), 201)
    if review:
        scored = json_ok(api.post(base + '/reviews'), 201)
        assert 0 < scored['cv_fit_score'] < 100 and scored['cv_fit_score'] != role['fit_total']
        patch, = scored['patches']
        assert patch['grounding'] == 'grounded' and patch['line_delta'] < 0
        json_ok(api.post(f"/api/patches/{patch['id']}/decision", json={'decision': 'staged'}))
        previous = cv
        cv = json_ok(api.post(base + '/cv/apply-staged'), 201)
        assert cv['parent_id'] == previous['id'] and cv['pdf_sha256'] != previous['pdf_sha256']
    pdf = api.get(base + '/cv/pdf')
    assert pdf.status_code == 200 and pdf.headers['content-type'] == 'application/pdf'
    assert hashlib.sha256(pdf.content).hexdigest() == cv['pdf_sha256']
    application = json_ok(api.post(base + '/approve-cp1', json={'cv_version_id': cv['id'], 'account_policy': 'create_allowed'}), 201)
    assert json_ok(api.get(base))['stage'] == 'READY_TO_APPLY'
    app_url = f"/api/applications/{application['id']}"
    start = json_ok(api.post(app_url + '/muse/start-packet'))
    assert start['cvauto'] == 'START_APPLICATION.v1' and start['cv']['sha256'] == cv['pdf_sha256']
    assert start['fields']['email'] == 'alex.morgan@example.com' and start['fields']['right_to_work_uk'] == 'Yes'
    assert start['allowed_domains'] == ['boards.greenhouse.io']
    return base, app_url, start


def form_report(start, seq=1):
    return {'cvauto': 'FORM_REVIEW_REPORT.v1', 'application_id': start['application_id'], 'nonce': start['nonce'],
            'seq': seq, 'status': 'READY_FOR_REVIEW', 'cv_upload': start['cv'] | {'uploaded_ok': True},
            'fields': [{'label': 'Why Northbridge?', 'value': 'I build parsers.', 'source': 'packet',
                        'kind': 'screening', 'confidence': 'high'}], 'final_page_summary': 'Paused before Submit.'}


def receipt_for(packet):
    return {'cvauto': 'SUBMISSION_RECEIPT.v1', 'application_id': packet['application_id'], 'nonce': packet['nonce'],
            'status': 'SUBMITTED', 'submitted_at': '2028-01-20T18:00:00Z', 'confirmation_ref': 'GH-314159-ABC',
            'receipt_summary': 'Workday-style confirmation page displayed.'}


def test_full_role_review_muse_flow_and_tracking(api, add_profile):
    answer = json_ok(api.post('/api/answers', json={'canonical_q': 'Why Northbridge?', 'answer': 'I build parsers.',
                                                    'kind': 'motivational', 'region': 'UK', 'approved': True}), 201)
    json_ok(api.post('/api/answers', json={'canonical_q': 'Visa sponsorship?', 'answer': 'Private', 'sensitive': True,
                                         'kind': 'eligibility', 'region': 'UK', 'approved': True}), 201)
    base, app_url, start = enter_application(api)
    assert [a['bank_id'] for a in start['answers']] == [answer['id']]
    assert api.post(app_url + '/muse/confirm-packet').status_code == 409
    payload = form_report(start) | {'new_questions': [{'id': 'date', 'label': 'Earliest start date?',
                                                      'type': 'date', 'required': True}]}
    raw = f'Here is your report:\n```cvauto-report\n{json.dumps(payload)}\n```'
    report = json_ok(api.post(app_url + '/muse/import-report', json={'raw': raw}))
    assert report['stage'] == 'PRESUBMIT_REVIEW' and report['cv_upload_verified']
    assert api.post(app_url + '/approve-cp2', json={'report_sha': report['report_sha']}).json()['code'] == 'unresolved_questions'
    corrections = [{'target_id': 'date', 'value': '2028-06-01'}]
    approved = json_ok(api.post(app_url + '/approve-cp2', json={'report_sha': report['report_sha'], 'corrections': corrections}))
    confirm = json_ok(api.post(app_url + '/muse/confirm-packet'))
    assert confirm['cvauto'] == 'CONFIRM_SUBMIT.v1' and confirm['nonce'] != start['nonce']
    assert confirm['approved_report_sha'] == approved['approved_report_sha'] == report['report_sha']
    assert confirm['corrections'] == corrections
    assert api.post(app_url + '/muse/confirm-packet').json()['code'] == 'confirm_already_issued'
    assert api.post(app_url + '/muse/import-receipt', json=receipt_for(start)).status_code == 422
    receipt = json_ok(api.post(app_url + '/muse/import-receipt', json=receipt_for(confirm)))
    details = json_ok(api.get(base))
    assert details['stage'] == 'SUBMITTED' and details['confirmation_ref'] == receipt['confirmation_ref']
    assert [e['type'] for e in details['events']][-4:] == ['start_application', 'report_ready', 'approve_submission', 'receipt']
    assert json_ok(api.patch(app_url + '/tracking', json={'outcome': 'oa', 'assessment_type': 'Coding test'}))['stage'] == 'TRACKING'
    assert json_ok(api.get('/api/health'))['tab_counts']['submitted'] == 1


def test_hash_mismatch_and_late_report_force_reapproval_then_status_is_read_only(api, add_profile):
    base, app_url, start = enter_application(api, review=False)
    form = form_report(start)
    wrong = form | {'cv_upload': form['cv_upload'] | {'sha256': 'f' * 64}}
    blocked = json_ok(api.post(app_url + '/muse/import-report', json=wrong))
    assert blocked['stage'] == 'APPLY_BLOCKED' and not blocked['cv_upload_verified']
    assert api.post(app_url + '/approve-cp2', json={'report_sha': blocked['report_sha']}).status_code == 409
    form['seq'] = 2
    ready = json_ok(api.post(app_url + '/muse/import-report', json=form))
    json_ok(api.post(app_url + '/approve-cp2', json={'report_sha': ready['report_sha']}))
    newer = json_ok(api.post(app_url + '/muse/import-report', json=form | {'seq': 3}))
    assert api.post(app_url + '/muse/confirm-packet').status_code == 409
    assert api.post(app_url + '/approve-cp2', json={'report_sha': ready['report_sha']}).json()['code'] == 'stale_report_approval'
    json_ok(api.post(app_url + '/approve-cp2', json={'report_sha': newer['report_sha']}))
    json_ok(api.post(app_url + '/muse/confirm-packet'))
    json_ok(api.post(app_url + '/muse/outcome-unknown'))
    assert api.post(app_url + '/muse/confirm-packet').status_code == 409
    status = json_ok(api.post(app_url + '/muse/status-packet'))
    assert status['cvauto'] == 'STATUS.v1' and 'Do not click Submit' in status['rules'][0]
    assert json_ok(api.get(base))['stage'] == 'OUTCOME_UNKNOWN'
    json_ok(api.post(app_url + '/muse/import-receipt', json=receipt_for(status)))
    assert json_ok(api.get(base))['stage'] == 'SUBMITTED'


def test_irq_import_round_trip_is_idempotent_and_preserves_legacy_metadata(api):
    export = {'roles': [
        {'id': 71, 'slug': 'old-role', 'company': 'Old Co', 'roleTitle': 'Spring Intern', 'region': 'Hong Kong',
         'fitTotal': 86, 'fitEligibility': 19, 'cvFilename': 'Old.pdf', 'cvVariant': 'ib', 'cvPages': 1,
         'cvFitScore': 73, 'gaps': ['Accounting'], 'status': 'submitted'},
        {'slug': 'old-skip', 'company': 'Example', 'title': 'Archived Role', 'archived': True, 'archivedFrom': 'SHORTLIST',
         'archiveReason': 'Not a fit'},
    ], 'applications': [{'roleId': 71, 'submittedDate': '2028-01-10', 'confirmationRef': 'OLD-7142'}]}
    assert json_ok(api.post('/api/import/irq', json=export)) == {'roles': 2, 'applications': 1, 'cv_versions': 1}
    assert json_ok(api.post('/api/import/irq', json=export)) == {'roles': 0, 'applications': 0, 'cv_versions': 0}
    archived, = json_ok(api.get('/api/roles?tab=archive'))
    assert archived['archived_from'] == 'SHORTLIST' and archived['archive_reason'] == 'Not a fit'
    role = json_ok(api.get('/api/roles/old-role'))
    assert (role['stage'], role['region'], role['fit_total'], role['fit_eligibility']) == ('SUBMITTED', 'HK', 86, 19)
    assert role['cv']['filename'] == 'Old.pdf' and role['cv']['variant'] == 'ib' and role['cv_fit_score'] == 73
    assert role['confirmation_ref'] == 'OLD-7142' and role['application']['submitted_at'] == '2028-01-10'
    assert not role['cv_upload_verified']  # An imported boolean or filename is not cryptographic proof.


def test_revise_cv_starts_new_attempt_without_altering_prior_report(api, add_profile):
    base, app_url, start = enter_application(api, review=False)
    report = json_ok(api.post(app_url + '/muse/import-report', json=form_report(start)))
    draft = json_ok(api.post(app_url + '/revise-cv'))
    assert draft['attempt'] == 2 and draft['report_sha'] is None
    assert json_ok(api.get(base))['stage'] == 'CV_REVIEW'
    cv = json_ok(api.post(base + '/cv/draft'), 201)
    approved = json_ok(api.post(base + '/approve-cp1', json={'cv_version_id': cv['id']}), 201)
    assert approved['id'] == draft['id'] and approved['attempt'] == 2
    assert api.post(app_url + '/approve-cp2', json={'report_sha': report['report_sha']}).status_code == 409
    with api.app.state.store.transaction() as repo:
        assert repo.get('applications', int(app_url.split('/')[-1]))['report_sha'] == report['report_sha']


def test_queued_review_resumes_from_sqlite_when_api_starts(tmp_path):
    store = Store(tmp_path / 'restore.db')
    store.initialize()
    with store.transaction(write=True) as repo:
        repo.insert('profile_facts', id='parser', kind='experience', text='Built a Python parser.', updated_at=now())
        role = create_role(repo, NewRole(company='Northbridge', title='Python Intern', stage='SHORTLIST'))
        cv = draft_role(repo, store, role['id'], 'swe')
        queued = queue_review(repo, cv['id'])
    app = create_app(store.path, token='test')
    with TestClient(app, base_url='http://127.0.0.1:8800', client=('127.0.0.1', 50000),
                    headers={'Authorization': 'Bearer test'}) as client:
        end = time.monotonic() + 10
        while time.monotonic() < end:
            detail = json_ok(client.get(f"/api/roles/{role['id']}"))
            if detail['review_status'] == 'done':
                break
            time.sleep(0.02)
        assert detail['latest_review']['id'] == queued['id'] and detail['review_status'] == 'done'
        assert detail['patches'][0]['grounding'] == 'grounded'


def test_demo_exercises_all_five_tabs_without_network(api):
    demo = json_ok(api.post('/api/seed-demo'))
    assert demo['tab_counts'] == {'choose_jobs': 2, 'review_cv': 2, 'review_application': 1, 'submitted': 1, 'archive': 1}
    assert json_ok(api.post('/api/seed-demo'))['seeded'] is False
    demo_roles = json_ok(api.get('/api/roles?tab=review_cv&sort=fit'))
    assert [r['id'] for r in demo_roles] == ['demo-london-quant', 'demo-hk-swe']
    assert all(r['cv']['ats_text_ok'] and r['cv_fit_score'] for r in demo_roles)
    assert json_ok(api.get('/api/roles/demo-london-quant'))['patches'][0]['grounding'] == 'grounded'
    swe = json_ok(api.get('/api/roles/demo-hk-swe'))
    assert swe['patches'][0]['grounding'] == 'needs_fact'
    assert json_ok(api.get('/api/roles/demo-ib-review'))['cv_upload_verified']
    strategies = json_ok(api.get('/api/profile/archetypes'))
    assert all(strategies[key]['positioning'] for key in ('general', 'quant', 'swe', 'ib'))
    details = json_ok(api.get('/api/profile/application-details'))
    assert (details['legalFirstName'], details['degreeType'], details['hkImmigrationStatus']) == (
        'Alex', 'BSc', 'Hong Kong Permanent Resident (HKPR)')
    assert any('Used SQL queries to generate activity reports' in bullet['text']
               for section in swe['cv']['doc_json']['sections'] for bullet in section['bullets'])


def test_local_origin_cors_and_spa_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv('CVAUTO_DEV_CORS', '1')
    dist = tmp_path / 'dist'
    dist.mkdir()
    (dist / 'index.html').write_text('<title>CV_Auto</title>', encoding='utf-8')
    app = create_app(tmp_path / 'cors.db', token='test', web_dist=dist)
    with TestClient(app, base_url='http://localhost:8800', client=('127.0.0.1', 50000)) as client:
        headers = {'Origin': 'http://localhost:5173', 'Access-Control-Request-Method': 'GET',
                   'Access-Control-Request-Headers': 'Authorization'}
        preflight = client.options('/api/roles', headers=headers)
        assert preflight.status_code == 200 and preflight.headers['Access-Control-Allow-Origin'] == headers['Origin']
        assert client.options('/api/roles', headers=headers | {'Host': 'evil.test'}).status_code == 403
        assert client.get('/api/roles', headers={'Origin': 'null', 'Authorization': 'Bearer test'}).status_code == 403
        assert client.get('/api/roles').status_code == 401
        assert client.get('/api/roles', headers={'Origin': 'http://localhost:8800', 'Authorization': 'Bearer test'}).status_code == 200
        assert client.get('/roles/abc').text == '<title>CV_Auto</title>'
        assert client.get('/api/unknown', headers={'Authorization': 'Bearer test'}).status_code == 404
        assert client.get('/assets/not-present.js').status_code == 404


def test_add_by_link_uses_checked_address_and_preserves_host(api, monkeypatch):
    real_client = httpx.Client

    def resolve(host, port, **kwargs):
        ip = '127.0.0.1' if host == 'private.test' else '1.1.1.1'
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', (ip, port))]

    def response(request):
        assert request.url.host == '1.1.1.1'
        assert request.headers['Host'] == request.extensions['sni_hostname'] == 'job-boards.greenhouse.io'
        return httpx.Response(200, headers={'content-type': 'text/html'}, text=(
            '<title>Engineering Internship</title><p>Application deadline: 2028-07-12</p>'))

    monkeypatch.setattr(socket, 'getaddrinfo', resolve)
    monkeypatch.setattr(httpx, 'Client', lambda **options: real_client(transport=httpx.MockTransport(response), **options))
    role = json_ok(api.post('/api/roles/add-by-link', json={
        'url': 'https://job-boards.greenhouse.io/northbridge/jobs/31415', 'region': 'UK',
    }), 201)
    assert role['company'] == 'Northbridge' and role['title'] == 'Engineering Internship'
    assert role['deadline_at'] == '2028-07-12' and role['ats_req_id'] == '31415'
    with pytest.raises(DomainError, match='public addresses'):
        fetch_jd('https://private.test/job')


def test_muse_rejects_credentials_without_leaving_them_in_artifacts(api, add_profile, caplog):
    _, app_url, start = enter_application(api, review=False)
    secret = 'synthetic-credential-DO-NOT-PERSIST'
    field = form_report(start)['fields'][0] | {'value': secret}
    payloads = [
        {'fields': [field | {'label': 'Confirm password'}]},
        {'fields': [field | {'id': 'accountRecoveryCode'}]},
        {'fields': [field | {'id': 'user.OTPCode'}]},
        {'new_questions': [{'id': 'challenge', 'label': 'Enter your PIN', 'type': 'text', 'required': True}]},
        {'new_questions': [{'id': 'challenge', 'label': 'Verification', 'type': 'password', 'required': True}]},
        {'blockers': [{'detail': {'auth_token': secret}}]},
        {'final_page_summary': f'API key: {secret}'},
    ]
    for invalid in payloads:
        response = api.post(app_url + '/muse/import-report', json=form_report(start) | invalid)
        assert response.status_code == 422 and secret not in response.text
    with pytest.raises(ValidationError):
        StartApplication.model_validate(start | {'fields': {'contact': {'vaultKey': secret}}})
    response = api.post('/api/answers', json={'canonical_q': 'What is the TOTP?', 'answer': secret, 'kind': 'factual'})
    assert response.status_code == 422 and secret not in response.text
    report = json_ok(api.post(app_url + '/muse/import-report', json=form_report(start)))
    approval = {'report_sha': report['report_sha']}
    response = api.post(app_url + '/approve-cp2', json=approval | {
        'corrections': [{'target_id': 'credential.master_password', 'value': secret}],
    })
    assert response.status_code == 422 and secret not in response.text
    json_ok(api.post(app_url + '/approve-cp2', json=approval))
    confirm = json_ok(api.post(app_url + '/muse/confirm-packet'))
    json_ok(api.post(app_url + '/muse/import-receipt', json=receipt_for(confirm)))
    store = api.app.state.store
    with store.transaction() as repo:
        assert secret not in '\n'.join(repo.connection.iterdump())
    assert list(store.artifacts.glob('receipts/*/*.json'))
    assert all(secret.encode() not in path.read_bytes() for path in store.artifacts.rglob('*') if path.is_file())
    assert secret not in caplog.text


def test_cp1_preview_matches_frozen_disclosure_and_excludes_sensitive_defaults(api, add_profile):
    private_keys = ('personalEmail', 'salaryExpectations', 'securityClearanceNotes', 'dealBreakers', 'dreamCompanies',
                    'avoidCompanies', 'industriesAvoid', 'anythingElse', 'addressNotes', 'referencesNote')
    details = {key: f'local-{key}' for key in private_keys} | {
        'applicationEmail': 'forms@example.com', 'rightToWorkUk': 'Yes', 'rightToWorkHk': 'No',
        'diversityGenderValue': 'Local only', 'earliestStart': '2027-06-21',
    }
    json_ok(api.put('/api/profile/application-details', json=details))
    role = json_ok(api.post('/api/roles', json={'company': 'Acme', 'title': 'Engineer', 'region': 'UK',
                                               'ats_url': 'https://ats.example.test/apply'}), 201)
    base = '/api/roles/' + role['id']
    cv = json_ok(api.post(base + '/cv/draft'), 201)
    preview = json_ok(api.get(base + '/cp1-preview'))
    candidates, defaults = preview['outbound_fields'], preview['default_outbound_fields']
    assert set(private_keys) <= candidates.keys()
    assert not set(defaults) & {*private_keys, 'right_to_work_hk', 'rightToWorkHk'}
    assert {'email', 'applicationEmail', 'right_to_work_uk', 'rightToWorkUk', 'earliestStart'} <= set(defaults)
    assert 'diversityGenderValue' not in candidates
    assert preview['documents'] == [{'doc_type': 'cv', 'version_id': cv['id'], 'required': True,
                                     'filename': cv['filename'], 'sha256': cv['pdf_sha256']}]
    assert api.post(base + '/approve-cp1', json={'outbound_fields': ['diversityGenderValue']}).status_code == 422
    assert api.post(base + '/approve-cp1', json={'cover_letter_id': 99}).json()['code'] == 'cover_letter_unavailable'
    selection = {'outbound_fields': ['personalEmail', 'email'], 'preview_sha': preview['preview_sha']}
    json_ok(api.put('/api/profile/application-details', json=details | {'personalEmail': 'different@example.com'}))
    assert api.post(base + '/approve-cp1', json=selection).json()['code'] == 'stale_cp1_preview'
    json_ok(api.put('/api/profile/application-details', json=details))
    app = json_ok(api.post(base + '/approve-cp1', json=selection), 201)
    json_ok(api.put('/api/profile/application-details', json={'personalEmail': 'different@example.com'}))
    packet = json_ok(api.post(f"/api/applications/{app['id']}/muse/start-packet"))
    assert packet['fields'] == app['outbound_fields_json'] == {key: candidates[key] for key in ('personalEmail', 'email')}
    assert packet['documents'] == preview['documents']


@pytest.mark.parametrize(('strategy', 'policy', 'password_rule'), [
    ('human_password_manager', 'create_allowed', False),
    ('human_passwordless', 'existing', False),
    ('muse_secure_store', 'existing', False),
    ('muse_secure_store', 'create_allowed', True),
])
def test_auth_strategy_has_identical_start_rules_in_both_transports(api, add_profile, strategy, policy, password_rule):
    base, _, _ = enter_application(api, review=False)
    store = api.app.state.store
    with store.transaction(write=True) as repo:
        role_id = base.split('/')[-1]
        repo.update('roles', role_id, stage='CV_REVIEW')
        app = manual.approve_cp1(repo, store, role_id, CP1(auth_strategy=strategy, account_policy=policy))
        packets = []
        for transport in ('manual', 'auto'):
            packets.append(manual.start_packet(repo, store, app['id'], transport=transport))
            repo.update('roles', role_id, stage='APPLY_BLOCKED')
    first, second = packets
    assert first['rules'] == second['rules'] and first['account'] == second['account']
    assert ('password_rule' in second['account']) is password_rule
    if strategy.startswith('human_'):
        assert manual.HUMAN_AUTH in first['rules'] and any('mfa_required' in rule for rule in first['rules'])
    if not password_rule:
        with pytest.raises(ValidationError):
            StartApplication.model_validate(first | {'account': first['account'] | {
                'password_rule': 'generate_and_store_in_muse_secure_credentials_store',
            }})


def test_manual_resume_keeps_identity_and_sequence_and_updates_account_registry(api, add_profile):
    role = json_ok(api.post('/api/roles', json={'company': 'Acme', 'title': 'Engineer',
                   'ats_url': 'https://boards.greenhouse.io/acme/jobs/10'}), 201)
    base = '/api/roles/' + role['id']
    json_ok(api.post(base + '/cv/draft'), 201)
    approval = {'account_policy': 'create_allowed', 'account_email': 'alex+acme@example.com', 'vault_item_hint': 'Acme jobs'}
    app = json_ok(api.post(base + '/approve-cp1', json=approval), 201)
    app_url = f"/api/applications/{app['id']}"
    assert api.post(app_url + '/muse/resume-auth').status_code == 409
    start = json_ok(api.post(app_url + '/muse/start-packet'))
    assert start['account']['email'] == approval['account_email'] and start['account']['email'] != start['fields']['email']
    assert 'Acme jobs' not in json.dumps(start)
    domain = 'boards.greenhouse.io'
    blocked = json_ok(api.post(app_url + '/muse/import-report', json=form_report(start, seq=4) | {
        'status': 'BLOCKED', 'blocker_codes': ['email_verification_required'],
        'account': {'domain': domain, 'state': 'pending_email', 'created': True},
    }))
    assert blocked['stage'] == 'APPLY_BLOCKED'
    store = api.app.state.store
    ref = 'https://muse.example.test/side/acme'
    with store.transaction(write=True) as repo:
        # Manual fallback may have an existing Side Chat recorded from a previous auto handoff.
        job = repo.one('SELECT * FROM muse_jobs WHERE nonce=?', start['nonce'])
        repo.update('muse_jobs', job['id'], side_chat_ref=ref)
    account, = json_ok(api.get('/api/accounts'))
    assert account['state'] == 'pending_email' and account['last_verified_at'] is None
    resume = json_ok(api.post(app_url + '/muse/resume-auth'))
    detail = json_ok(api.get(base))
    assert detail['stage'] == 'APPLYING' and detail['resume_packet'] == resume
    assert detail['ats_account']['vault_item_hint'] == 'Acme jobs'
    assert resume['nonce'] != start['nonce'] and resume['application_id'] == start['application_id']
    assert resume['approved_account_domain'] == domain
    assert api.post(app_url + '/muse/start-packet').status_code == 409
    assert api.post(app_url + '/muse/import-report', json=form_report(start, seq=5)).json()['code'] == 'wrong_muse_job'
    resumed_report = form_report(start, seq=4) | {'nonce': resume['nonce'], 'account': {'domain': domain, 'state': 'verified'}}
    assert api.post(app_url + '/muse/import-report', json=resumed_report).json()['code'] == 'stale_report'
    ready = json_ok(api.post(app_url + '/muse/import-report', json=resumed_report | {'seq': 5}))
    assert ready['stage'] == 'PRESUBMIT_REVIEW'
    after = json_ok(api.get(base))['application']
    assert (after['id'], after['attempt'], after['consent_at'], after['report_seq']) == (app['id'], app['attempt'], app['consent_at'], 5)
    with store.transaction() as repo:
        new_job = repo.one("SELECT * FROM muse_jobs WHERE kind='RESUME_AUTH'")
        assert new_job['side_chat_ref'] == ref and new_job['application_id'] == app['id']
    verified, = json_ok(api.get('/api/accounts'))
    assert verified['state'] == 'verified' and verified['last_verified_at'] == after['account_verified_at']
    assert set(verified) == {'id', 'domain', 'tenant', 'email_alias', 'auth_strategy', 'vault_item_hint', 'state',
                             'last_verified_at', 'created_at', 'updated_at'}
    assert json_ok(api.get(base + '/cp1-preview'))['ats_accounts'] == [verified]
    retry = json_ok(api.post(app_url + '/revise-cv'))
    assert retry['attempt'] == 2
    json_ok(api.post(base + '/approve-cp1', json=approval | {'vault_item_hint': 'New item label'}), 201)
    reused, = json_ok(api.get('/api/accounts'))
    assert reused['id'] == account['id'] and reused['last_verified_at'] == verified['last_verified_at']
    assert reused['vault_item_hint'] == 'New item label' and reused['tenant'] == 'acme'


def test_required_cover_letter_hash_blocks_review_and_confirm(api, add_profile):
    _, app_url, start = enter_application(api, review=False)
    store = api.app.state.store
    app_id = int(app_url.split('/')[-1])
    letter = {'doc_type': 'cover_letter', 'version_id': 8, 'filename': 'Letter.pdf', 'sha256': 'b' * 64, 'required': True}
    with store.transaction(write=True) as repo:
        repo.update('applications', app_id, documents_json=[*start['documents'], letter])
    cover_upload = {'doc_type': 'cover_letter', 'uploaded_ok': True, 'sha256': letter['sha256']}
    for seq, upload in ((1, []), (2, [cover_upload | {'sha256': 'f' * 64}])):
        blocked = json_ok(api.post(app_url + '/muse/import-report', json=form_report(start, seq) | {'document_uploads': upload}))
        assert blocked['stage'] == 'APPLY_BLOCKED' and blocked['cv_upload_verified'] and not blocked['documents_upload_verified']
        assert api.post(app_url + '/approve-cp2', json={'report_sha': blocked['report_sha']}).status_code == 409
    ready = json_ok(api.post(app_url + '/muse/import-report', json=form_report(start, 3) | {'document_uploads': [cover_upload]}))
    assert ready['stage'] == 'PRESUBMIT_REVIEW' and ready['documents_upload_verified']
    json_ok(api.post(app_url + '/approve-cp2', json={'report_sha': ready['report_sha']}))
    with store.transaction(write=True) as repo:
        repo.update('applications', app_id, documents_json=[*start['documents'], letter | {'sha256': 'c' * 64}])
    assert api.post(app_url + '/muse/confirm-packet').json()['code'] == 'document_upload_mismatch'


def test_status_rejects_unstructured_oversize_and_unmatched_replies(api, add_profile):
    base, app_url, start = enter_application(api, review=False)
    report = json_ok(api.post(app_url + '/muse/import-report', json=form_report(start)))
    json_ok(api.post(app_url + '/approve-cp2', json={'report_sha': report['report_sha']}))
    json_ok(api.post(app_url + '/muse/confirm-packet'))
    json_ok(api.post(app_url + '/muse/outcome-unknown'))
    packet = json_ok(api.post(app_url + '/muse/status-packet'))
    store, app_id = api.app.state.store, int(app_url.split('/')[-1])
    with store.transaction() as repo:
        job_id = repo.one("SELECT id FROM muse_jobs WHERE kind='STATUS'")['id']
    status = {'cvauto': 'STATUS_REPORT.v1', 'application_id': packet['application_id'], 'nonce': packet['nonce'],
              'submitted': True, 'summary': 'The ATS says submitted; no receipt is visible.'}
    for raw, error_code in (
        ('Unstructured reply https://example.test/review?token=synthetic', 'invalid_muse_packet'),
        (json.dumps(status | {'summary': 'x' * 501}), 'invalid_muse_packet'),
        (json.dumps(status | {'ats_origin': 'https://' + 'x' * 254}), 'invalid_muse_packet'),
        (json.dumps(status | {'summary': 'authToken: synthetic'}), 'invalid_muse_packet'),
        (json.dumps(status | {'nonce': start['nonce']}), 'wrong_muse_job'),
    ):
        with pytest.raises(DomainError) as error:
            MuseAutoDispatcher._import(store, app_id, 'STATUS', packet, job_id, raw)
        assert error.value.code == error_code
    with store.transaction() as repo:
        assert repo.get('muse_jobs', job_id)['raw_reply'] is None
    sanitized = MuseAutoDispatcher._import(store, app_id, 'STATUS', packet, job_id, json.dumps(status | {
        'summary': 'Check https://example.test/review?token=synthetic now.',
    }))
    assert sanitized['status_report']['summary'] == 'Check https://example.test now.'
    assert json_ok(api.get(base))['stage'] == 'OUTCOME_UNKNOWN'  # Only a valid receipt can reconcile submission.


def test_ingest_cleans_boilerplate_and_detects_vendor_and_deadlines():
    html = JDParser()
    html.feed('<head><title>Internship</title></head><nav>Spam</nav><main><h1>Quant Intern</h1>'
              '<p>Applications close: 15 January 2028</p><script>ignore</script></main>')
    text = html.text()
    assert text == 'Quant Intern\nApplications close: 15 January 2028'
    assert detect_deadline(text) == ('2028-01-15', 'fixed')
    assert detect_deadline('Applications reviewed on a rolling basis.') == (None, 'rolling')
    assert detect_ats('https://company.wd3.myworkdayjobs.com/en-US/Work/job/London/Engineer_JR-123/apply') == ('workday', 'JR-123')
    assert detect_ats('https://jobs.lever.co/co/12345678-1234-1234-1234-123456789abc') == ('lever', '12345678-1234-1234-1234-123456789abc')
    assert detect_ats('https://co.taleo.net/careersection/1/jobdetail.ftl?job=4321') == ('taleo', '4321')
    assert detect_ats('https://careers-co.icims.com/jobs/900/job') == ('icims', '900')
