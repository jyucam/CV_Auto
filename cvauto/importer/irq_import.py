import json
import hashlib
from pathlib import Path
from typing import Any

from cvauto.db.store import DomainError, Repository, now
from cvauto.domain.fsm import PRE_SUBMISSION
from cvauto.domain.models import Stage
from cvauto.fit.level1 import score_l1

FIT = ('total', 'skills', 'eligibility', 'evidence', 'official', 'forum', 'note')
ROLE_FIELDS = ('location', 'job_url', 'ats_url', 'ats_vendor', 'ats_req_id', 'deadline_at', 'deadline_kind',
               'deadline_checked_at', 'jd_text', 'job_summary', 'eligibility_json', 'timing', 'why', 'caveat',
               'gaps_json', 'signals_json', *(f'fit_{key}' for key in FIT))
APP_FIELDS = ('account_domain', 'account_email', 'account_state', 'account_verified_at', 'consent_at', 'outcome',
              'confirmation_ref', 'assessment_type', 'assessment_deadline', 'assessment_status', 'interview_stage',
              'interview_dates_json', 'followup_due', 'notes')
ALIASES = {'company': ('employer',), 'title': ('role', 'roleTitle', 'jobTitle'), 'region': ('country',),
           'job_url': ('link', 'jobLink', 'url'), 'ats_url': ('applyUrl', 'applicationUrl'),
           'deadline_at': ('deadline', 'deadlineDate'), 'eligibility_json': ('eligibility',), 'gaps_json': ('gaps',),
           'signals_json': ('signals',), 'notes': ('trackingNotes',), 'confirmation_ref': ('submittedRef',),
           'interview_dates_json': ('interviewDates',), 'submitted_at': ('submittedDate',), 'role_id': ('slug', 'roleSlug'),
           'filename': ('cvFilename',), 'variant': ('cvVariant',), 'pages': ('cvPages', 'cvOverflowPages'),
           'overflow_lines': ('cvOverflowLines',), 'slack_lines': ('cvSlackLines',), 'ats_text_ok': ('cvAtsTextOk',),
           'pdf_sha256': ('cvSha256', 'cvPdfSha256'), 'doc_json': ('cvDoc', 'cvDocJson'),
           'archive_reason': ('skipReason',), 'approved_at': ('cvApprovedAt',)}


def _value(data: dict, field: str, default: Any = None):
    head, *tail = field.split('_')
    camel = head + ''.join(part.title() for part in tail)
    return next((data[key] for key in (field, camel, *ALIASES.get(field, ())) if data.get(key) is not None), default)


def _truth(value: Any) -> bool:
    return value is True or value == 1 or (isinstance(value, str) and value.strip().lower() in ('yes', 'true', '1'))


def _explicit_stage(value: Any) -> Stage | None:
    if not isinstance(value, str):
        return None
    try:
        return Stage(value.strip().upper().replace('-', '_').replace(' ', '_'))
    except ValueError:
        return None


def _stage(row: dict) -> Stage:
    explicit = _explicit_stage(row.get('stage'))
    if explicit:
        return explicit
    status = str(row.get('status') or '').casefold()
    attempt = str(row.get('attemptStatus') or '').casefold()
    tailoring = str(row.get('tailoringStatus') or '').casefold()
    if status in ('archived', 'skipped') or _truth(row.get('archived')) or row.get('archivedAt'):
        return Stage.ARCHIVED
    if _value(row, 'submitted_at') or _truth(row.get('submittedCheck')) or status == 'submitted' or attempt == 'submitted':
        return Stage.SUBMITTED
    if 'blocked' in (attempt, status):
        return Stage.APPLY_BLOCKED
    if _truth(row.get('formComplete')) or _truth(row.get('finalReviewDone')):
        return Stage.PRESUBMIT_REVIEW
    if attempt in ('applying', 'running', 'filling'):
        return Stage.APPLYING
    if _truth(row.get('cvApproved')) or _value(row, 'approved_at'):
        return Stage.READY_TO_APPLY
    if _value(row, 'filename') or tailoring in ('review', 'drafted', 'ready', 'done') or row.get('cvFitScore') is not None:
        return Stage.CV_REVIEW
    if tailoring in ('queued', 'tailoring', 'running') or _truth(row.get('approved')):
        return Stage.TAILORING
    if _truth(row.get('shortlisted')) or status == 'shortlisted':
        return Stage.SHORTLIST
    return Stage.INBOX


