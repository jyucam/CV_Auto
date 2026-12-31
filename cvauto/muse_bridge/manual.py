import hashlib
import re
import secrets
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import ValidationError

from cvauto.db.store import DomainError, Repository, Row, Store, canonical_json, json_sha, now
from cvauto.domain.fsm import Event, cv_upload_verified, documents_upload_verified, guard_submission, transition_role
from cvauto.domain.models import (ApplicationDetails, AuthStrategy, Stage, credential_assignment, credential_label)
from cvauto.domain.profile import load_application_details
from cvauto.render.draft import keywords, profile_fields

from .schemas import (CP1, CP2, ConfirmSubmit, DocumentRef, DocumentType, FormReviewReport, Packet, ResumeAuth,
                      StartApplication, Status, SubmissionReceipt)

START_RULES = [
    'Use this dedicated Side Chat only. STOP on the final review page BEFORE clicking Submit.',
    'Use the exact PDFs in documents, keeping existing uploads if they match. Hash uploads with sha256sum and report them in document_uploads.',
    'Leave unknown required questions blank and list them in new_questions. Never list credential fields or values.',
    'Leave demographic answers for explicit CP2 review. Use only the approved packet fields and answers.',
    'Overwrite inaccurate ATS CV-autofill fields with packet values and log the changes.',
    'Do not store packet contents or CV text in MEMORY.md. Never expose raw credentials.',
    'Do not navigate outside allowed_domains except an explicit SSO prompt with human approval.',
    'Use only the approved account alias. Do not sign in under policy none or create an account unless policy is create_allowed.',
    'Wait for human Sentinel decisions.',
    'Return FORM_REVIEW_REPORT.v1 in a cvauto-report fenced JSON block, echoing application_id and nonce.',
]
CONFIRM_RULES = [
    'Verify this is the form from the approved report hash. Apply only the listed corrections and recheck all fields.',
    'Do not replace any documents. If an uploaded file or any unapproved field changed, STOP and report it.',
    'Click final Submit only after the user approves any Sentinel confirmation; never bypass a challenge.',
    'Return SUBMISSION_RECEIPT.v1 in a cvauto-report fenced JSON block with the same application_id and nonce.',
]
Transport = Literal['manual', 'auto']
HUMAN_AUTH = 'Only a human may sign in or enter credentials, MFA or a passkey. Stop and ask them to act in the ATS browser.'
AUTH_BLOCKERS = ('account_signup_required', 'account_login_required', 'email_verification_required',
                 'mfa_required', 'captcha_required')
AUTH_BLOCKER_RULE = ('Never solve CAPTCHAs or bypass a challenge. For any auth or challenge you cannot handle under '
                     'the approved strategy, stop and return status=BLOCKED with blocker_codes from: '
                     + ', '.join(AUTH_BLOCKERS) + '.')
FENCE = re.compile(r'^\s*```cvauto-report[ \t]*\r?\n(.*?)^\s*```[ \t]*$', re.M | re.S)
JOB_TERMS = {'and', 'the', 'with', 'your', 'for', 'why', 'what', 'have', 'this', 'from', 'you', 'are', 'job', 'internship'}
SAFE_DEFAULT_OUTBOUND_FIELDS = {
    'name', 'first_name', 'last_name', 'email', 'phone', 'mobile', 'address', 'postcode', 'city',
    'location', 'country', 'linkedin', 'github', 'website', 'university', 'degree', 'grad_year',
    'graduation_date', 'visa_sponsorship', 'availability', 'fullLegalName', 'legalFirstName', 'legalLastName', 'preferredName',
    'applicationEmail', 'linkedinUrl', 'githubUrl', 'portfolioUrl', 'college', 'degreeType', 'course', 'currentYear',
    'courseStart', 'expectedGraduation', 'predictedClassification', 'gpa',
    'englishSpoken', 'englishWritten', 'cantoneseSpoken', 'cantoneseWritten', 'mandarinSpoken', 'chineseWritten',
    'earliestStart', 'latestEnd', 'noticePeriod',
}
REGIONAL_OUTBOUND_FIELDS = {
    'UK': {'ukPhone', 'ukAddressLine1', 'ukAddressLine2', 'ukCity', 'ukPostcode', 'ukCountry',
           'right_to_work_uk', 'rightToWorkUk', 'sponsorshipUk', 'ukImmigrationStatus', 'ukResidencyYears',
           'ukResidencyNotes', 'relocationUk'},
    'HK': {'hkPhone', 'hkAddressLine1', 'hkAddressLine2', 'hkDistrict', 'hkRegion', 'hkCountry',
           'chineseFamilyName', 'chineseGivenName', 'right_to_work_hk', 'rightToWorkHk', 'sponsorshipHk',
           'hkImmigrationStatus', 'hkResidencyYears', 'hkResidencyNotes', 'relocationHk'},
    'OTHER': {'relocationOther'},
}


