import hashlib
import re
from uuid import uuid4

from cvauto.db.store import DomainError, Repository, Row, Store, now
from cvauto.fit.level1 import score_l1
from cvauto.ingest.fetch_jd import detect_ats, detect_deadline, extract_ats_tenant
from cvauto.ingest.scraper.base import canonical_url_hash, make_dedup_key, web_url
from cvauto.render.draft import build_draft
from cvauto.render.render import save_version

from .fsm import Event, transition_role
from .models import CVDocument, NewRole, Stage, Variant


def create_role(repo: Repository, payload: NewRole, *, ats_tenant: str = '', source_id: int | None = None) -> Row:
    fields = payload.model_dump(exclude={'id', 'slug', 'stage'}, exclude_none=True)
    role_id = payload.id or payload.slug
    if not role_id:
        label = re.sub(r'[^a-z0-9]+', '-', (payload.company + '-' + payload.title).lower()).strip('-')[:105]
        role_id = label or uuid4().hex
        if repo.one('SELECT id FROM roles WHERE id = ?', role_id):
            role_id += '-' + uuid4().hex[:8]
    url = payload.ats_url or payload.job_url
    if url and web_url(url):
        vendor, req_id = detect_ats(url)
        fields['ats_vendor'] = payload.ats_vendor or vendor
        if req_id and not payload.ats_req_id and fields['ats_vendor'] == vendor:
            fields['ats_req_id'] = req_id
        ats_tenant = ats_tenant or extract_ats_tenant(url, fields['ats_vendor'])
    fields.update(ats_tenant=ats_tenant.casefold(), url_hash=canonical_url_hash(url),
                  dedup_key=make_dedup_key(payload.company, payload.title, payload.location), source_id=source_id)
    if payload.jd_text:
        fields['jd_sha'] = hashlib.sha256(payload.jd_text.encode()).hexdigest()
        if not payload.deadline_at and payload.deadline_kind == 'unknown':
            deadline, kind = detect_deadline(payload.jd_text)
            fields.update(deadline_at=deadline, deadline_kind=kind)
    if payload.deadline_at and payload.deadline_kind == 'unknown':
        fields['deadline_kind'] = 'fixed'
    role = repo.insert('roles', id=role_id, stage=Stage.INBOX, created_at=now(), updated_at=now(), **fields)
    repo.event('role', role_id, 'created', to_stage=Stage.INBOX)
    score_l1(repo, role_id)
    return transition_role(repo, role_id, Event.SHORTLIST) if payload.stage == Stage.SHORTLIST else role


def draft_role(repo: Repository, store: Store, role_id: str, variant: Variant) -> Row:
    role = repo.get('roles', role_id)
    if role['stage'] == Stage.INBOX:
        role = transition_role(repo, role_id, Event.SHORTLIST)
    if role['stage'] == Stage.SHORTLIST:
        role = transition_role(repo, role_id, Event.APPROVE_ROLE)
    if role['stage'] == Stage.CV_REVIEW:
        role = transition_role(repo, role_id, Event.REQUEST_REVIEW)
    if role['stage'] != Stage.TAILORING:
        raise DomainError('A CV can only be drafted before CV approval.')
    prior = repo.latest_cv(role_id)
    draft = build_draft(repo.facts(), role, variant, archetypes=repo.profile_section('archetypes'))
    result = save_version(repo, store, role, draft, variant=variant, origin='template', parent_id=prior and prior['id'])
    transition_role(repo, role_id, Event.DRAFT_RENDERED, cv_version_id=result['id'])
    return result


def edit_cv(repo: Repository, store: Store, role_id: str, document: CVDocument,
            variant: Variant | None = None, parent_id: int | None = None) -> Row:
    role = repo.get('roles', role_id)
    prior = repo.latest_cv(role_id)
    if role['stage'] not in (Stage.CV_REVIEW, Stage.TAILORING):
        raise DomainError('Edit the CV during tailoring or CV review.')
    if parent_id is not None and (not prior or prior['id'] != parent_id):
        raise DomainError('The draft changed. Reload before editing.', code='stale_cv')
    result = save_version(repo, store, role, document, variant=variant or (prior and prior['variant']) or 'general',
                          origin='manual', parent_id=prior and prior['id'])
    if role['stage'] == Stage.TAILORING:
        transition_role(repo, role_id, Event.DRAFT_RENDERED, cv_version_id=result['id'])
    else:
        repo.event('role', role_id, 'cv_edited', cv_version_id=result['id'])
    return result