def _region(value: Any) -> str:
    cleaned = str(value or '').strip().casefold()
    if cleaned in ('uk', 'united kingdom', 'great britain', 'gb'):
        return 'UK'
    if cleaned in ('hk', 'hong kong', 'hong kong sar'):
        return 'HK'
    return 'OTHER'


def _cv(repo: Repository, role_id: str, legacy: dict, *, required: bool) -> tuple[dict | None, bool]:
    nested = legacy.get('cv') or legacy.get('cvVersion') or {}
    if isinstance(nested, dict):
        legacy = legacy | nested
    values = {key: _value(legacy, key) for key in ('variant', 'filename', 'pages', 'overflow_lines', 'slack_lines',
                                                   'ats_text_ok', 'pdf_sha256', 'approved_at', 'doc_json')}
    prior = repo.latest_cv(role_id)
    if not any(value is not None for value in values.values()) and (prior or not required):
        return prior, False
    document = values.pop('doc_json') or (prior and prior['doc_json']) or {'contact': {}, 'sections': []}
    if isinstance(document, str):
        document = json.loads(document)
    if values['ats_text_ok'] is not None:
        values['ats_text_ok'] = int(_truth(values['ats_text_ok']))
    if isinstance(values['pages'], int) and isinstance(legacy.get('cvOverflowPages'), int) and not any(
            legacy.get(key) is not None for key in ('pages', 'cvPages')):
        values['pages'] = max(1, values['pages'])
    if prior:
        values = {key: prior[key] if value is None else value for key, value in values.items()}
        if prior['doc_json'] == document and all(prior[key] == value for key, value in values.items()):
            return prior, False
    return repo.insert('cv_versions', role_id=role_id, parent_id=prior['id'] if prior else None,
                       doc_json=document, origin='imported', created_at=now(), **values), True


def _review(repo: Repository, cv: dict, legacy: dict):
    score = _value(legacy, 'cv_fit_score')
    if score is None:
        return
    result = {'schema_version': 'irq_import.v1', 'cv_fit_score': score,
              'weak_points': legacy.get('markupWeakPoints') or [], 'info_questions': legacy.get('markupInfoQuestions') or []}
    if not repo.one('SELECT id FROM cv_reviews WHERE cv_version_id = ? AND provider = ?', cv['id'], 'irq-import'):
        repo.insert('cv_reviews', cv_version_id=cv['id'], provider='irq-import', model='legacy', prompt_ver='irq_import.v1',
                    status='done', cv_fit_score=score, result_json=result, created_at=now())