def wire_id(application_id: int) -> str:
    return f'A-{application_id:04}'


def verified_pdf(store: Store, version: Row, *, doc_type: DocumentType = 'cv') -> Path:
    label = 'CV' if doc_type == 'cv' else 'cover letter'
    if not version['pdf_path'] or not version['pdf_sha256']:
        raise DomainError(f'The {label} has no local PDF. Render it first.', 404, 'pdf_missing')
    path = (store.artifacts / version['pdf_path']).resolve()
    if not path.is_relative_to(store.artifacts) or not path.is_file():
        raise DomainError(f'The stored {label} PDF is missing.', 404, 'pdf_missing')
    if hashlib.sha256(path.read_bytes()).hexdigest() != version['pdf_sha256']:
        raise DomainError(f'The PDF bytes do not match the stored {label} hash.', code=f'{doc_type}_file_mismatch')
    return path


def current_application(repo: Repository, application_id: int) -> tuple[Row, Row, Row]:
    app = repo.get('applications', application_id)
    role = repo.get('roles', app['role_id'])
    if repo.latest_application(role['id'])['id'] != app['id']:
        raise DomainError('Only the latest application attempt can be changed.')
    return app, role, repo.get('cv_versions', app['cv_version_id'])


def _ats_identity(role: Row) -> tuple[str | None, str]:
    parsed = urlsplit(role['ats_url'] or role['job_url'] or '')
    domain = parsed.hostname
    path = parsed.path.strip('/').split('/')
    if domain in ('boards.greenhouse.io', 'job-boards.greenhouse.io', 'jobs.lever.co', 'jobs.eu.lever.co', 'jobs.ashbyhq.com'):
        return domain, path[0].lower()
    if domain and domain.endswith('.myworkdaysite.com') and path[0] == 'recruiting' and len(path) > 1:
        return domain, path[1].lower()
    return domain, ''  # A dedicated ATS host already scopes the account to its tenant.


def account_for(repo: Repository, role: Row, app: Row) -> Row | None:
    domain, tenant = _ats_identity(role)
    if app['account_policy'] != 'none' and domain == app['account_domain'] and app['account_email']:
        return repo.one('SELECT * FROM ats_accounts WHERE domain=? AND tenant=? AND email_alias=?',
                        domain, tenant, app['account_email'])
    return None


def _outbound_fields(repo: Repository, role: Row) -> tuple[dict, list[str]]:
    defaults = SAFE_DEFAULT_OUTBOUND_FIELDS | REGIONAL_OUTBOUND_FIELDS[role['region']]
    known = SAFE_DEFAULT_OUTBOUND_FIELDS.union(*REGIONAL_OUTBOUND_FIELDS.values()) | ApplicationDetails.model_fields.keys()
    fields = profile_fields(repo.facts(), eligibility=True) | {
        key: value for key, value in load_application_details(repo).items() if value
    }
    if not (fields.get('first_name') or fields.get('last_name')):
        first, last = fields.get('legalFirstName', ''), fields.get('legalLastName', '')
        if not (first or last) and isinstance(fields.get('name'), str):
            first, _, last = fields['name'].partition(' ')
        fields.update(first_name=first, last_name=last)
    candidates = {key: value for key, value in sorted(fields.items())
                  if key in known and not key.casefold().startswith('diversity') and value != ''
                  and isinstance(value, (str, int, float, bool))
                  and not (isinstance(value, str) and credential_assignment(value))}
    return candidates, sorted(defaults & candidates.keys())


