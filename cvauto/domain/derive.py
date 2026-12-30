from datetime import UTC, datetime

from cvauto.db.store import Repository, Row
from cvauto.fit.level1 import profile_revision

from .fsm import POST_SUBMISSION, cv_upload_verified, documents_upload_verified
from .models import Stage

TABS = {
    'choose_jobs': {Stage.INBOX, Stage.SHORTLIST},
    'review_cv': {Stage.TAILORING, Stage.CV_REVIEW},
    'review_application': {Stage.READY_TO_APPLY, Stage.APPLYING, Stage.APPLY_BLOCKED,
                           Stage.PRESUBMIT_REVIEW, Stage.SUBMITTING, Stage.OUTCOME_UNKNOWN},
    'submitted': POST_SUBMISSION,
    'archive': {Stage.ARCHIVED},
}
TAB_BY_STAGE = {stage: tab for tab, stages in TABS.items() for stage in stages}
NEEDS_USER = {Stage.INBOX, Stage.SHORTLIST, Stage.CV_REVIEW, Stage.READY_TO_APPLY, Stage.APPLY_BLOCKED,
              Stage.PRESUBMIT_REVIEW, Stage.OUTCOME_UNKNOWN}


def expired(deadline: str | None) -> bool:
    if not deadline:
        return False
    try:
        if len(deadline) == 10:
            return datetime.fromisoformat(deadline).date() < datetime.now(UTC).date()
        parsed = datetime.fromisoformat(deadline)
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)) < datetime.now(UTC)
    except ValueError:
        return False


def counts(repo: Repository) -> dict:
    tabs = {tab: 0 for tab in TABS}
    needs = tabs.copy()
    for row in repo.all('SELECT stage, count(*) AS total FROM roles GROUP BY stage'):
        tab = TAB_BY_STAGE[row['stage']]
        tabs[tab] += row['total']
        if row['stage'] in NEEDS_USER:
            needs[tab] += row['total']
    return {'tab_counts': tabs, 'needs_user_counts': needs, 'needs_user': sum(needs.values())}


def role_summary(repo: Repository, role: Row, *, detail: bool = False, profile_rev: str | None = None) -> Row:
    fit = {level: repo.one('SELECT score, status, recommended_variant, breakdown_json, error_code, created_at, '
                           'jd_sha, profile_rev FROM role_fit_scores WHERE role_id=? AND level=? ORDER BY id DESC LIMIT 1',
                           role['id'], level) for level in ('l1', 'l2')}
    if any(fit.values()):
        profile_rev = profile_rev or profile_revision(repo)
        for result in filter(None, fit.values()):
            result['stale'] = (result.pop('jd_sha'), result.pop('profile_rev')) != (role['jd_sha'], profile_rev)
    cv = repo.latest_cv(role['id'])
    app = repo.latest_application(role['id'])
    review = (repo.one("SELECT * FROM cv_reviews WHERE cv_version_id = ? AND status = 'done' ORDER BY id DESC LIMIT 1",
                       cv['id']) if cv else None)
    latest_review = (repo.one('SELECT id, status, error_code, round FROM cv_reviews WHERE cv_version_id = ? ORDER BY id DESC LIMIT 1',
                              cv['id']) if cv else None)
    patches = repo.all('SELECT * FROM cv_patches WHERE review_id = ? ORDER BY id', review['id']) if review else []
    staged = [p for p in patches if p['decision'] in ('staged', 'edited') and p['grounding'] == 'grounded']
    report = (app['report_json'] or {}) if app else {}
    app_cv = repo.get('cv_versions', app['cv_version_id']) if app else None
    latest_job = repo.one('SELECT kind, status, transport FROM muse_jobs WHERE application_id = ? ORDER BY id DESC LIMIT 1',
                          app['id']) if app else None
    screening = [field for field in report.get('fields', []) if field.get('kind') == 'screening']
    confirmed = bool(app and app['submission_approved_at'] and app['report_sha']
                     and app['approved_report_sha'] == app['report_sha'])
    corrections = {item['target_id'] for item in app['corrections_json'] or []} if app else set()
    form_fields = report.get('fields', [])
    summary = role | {
        'slug': role['id'], 'tab': TAB_BY_STAGE[role['stage']],
        'needs_user': role['stage'] in NEEDS_USER or bool(latest_job and latest_job['status'] == 'awaiting_sentinel'),
        'deadline_expired': expired(role['deadline_at']), 'cv_upload_verified': cv_upload_verified(app, app_cv),
        'documents_upload_verified': documents_upload_verified(app, app_cv),
        'fit_l1': fit['l1'], 'fit_l2': fit['l2'],
        'cv_fit_score': review['cv_fit_score'] if review else None, 'staged_count': len(staged),
        'review_status': latest_review['status'] if latest_review else None,
        'fixed_weak_points': sorted({point for patch in staged for point in (patch['fixes_json'] or [])}),
        'form_questions_gathered': bool(report),
        'form_complete': report.get('status') == 'READY_FOR_REVIEW' and not (report.get('blockers') or report.get('blocker_codes')),
        'form_fields_total': len(form_fields), 'form_fields_reviewed': len(form_fields) if confirmed else 0,
        'answers_total': len(screening), 'answers_drafted': sum(f.get('value') not in ('', None, []) for f in screening),
        'answers_approved': len(screening) if confirmed else 0,
        'answers_none_needed': bool(report) and not screening and not report.get('new_questions'),
        'pending_corrections': len(corrections) if not (app and app['submitted_at']) else 0,
        'unresolved_decisions': sum(bool(q.get('required')) for q in report.get('new_questions', []) if q['id'] not in corrections),
        'final_review_done': confirmed, 'submitted_check': bool(app and app['submitted_at']),
        'confirmation_saved': bool(app and app['receipt_path']), 'confirmation_ref': app['confirmation_ref'] if app else None,
        'submitted_at': app['submitted_at'] if app else None, 'outcome': app['outcome'] if app else None,
        'assessment_deadline': app['assessment_deadline'] if app else None,
        'followup_due': app['followup_due'] if app else None, 'attempt_status': latest_job and latest_job['status'],
        'attempt_summary': report.get('final_page_summary'), 'application_id': app['id'] if app else None,
        'cv': cv if detail or not cv else {k: v for k, v in cv.items() if k not in {'doc_json', 'pdf_path'}},
    }
    if detail:
        confirm = repo.one("SELECT id FROM muse_jobs WHERE application_id = ? AND kind = 'CONFIRM_SUBMIT' LIMIT 1",
                           app['id']) if app else None
        summary.update(application=app, review=review, latest_review=latest_review, patches=patches,
                       muse_job=latest_job, confirm_issued=bool(confirm),
                       events=repo.all("SELECT * FROM events WHERE entity = 'role' AND entity_id = ? ORDER BY id", role['id']))
    return summary