def import_irq(repo: Repository, export: dict) -> dict[str, int]:
    if not isinstance(export, dict) or any(not isinstance(export.get(key), list) for key in ('roles', 'applications')):
        raise DomainError('Expected an IRQ export with roles and applications arrays.', 422, 'invalid_irq_export')
    if any(not isinstance(row, dict) for key in ('roles', 'applications') for row in export[key]):
        raise DomainError('IRQ roles and applications must be objects.', 422, 'invalid_irq_export')
    counts = dict(roles=0, applications=0, cv_versions=0)
    role_ids: dict[str, str] = {}
    app_facts: dict[str, dict] = {}
    for app in export['applications']:
        key = _value(app, 'role_id')
        if key is not None:
            key = str(key)
            previous = app_facts.get(key)
            if previous is None or int(app.get('attempt') or 1) >= int(previous.get('attempt') or 1):
                app_facts[key] = app
    for legacy in export['roles']:
        role_id = str(legacy.get('slug') or legacy.get('id') or '').strip()
        if not role_id or not _value(legacy, 'company') or not _value(legacy, 'title'):
            raise DomainError('Every imported role needs a slug, company and title.', 422, 'invalid_irq_export')
        role_ids[role_id] = role_id
        if legacy.get('id') is not None:
            role_ids[str(legacy['id'])] = role_id
        extra = app_facts.get(role_id) or app_facts.get(str(legacy.get('id'))) or {}
        if repo.one('SELECT id FROM roles WHERE id = ?', role_id):
            continue
        combined = legacy | extra
        stage = _stage(combined)
        # An application row must not unarchive its parent role.
        if _stage(legacy) == Stage.ARCHIVED:
            stage = Stage.ARCHIVED
        archived_from = (_explicit_stage(_value(legacy, 'archived_from')) or Stage.INBOX) if stage == Stage.ARCHIVED else None
        if archived_from and archived_from not in PRE_SUBMISSION:
            archived_from = Stage.INBOX
        fields = {key: val for key in ROLE_FIELDS if (val := _value(legacy, key)) is not None}
        if fields.get('deadline_at') and not fields.get('deadline_kind'):
            fields['deadline_kind'] = 'fixed'
        if fields.get('jd_text'):
            fields['jd_sha'] = hashlib.sha256(fields['jd_text'].encode()).hexdigest()
        repo.insert('roles', id=role_id, company=_value(legacy, 'company'), title=_value(legacy, 'title'),
                    region=_region(_value(legacy, 'region') or _value(legacy, 'location')), stage=stage, archived_from=archived_from,
                    archive_reason=_value(legacy, 'archive_reason', 'Imported archive') if archived_from else None,
                    created_at=_value(legacy, 'created_at', now()), updated_at=_value(legacy, 'updated_at', now()), **fields)
        repo.event('role', role_id, 'irq_imported', to_stage=stage, legacy=legacy)
        score_l1(repo, role_id)
        counts['roles'] += 1
        cv, created = _cv(repo, role_id, legacy, required=False)
        counts['cv_versions'] += created
        if cv:
            _review(repo, cv, legacy)
    for legacy in sorted(export['applications'], key=lambda r: int(r.get('attempt') or 1)):
        source_role = str(_value(legacy, 'role_id', ''))
        role_id = role_ids.get(source_role, source_role)
        role = repo.get('roles', role_id)
        attempt = int(legacy.get('attempt') or 1)
        if attempt < 1:
            raise DomainError('Imported application attempt must be positive.', 422, 'invalid_irq_export')
        if repo.one('SELECT id FROM applications WHERE role_id = ? AND attempt = ?', role_id, attempt):
            continue
        cv, created = _cv(repo, role_id, legacy, required=True)
        counts['cv_versions'] += created
        _review(repo, cv, legacy)
        fields = {key: value for key in APP_FIELDS if (value := _value(legacy, key)) is not None}
        submitted_at = _value(legacy, 'submitted_at')
        last_attempt = app_facts.get(role_id) or app_facts.get(source_role)
        submitted_stages = (Stage.SUBMITTED, Stage.TRACKING, Stage.CLOSED)
        submitted = (submitted_at or _truth(legacy.get('submittedCheck')) or _stage(legacy) in submitted_stages
                     or (last_attempt is legacy and role['stage'] in submitted_stages))
        approval = _value(legacy, 'submission_approved_at')
        if submitted:
            submitted_at = submitted_at or _value(legacy, 'updated_at') or role['updated_at']
            approval = approval or submitted_at
        policy = _value(legacy, 'account_policy')
        if policy not in ('none', 'existing', 'create_allowed'):
            policy = 'create_allowed' if _truth(legacy.get('accountConsent')) else 'none'
        record = repo.insert('applications', role_id=role_id, attempt=attempt, cv_version_id=cv['id'], account_policy=policy,
                             submitted_at=submitted_at, submission_approved_at=approval, **fields)
        repo.event('application', record['id'], 'irq_imported', legacy=legacy,
                   legacy_approval_timestamp_estimated=bool(submitted and not _value(legacy, 'submission_approved_at')))
        counts['applications'] += 1
    return counts


def read_export(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8-sig'))