def _document(version: Row, doc_type: DocumentType = 'cv') -> dict:
    if not version['filename'] or not version['pdf_sha256']:
        raise DomainError('The selected document has no local PDF. Render it first.', 404, 'pdf_missing')
    return DocumentRef(doc_type=doc_type, version_id=version['id'], filename=version['filename'],
                       sha256=version['pdf_sha256'], required=True).model_dump()


def _role_cover_letter(repo: Repository, role_id: str, version_id: int) -> Row:
    letter = repo.one('SELECT * FROM cover_letters WHERE id=? AND role_id=?', version_id, role_id)
    if not letter:
        raise DomainError('Cover letter not found for this role.', 422, 'cover_letter_unavailable')
    return letter


def verified_documents(store: Store, cv: Row, documents: list[dict], *, repo: Repository | None = None) -> list[Path]:
    paths = []
    for document in documents:
        kind = document['doc_type']
        version = cv
        if kind == 'cover_letter':
            if repo is None:
                raise DomainError('The cover letter approval cannot be verified.', code='cl_not_approved')
            version = _role_cover_letter(repo, cv['role_id'], document['version_id'])
            if not version['approved_at'] or version['pages'] != 1 or version['ats_text_ok'] != 1:
                raise DomainError('Approve an ATS-readable one-page cover letter first.', code='cl_not_approved')
        if document != _document(version, kind):
            raise DomainError('The manifest does not match the approved PDF.', code=f'{kind}_file_mismatch')
        paths.append(verified_pdf(store, version, doc_type=kind))
    return paths


def _cp1_disclosure(repo: Repository, role: Row, cv: Row | None, letter: Row | None = None) -> dict:
    fields, defaults = _outbound_fields(repo, role)
    domain, _ = _ats_identity(role)
    documents = [_document(cv)] if cv and cv['filename'] and cv['pdf_sha256'] else []
    if letter:
        documents.append(_document(letter, 'cover_letter'))
    return {'ats_domain': domain, 'outbound_fields': fields, 'default_outbound_fields': defaults, 'documents': documents}


def preview_cp1(repo: Repository, role_id: str, cover_letter_id: int | None = None) -> dict:
    role = repo.get('roles', role_id)
    selected = _role_cover_letter(repo, role_id, cover_letter_id) if cover_letter_id is not None else None
    latest = repo.latest_cover_letter(role_id)
    disclosure = _cp1_disclosure(repo, role, repo.latest_cv(role_id), selected)
    domain, tenant = _ats_identity(role)
    metadata = {k: v for k, v in latest.items() if k not in ('doc_json', 'pdf_path')} if latest else None
    return disclosure | {'latest_cover_letter': metadata, 'preview_sha': json_sha(disclosure), 'ats_accounts': repo.all(
        'SELECT * FROM ats_accounts WHERE domain=? AND tenant=? ORDER BY email_alias', domain, tenant)}


