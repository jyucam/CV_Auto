from enum import StrEnum

from cvauto.db.store import DomainError, Repository, Row, now

from .models import Stage


class Event(StrEnum):
    SHORTLIST = 'shortlist'
    APPROVE_ROLE = 'approve_role'
    DRAFT_RENDERED = 'draft_rendered'
    REQUEST_REVIEW = 'request_review'
    APPROVE_CV = 'approve_cv'
    START_APPLICATION = 'start_application'
    RESUME_AUTH = 'resume_auth'
    APPLICATION_BLOCKED = 'application_blocked'
    REPORT_READY = 'report_ready'
    REVISE_CV = 'revise_cv'
    APPROVE_SUBMISSION = 'approve_submission'
    LOST_SUBMISSION = 'lost_submission'
    RECEIPT = 'receipt'
    TRACK = 'track'
    CLOSE = 'close'
    ARCHIVE = 'archive'
    RESTORE = 'restore'


TRANSITIONS = {
    Event.SHORTLIST: ({Stage.INBOX}, Stage.SHORTLIST),
    Event.APPROVE_ROLE: ({Stage.SHORTLIST}, Stage.TAILORING),
    Event.DRAFT_RENDERED: ({Stage.TAILORING}, Stage.CV_REVIEW),
    Event.REQUEST_REVIEW: ({Stage.CV_REVIEW}, Stage.TAILORING),
    Event.APPROVE_CV: ({Stage.CV_REVIEW}, Stage.READY_TO_APPLY),
    Event.START_APPLICATION: ({Stage.READY_TO_APPLY, Stage.APPLY_BLOCKED}, Stage.APPLYING),
    Event.RESUME_AUTH: ({Stage.APPLY_BLOCKED}, Stage.APPLYING),
    Event.APPLICATION_BLOCKED: ({Stage.APPLYING, Stage.APPLY_BLOCKED, Stage.PRESUBMIT_REVIEW, Stage.SUBMITTING}, Stage.APPLY_BLOCKED),
    Event.REPORT_READY: ({Stage.APPLYING, Stage.APPLY_BLOCKED, Stage.PRESUBMIT_REVIEW, Stage.SUBMITTING}, Stage.PRESUBMIT_REVIEW),
    Event.REVISE_CV: ({Stage.PRESUBMIT_REVIEW}, Stage.CV_REVIEW),
    Event.APPROVE_SUBMISSION: ({Stage.PRESUBMIT_REVIEW}, Stage.SUBMITTING),
    Event.LOST_SUBMISSION: ({Stage.SUBMITTING}, Stage.OUTCOME_UNKNOWN),
    Event.RECEIPT: ({Stage.SUBMITTING, Stage.OUTCOME_UNKNOWN}, Stage.SUBMITTED),
    Event.TRACK: ({Stage.SUBMITTED}, Stage.TRACKING),
    Event.CLOSE: ({Stage.TRACKING}, Stage.CLOSED),
}
POST_SUBMISSION = {Stage.SUBMITTED, Stage.TRACKING, Stage.CLOSED}
PRE_SUBMISSION = set(Stage) - POST_SUBMISSION - {Stage.ARCHIVED}


def cv_upload_verified(application: Row | None, cv: Row | None) -> bool:
    if not application or not cv or application['cv_version_id'] != cv['id'] or not cv['pdf_sha256']:
        return False
    report = application['report_json'] or {}
    upload = next((item for item in report.get('document_uploads', []) if item['doc_type'] == 'cv'),
                  report.get('cv_upload') or {})
    return _upload_matches(upload, cv['pdf_sha256'])


def _upload_matches(upload: Row, sha256: str) -> bool:
    return upload.get('uploaded_ok') is True and upload.get('sha256') == sha256


def documents_upload_verified(application: Row | None, cv: Row | None) -> bool:
    if not cv_upload_verified(application, cv):
        return False
    uploads = {item['doc_type']: item for item in application['report_json'].get('document_uploads', [])}
    return all(
        (doc['version_id'] == cv['id'] and doc['sha256'] == cv['pdf_sha256'] if doc['doc_type'] == 'cv'
         else _upload_matches(uploads.get(doc['doc_type'], {}), doc['sha256']))
        for doc in application.get('documents_json') or [] if doc.get('required', True)
    )


def guard_submission(application: Row, cv: Row):
    if (not application['submission_approved_at'] or not application['report_sha']
            or application['approved_report_sha'] != application['report_sha']):
        raise DomainError('Approve the current form report before submitting.', code='stale_report_approval')
    if not documents_upload_verified(application, cv):
        if not cv_upload_verified(application, cv):
            raise DomainError('The uploaded CV does not match the approved PDF.', code='cv_upload_mismatch')
        raise DomainError('A required upload does not match the approved document.', code='document_upload_mismatch')


def transition_role(repo: Repository, role_id: str, event: Event, *, reason: str | None = None,
                    cv_version_id: int | None = None, application_id: int | None = None) -> Row:
    role = repo.get('roles', role_id)
    current = Stage(role['stage'])
    updates = {}
    if event == Event.ARCHIVE:
        if current not in PRE_SUBMISSION or not reason or not reason.strip():
            raise DomainError('Only pre-submission roles can be archived, with a reason.')
        target = Stage.ARCHIVED
        updates = {'archived_from': current, 'archive_reason': reason.strip()}
    elif event == Event.RESTORE:
        if current != Stage.ARCHIVED or role['archived_from'] not in PRE_SUBMISSION:
            raise DomainError('This role has no stage to restore.')
        target = Stage(role['archived_from'])
        updates = {'archived_from': None, 'archive_reason': None}
    else:
        sources, target = TRANSITIONS[event]
        if current not in sources:
            raise DomainError(f'{event.value} is not allowed from {current.value}.')

    if target == Stage.READY_TO_APPLY:
        cv = repo.get('cv_versions', cv_version_id) if cv_version_id is not None else repo.latest_cv(role_id)
        if not cv or cv['role_id'] != role_id or not cv['approved_at'] or cv['pages'] != 1 or cv['ats_text_ok'] != 1:
            raise DomainError('Approve an ATS-readable one-page CV first.', code='cv_not_approved')
    if target == Stage.SUBMITTING:
        app = repo.latest_application(role_id)
        if not app or (application_id is not None and app['id'] != application_id):
            raise DomainError('Only the latest application attempt can be submitted.')
        guard_submission(app, repo.get('cv_versions', app['cv_version_id']))
    updated = repo.update('roles', role_id, stage=target, updated_at=now(), **updates)
    repo.event('role', role_id, event, from_stage=current, to_stage=target, reason=reason,
               cv_version_id=cv_version_id, application_id=application_id)
    return updated