def approve_cp1(repo: Repository, store: Store, role_id: str, approval: CP1) -> Row:
    role = repo.get('roles', role_id)
    cv = repo.latest_cv(role_id)
    if role['stage'] != Stage.CV_REVIEW or not cv or (approval.cv_version_id is not None and approval.cv_version_id != cv['id']):
        raise DomainError('Approve the current CV while the role is in CV review.')
    if cv['pages'] != 1 or cv['ats_text_ok'] != 1:
        raise DomainError('Approve an ATS-readable one-page CV first.', code='cv_not_approved')
    verified_pdf(store, cv)
    domain, tenant = _ats_identity(role)
    if approval.account_domain and approval.account_domain.lower() != domain:
        raise DomainError('Account domain must match the role ATS domain.', 422)
    letter = None
    if approval.cover_letter_id is not None:
        letter = _role_cover_letter(repo, role_id, approval.cover_letter_id)
        if letter['pages'] != 1 or letter['ats_text_ok'] != 1:
            raise DomainError('Approve an ATS-readable one-page cover letter first.', code='cl_not_approved')
        verified_pdf(store, letter, doc_type='cover_letter')
    disclosure = _cp1_disclosure(repo, role, cv, letter)
    if approval.preview_sha is not None and approval.preview_sha.lower() != json_sha(disclosure):
        raise DomainError('The CP1 preview changed. Review the current disclosure before approving.', code='stale_cp1_preview')
    fields = disclosure['outbound_fields']
    allowed = disclosure['default_outbound_fields'] if approval.outbound_fields is None else approval.outbound_fields
    if set(allowed) - fields.keys():
        raise DomainError('Select only available, non-demographic fields from the CP1 preview.', 422, 'invalid_outbound_fields')
    timestamp = now()
    alias = (approval.account_email or None) if approval.account_policy != 'none' else None
    if approval.vault_item_hint and not alias:
        raise DomainError('A vault item hint needs an account email alias.', 422, 'account_alias_required')
    if alias:
        if not domain:
            raise DomainError('Set the ATS domain before approving an account alias.', 422)
        repo.connection.execute('''INSERT INTO ats_accounts
            (domain, tenant, email_alias, auth_strategy, vault_item_hint, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (domain, tenant, email_alias) DO UPDATE SET
            auth_strategy=excluded.auth_strategy, updated_at=excluded.updated_at,
            vault_item_hint=coalesce(excluded.vault_item_hint, ats_accounts.vault_item_hint)''',
            (domain, tenant, alias, approval.auth_strategy, approval.vault_item_hint or None, timestamp, timestamp))
    preceding = repo.latest_application(role_id)
    values = {'cv_version_id': cv['id'], 'account_policy': approval.account_policy, 'account_domain': domain,
              'auth_strategy': approval.auth_strategy, 'account_email': alias, 'account_state': 'unknown',
              'documents_json': disclosure['documents'], 'outbound_fields_json': {key: fields[key] for key in allowed},
              'consent_at': timestamp, 'outcome': 'pending'}
    if preceding and not preceding['consent_at'] and repo.one(
            "SELECT id FROM events WHERE entity='application' AND entity_id=? AND type='revision_started'", str(preceding['id'])):
        app = repo.update('applications', preceding['id'], **values)
    else:
        app = repo.insert('applications', role_id=role_id, attempt=preceding['attempt'] + 1 if preceding else 1, **values)
    if not cv['approved_at']:
        repo.update('cv_versions', cv['id'], approved_at=timestamp)
    if letter and not letter['approved_at']:
        repo.update('cover_letters', letter['id'], approved_at=timestamp)
    transition_role(repo, role_id, Event.APPROVE_CV, cv_version_id=cv['id'], application_id=app['id'])
    return app


def revise_cv(repo: Repository, application_id: int) -> Row:
    app, role, cv = current_application(repo, application_id)
    transition_role(repo, role['id'], Event.REVISE_CV, application_id=application_id)
    draft = repo.insert('applications', role_id=role['id'], attempt=app['attempt'] + 1, cv_version_id=cv['id'],
                        account_policy='none', account_state='unknown', outcome='pending')
    repo.event('application', draft['id'], 'revision_started', prior_application_id=application_id)
    return draft


def _job(repo: Repository, app: Row, kind: str, nonce: str, transport: Transport, *, side_chat_ref: str | None = None):
    return repo.insert('muse_jobs', application_id=app['id'], kind=kind, transport=transport, nonce=nonce,
                       side_chat_ref=side_chat_ref,
                       status='queued' if transport == 'auto' else 'sent',
                       sent_at=None if transport == 'auto' else now())


def _answers(repo: Repository, role: Row) -> list[Row]:
    context = keywords(' '.join(role[key] or '' for key in ('company', 'title', 'jd_text'))) - JOB_TERMS
    rows = repo.all("SELECT * FROM answer_bank WHERE approved_at IS NOT NULL AND sensitive = 0 "
                    "AND kind <> 'eeo' AND region IN ('ANY', ?) ORDER BY id", role['region'])
    matched = []
    facts = {fact['id'] for fact in repo.facts()}
    for row in rows:
        questions = [row['canonical_q'], *(row['variants_json'] or [])]
        if any(credential_label(question) for question in questions) or credential_assignment(row['answer']):
            continue  # Older banks may have entries from before credential validation.
        question_words = keywords(' '.join(questions)) - JOB_TERMS
        if set(row['fact_ids_json'] or []) <= facts and (row['kind'] in ('factual', 'eligibility') or question_words & context):
            matched.append({'bank_id': row['id'], 'q': row['canonical_q'], 'a': row['answer']})
            repo.update('answer_bank', row['id'], last_used_at=now(), uses=row['uses'] + 1)
    return matched


def _auth_rules(strategy: AuthStrategy) -> list[str]:
    if strategy == 'none':
        return ['Do not sign in or create an account.', AUTH_BLOCKER_RULE]
    if strategy == 'muse_secure_store':
        return ['Use only the Muse secure credential store for approved sign-in. Never read or echo credential values.',
                AUTH_BLOCKER_RULE]
    return [HUMAN_AUTH, AUTH_BLOCKER_RULE]


def _report_job(repo: Repository, application_id: int) -> Row | None:
    return repo.one("SELECT * FROM muse_jobs WHERE application_id=? AND kind IN ('START_APPLICATION','RESUME_AUTH') "
                    "ORDER BY id DESC LIMIT 1", application_id)


def start_packet(repo: Repository, store: Store, application_id: int, *, transport: Transport = 'manual') -> dict:
    app, role, cv = current_application(repo, application_id)
    stage = role['stage']
    if stage == Stage.APPLYING and app['outbound_fields_json'] is None:
        job = _report_job(repo, application_id)
        if not job or job['kind'] == 'START_APPLICATION':
            # Replace a legacy handoff without redisclosing its old, broader packet.
            stage = transition_role(repo, role['id'], Event.APPLICATION_BLOCKED, application_id=application_id,
                                    reason='Replacing a legacy START handoff.')['stage']
    documents = app['documents_json'] or [_document(cv)]
    if transport == 'manual' and stage == Stage.APPLYING and app['packet_json']:
        job = _report_job(repo, application_id)
        if job and job['kind'] == 'START_APPLICATION' and job['transport'] == 'manual':
            verified_documents(store, cv, documents, repo=repo)
            return app['packet_json']  # Copying the same manual handoff does not create a second job.
    if stage not in (Stage.READY_TO_APPLY, Stage.APPLY_BLOCKED) or not cv['approved_at']:
        raise DomainError('An approved CV and a ready or blocked application are required.')
    verified_documents(store, cv, documents, repo=repo)
    url = role['ats_url'] or role['job_url'] or ''
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None:
        raise DomainError('Set a valid HTTPS ATS or job URL before starting Muse.', 422, 'ats_url_required')
    domain = parsed.hostname
    fields = app['outbound_fields_json']
    if fields is None:  # Pre-Phase 0 consent: never reuse the old packet's broad disclosure.
        candidates, defaults = _outbound_fields(repo, role)
        fields = {key: candidates[key] for key in defaults}
    policy, strategy = app['account_policy'], app['auth_strategy']
    account = {'policy': policy, 'domain': domain, 'auth_strategy': strategy,
               'email': app['account_email'] if policy != 'none' else None}
    if strategy == 'muse_secure_store' and policy == 'create_allowed':
        account['password_rule'] = 'generate_and_store_in_muse_secure_credentials_store'
    nonce = secrets.token_hex(16)
    packet = _parse(StartApplication, {
        'application_id': wire_id(application_id), 'attempt': app['attempt'], 'nonce': nonce,
        'role': {'company': role['company'], 'title': role['title'], 'ats_url': url, 'deadline': role['deadline_at']},
        'cv': {'filename': cv['filename'], 'sha256': cv['pdf_sha256']}, 'documents': documents,
        'account': account,
        'allowed_domains': [domain], 'fields': fields, 'answers': _answers(repo, role),
        'rules': START_RULES + _auth_rules(strategy),
    }).model_dump(mode='json', exclude_none=True)
    repo.update('applications', application_id, packet_json=packet, packet_sha=json_sha(packet),
                documents_json=documents, outbound_fields_json=fields,
                report_json=None, report_sha=None, report_seq=0, corrections_json=None,
                submission_approved_at=None, approved_report_sha=None)
    _job(repo, app, 'START_APPLICATION', nonce, transport)
    transition_role(repo, role['id'], Event.START_APPLICATION, application_id=application_id)
    return packet


def _resume_handoff(app: Row, nonce: str) -> dict:
    return ResumeAuth(application_id=wire_id(app['id']), nonce=nonce, approved_account_domain=app['account_domain'],
                      rules=['Continue the existing form in this Side Chat after the human checkpoint. Do not start over.',
                             'Follow the authentication rules below instead of any earlier instructions to handle credentials.',
                             f'Return a report with seq greater than {app["report_seq"] or 0}.',
                             *START_RULES, *_auth_rules(app['auth_strategy'])]).model_dump(mode='json')


def pending_manual_resume(repo: Repository, app: Row) -> dict | None:
    job = _report_job(repo, app['id'])
    if job and job['kind'] == 'RESUME_AUTH' and job['transport'] == 'manual' and job['status'] == 'sent':
        return _resume_handoff(app, job['nonce'])
    return None


def resume_auth_packet(repo: Repository, store: Store, application_id: int, *, transport: Transport = 'manual') -> dict:
    app, role, _ = current_application(repo, application_id)
    start = repo.one("SELECT side_chat_ref FROM muse_jobs WHERE application_id=? AND kind='START_APPLICATION' "
                     "ORDER BY id DESC LIMIT 1", application_id)
    if role['stage'] != Stage.APPLY_BLOCKED or not start:
        raise DomainError('Resume requires a blocked application with an existing START handoff.')
    ref = start['side_chat_ref']
    if transport == 'auto' and not ref:
        raise DomainError('No saved Side Chat. Switch to manual and use the original chat.', code='side_chat_unavailable')
    if _find_confirm(repo, app):
        raise DomainError('A CONFIRM packet was already issued; do not resume this application.')
    packet = _resume_handoff(app, secrets.token_hex(16))
    _job(repo, app, 'RESUME_AUTH', packet['nonce'], transport, side_chat_ref=ref)
    transition_role(repo, role['id'], Event.RESUME_AUTH, application_id=application_id)
    return packet


def _parse[M: Packet](model: type[M], raw: str | dict) -> M:
    try:
        if isinstance(raw, str):
            blocks = FENCE.findall(raw)
            if len(blocks) > 1:
                raise DomainError('Paste exactly one cvauto-report block.', 422, 'invalid_muse_packet')
            return model.model_validate_json(blocks[0] if blocks else raw)
        return model.model_validate(raw)
    except ValidationError:
        raise DomainError(f'Invalid {model.__name__} payload.', 422, 'invalid_muse_packet') from None


def import_report(repo: Repository, application_id: int, raw: str | dict) -> dict:
    app, role, cv = current_application(repo, application_id)
    report = _parse(FormReviewReport, raw)
    job = _report_job(repo, application_id)
    if (not job or not job['sent_at'] or report.nonce != job['nonce'] or report.application_id != wire_id(application_id)):
        raise DomainError('Report application ID or nonce does not match the active START or RESUME handoff.',
                          422, 'wrong_muse_job')
    if role['stage'] == Stage.SUBMITTING and _find_confirm(repo, app):
        raise DomainError('A CONFIRM packet was already issued. Reconcile that submission before importing anything else.')
    if report.seq <= (app['report_seq'] or 0):
        raise DomainError('This report is stale. Import a newer sequence.', code='stale_report')
    payload = report.model_dump(mode='json', exclude_none=True)
    sha = json_sha(payload)
    with_report = app | {'report_json': payload}
    cv_verified = cv_upload_verified(with_report, cv)
    verified = documents_upload_verified(with_report, cv)
    pending_account = report.account and report.account.state in ('pending_email', 'blocked')
    wrong_account = report.account and (report.account.domain.lower() != app['account_domain']
                                        or (report.account.created and app['account_policy'] != 'create_allowed'))
    blocked = (report.status == 'BLOCKED' or bool(report.blockers or report.blocker_codes)
               or not verified or pending_account or wrong_account)
    account_state = 'blocked' if wrong_account else report.account.state if report.account else app['account_state']
    timestamp = now()
    verified_at = timestamp if report.account and account_state == 'verified' else app['account_verified_at']
    if report.account and not wrong_account and (account := account_for(repo, role, app)):
        repo.update('ats_accounts', account['id'], state=account_state, updated_at=timestamp,
                    last_verified_at=verified_at if account_state == 'verified' else account['last_verified_at'])
    updated = transition_role(repo, role['id'], Event.APPLICATION_BLOCKED if blocked else Event.REPORT_READY,
                              application_id=application_id)
    repo.update('applications', application_id, report_json=payload, report_sha=sha, report_seq=report.seq,
                corrections_json=None, submission_approved_at=None, approved_report_sha=None,
                account_state=account_state, account_verified_at=verified_at)
    repo.update('muse_jobs', job['id'], status='blocked' if blocked else 'reported', done_at=timestamp,
                raw_reply=canonical_json(payload),
                error_code='cv_upload_mismatch' if not cv_verified else 'document_upload_mismatch' if not verified else None)
    return {'role_id': role['id'], 'stage': updated['stage'], 'report_sha': sha, 'cv_upload_verified': cv_verified,
            'documents_upload_verified': verified, 'report': payload}


def approve_cp2(repo: Repository, application_id: int, approval: CP2) -> Row:
    app, role, cv = current_application(repo, application_id)
    if role['stage'] != Stage.PRESUBMIT_REVIEW:
        raise DomainError('CP2 requires a form review report ready for review.')
    report = app['report_json']
    if not report or approval.report_sha.lower() != app['report_sha']:
        raise DomainError('Approve the current form report.', code='stale_report_approval')
    seen = {item.target_id for item in approval.corrections}
    questions = {question['id'] for question in report['new_questions']}
    fields = {field.get('id') or field['label'] for field in report['fields']}
    if len(seen) != len(approval.corrections) or not seen <= questions | fields:
        raise DomainError('Each correction must identify a distinct field or new question in this report.', 422)
    if any(question['required'] and question['id'] not in seen for question in report['new_questions']):
        raise DomainError('Resolve every required question before approving CP2.', code='unresolved_questions')
    updated = repo.update('applications', application_id, submission_approved_at=now(), approved_report_sha=app['report_sha'],
                           corrections_json=[item.model_dump(mode='json') for item in approval.corrections])
    transition_role(repo, role['id'], Event.APPROVE_SUBMISSION, application_id=application_id)
    return updated


def _find_confirm(repo: Repository, app: Row) -> Row | None:
    return repo.one("SELECT * FROM muse_jobs WHERE application_id = ? AND kind = 'CONFIRM_SUBMIT' ORDER BY id DESC LIMIT 1", app['id'])


def confirm_packet(repo: Repository, application_id: int, *, transport: Transport = 'manual') -> dict:
    app, role, cv = current_application(repo, application_id)
    if role['stage'] != Stage.SUBMITTING:
        raise DomainError('Approve the current report at CP2 before building CONFIRM_SUBMIT.')
    guard_submission(app, cv)
    if _find_confirm(repo, app):
        raise DomainError('CONFIRM_SUBMIT was already issued. Do not resend; reconcile with STATUS if needed.',
                          code='confirm_already_issued')
    nonce = secrets.token_hex(16)
    result = ConfirmSubmit(application_id=wire_id(application_id), nonce=nonce,
                           approved_report_sha=app['approved_report_sha'], corrections=app['corrections_json'] or [],
                           rules=CONFIRM_RULES + _auth_rules(app['auth_strategy']))
    _job(repo, app, 'CONFIRM_SUBMIT', nonce, transport)
    return result.model_dump(mode='json')


def mark_outcome_unknown(repo: Repository, application_id: int) -> Row:
    app, role, _ = current_application(repo, application_id)
    job = _find_confirm(repo, app)
    if not job or role['stage'] != Stage.SUBMITTING:
        raise DomainError('An outstanding CONFIRM packet is required to mark the outcome unknown.')
    repo.update('muse_jobs', job['id'], status='outcome_unknown', error_code='outcome_unknown')
    return transition_role(repo, role['id'], Event.LOST_SUBMISSION, application_id=application_id)


def status_packet(repo: Repository, application_id: int, *, transport: Transport = 'manual') -> dict:
    app, role, _ = current_application(repo, application_id)
    if role['stage'] != Stage.OUTCOME_UNKNOWN:
        raise DomainError('STATUS is for read-only reconciliation of an unknown outcome.')
    nonce = secrets.token_hex(16)
    packet = Status(application_id=wire_id(application_id), nonce=nonce, rules=[
        'Report the ATS origin and whether submission succeeded. Do not click Submit, change fields, or retry.',
        'Return SUBMISSION_RECEIPT.v1 if verified; otherwise return STATUS_REPORT.v1 with submitted, ats_origin '
        '(scheme and host only), and a short non-secret summary. Use a cvauto-report block and echo the application ID and nonce.',
        'Do not sign in or request Sentinel approval for a write action. Do not include credentials or URL parameters.',
    ])
    _job(repo, app, 'STATUS', nonce, transport)
    return packet.model_dump(mode='json')


def import_receipt(repo: Repository, store: Store, application_id: int, raw: str | dict, *,
                   expected_job_id: int | None = None) -> Row:
    app, role, cv = current_application(repo, application_id)
    if role['stage'] not in (Stage.SUBMITTING, Stage.OUTCOME_UNKNOWN):
        raise DomainError('A receipt requires a pending or unreconciled submission.')
    guard_submission(app, cv)
    receipt = _parse(SubmissionReceipt, raw)
    job = repo.one("SELECT * FROM muse_jobs WHERE application_id = ? AND nonce = ? AND kind IN ('CONFIRM_SUBMIT','STATUS')",
                   application_id, receipt.nonce)
    if not job or receipt.application_id != wire_id(application_id) or (expected_job_id is not None and job['id'] != expected_job_id):
        raise DomainError('Receipt application ID or nonce does not match an issued handoff.', 422, 'wrong_muse_job')
    payload = receipt.model_dump(mode='json')
    path = store.artifacts / 'receipts' / uuid4().hex / f'{wire_id(application_id)}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json(payload) + '\n', encoding='utf-8')
    updated = repo.update('applications', application_id, submitted_at=receipt.submitted_at.isoformat(),
                          confirmation_ref=receipt.confirmation_ref, receipt_path=str(path.relative_to(store.artifacts)))
    repo.update('muse_jobs', job['id'], status='reported', done_at=now(), raw_reply=canonical_json(payload), error_code=None)
    transition_role(repo, role['id'], Event.RECEIPT, application_id=application_id)
    return updated
