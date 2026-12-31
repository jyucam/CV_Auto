import asyncio
import logging
import os
import sqlite3
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote
from uuid import uuid4

import httpx
from fastapi import BackgroundTasks, FastAPI, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBearer
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

from chatproxy_core.errors import ProxyError
from chatproxy_core.security import load_token, local_request, valid_bearer
from cvauto.db.store import DomainError, Repository, Row, Store, now
from cvauto.domain.derive import TABS, counts, role_summary
from cvauto.domain.fsm import POST_SUBMISSION, Event, transition_role
from cvauto.domain.models import (PII, Answer, ApplicationDetails, Archetypes, CLBlock, CVDocument,
                                  CoverLetterDocument, Input, MasterNotes, NewRole, NewSource, ProfileFact,
                                  Region, SourcePatch, Stage, Variant)
from cvauto.domain.profile import clean_fact_data, infer_tags, load_application_details, save_application_details, skill_name
from cvauto.domain.roles import create_role, draft_role, edit_cv
from cvauto.fit.level1 import profile_revision, score_l1
from cvauto.fit.level2 import queue_l2, run_l2
from cvauto.importer.irq_import import import_irq
from cvauto.ingest.fetch_jd import check_deadline, fetch_jd
from cvauto.ingest.scraper.base import validate_config
from cvauto.ingest.scraper.runner import run_all_sources, run_due_sources, run_source
from cvauto.muse_bridge import manual
from cvauto.muse_bridge.auto import MuseAutoDispatcher, recover_interrupted, require_idle_attempt
from cvauto.muse_bridge.schemas import CP1, CP2
from cvauto.render.cover_letter import draft_cover_letter, edit_cover_letter, revert_cover_letter
from cvauto.render.draft import resolve_archetypes
from cvauto.review.archetype_assist import ArchetypePromptRequest, assist_archetype
from cvauto.review.autofix import autofix_review, revert_cv
from cvauto.review.client import PROVIDERS, ReviewClient
from cvauto.review.prompt_edit import prompt_edit_cover_letter, prompt_edit_cv, review_cover_letter
from cvauto.review.service import (answer_question, apply_staged, completed_review, decide_patch, open_questions,
                                   queue_review, review_role)
from cvauto.seed_demo import seed_demo

LOG = logging.getLogger(__name__)


class LocalAPI:
    DEV_ORIGINS = ('http://localhost:5173', 'http://127.0.0.1:5173')

    def __init__(self, app: ASGIApp, *, token: str, port: int, dev: bool):
        if not token:
            raise ValueError('A nonempty local API token is required.')
        self.app, self.token, self.port, self.dev = app, token, port, dev

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        headers = scope['headers']
        hosts = [value for key, value in headers if key == b'host']
        origins = [value for key, value in headers if key == b'origin']
        error = None
        if not local_request(scope, self.port, allow_bare_host=True):
            error = ProxyError('forbidden_origin')
        elif origins and origins != [b'http://' + hosts[0].lower()] and not (
                self.dev and len(origins) == 1 and origins[0].decode('latin-1') in self.DEV_ORIGINS):
            error = ProxyError('forbidden_origin')
        elif ((scope['path'] == '/api' or scope['path'].startswith('/api/')) and not (
                self.dev and scope['method'] == 'OPTIONS' and origins and any(
                    key == b'access-control-request-method' for key, _ in headers))
              and not valid_bearer(headers, self.token)):
            error = ProxyError('invalid_api_key')
        if error:
            await error.response()(scope, receive, send)
        else:
            await self.app(scope, receive, send)


class ByLink(Input):
    url: str
    company: str | None = Field(default=None, min_length=1)
    title: str | None = None
    region: Region = 'OTHER'
    location: str | None = None


class RoleIds(Input):
    role_ids: list[str] = Field(default_factory=list, max_length=100)


class DraftRequest(Input):
    variant: Variant = 'general'


class BulkApprove(RoleIds, DraftRequest):
    role_ids: list[str] = Field(min_length=1, max_length=100)


class ArchiveRequest(Input):
    reason: str = Field(min_length=1)


class EditRequest(Input):
    doc_json: CVDocument
    variant: Variant | None = None
    parent_id: int | None = None


class ReviewRequest(Input):
    strict: bool = False


class PromptEditRequest(ReviewRequest):
    instruction: str = Field(min_length=1, max_length=1000)


class CoverLetterDraftRequest(ReviewRequest):
    variant: Variant | None = None
    use_llm: bool = False


class CoverLetterEditRequest(Input):
    doc_json: CoverLetterDocument
    variant: Variant | None = None
    parent_id: int | None = None


class PatchDecision(Input):
    decision: Literal['pending', 'staged', 'rejected', 'edited']
    final_text: str | None = None


class InfoAnswer(Input):
    question_id: str = Field(min_length=1)
    answer: str = Field(min_length=1)
    fact_id: str | None = Field(default=None, min_length=1)
    pii: PII = 'none'


class Tracking(Input):
    outcome: Literal['pending', 'oa', 'interview', 'offer', 'rejected', 'withdrawn'] | None = None
    assessment_type: str | None = None
    assessment_deadline: str | None = None
    assessment_status: str | None = None
    interview_stage: str | None = None
    interview_dates_json: list[str] | None = None
    followup_due: str | None = None
    notes: str | None = None
    close: bool = False


def _raw(body: dict | str) -> dict | str:
    if isinstance(body, dict) and set(body) == {'raw'} and isinstance(body['raw'], str):
        return body['raw']
    return body


def _answer_fields(repo: Repository, answer: Answer) -> dict:
    payload = answer.model_dump(exclude={'approved'})
    for fact_id in answer.fact_ids_json:
        repo.get('profile_facts', fact_id)
    return payload | {'approved_at': now() if answer.approved else None}


def _fact_values(repo: Repository, payload: ProfileFact) -> dict:
    values = payload.model_dump(exclude={'id'})
    values['data_json'] = clean_fact_data(values['data_json'])
    if not payload.tags and payload.kind not in ('contact', 'eligibility'):
        skills = repo.all("SELECT text, data_json FROM profile_facts WHERE kind = 'skill' ORDER BY id")
        active = [skill_name(skill) for skill in skills if (skill['data_json'] or {}).get('comfort') != 'do_not_list']
        values['tags'] = infer_tags(payload.kind, payload.text, values['data_json'], active)
    return values


def create_app(db_path: str | Path = 'data/cvauto.db', *, artifact_root: str | Path | None = None,
               web_dist: str | Path = 'web/dist', token: str | None = None, port: int = 8800,
               muse_dispatcher: MuseAutoDispatcher | None = None) -> FastAPI:
    store = Store(db_path, artifact_root)
    muse = muse_dispatcher if muse_dispatcher is not None else MuseAutoDispatcher()
    spa = Path(web_dist).resolve()
    dev = os.environ.get('CVAUTO_DEV_CORS') == '1'
    fit_waiters: dict[int, asyncio.Future[Row | DomainError]] = {}

    def fit_completion(job_id: int) -> asyncio.Future[Row | DomainError]:
        if job_id not in fit_waiters:
            fit_waiters[job_id] = asyncio.get_running_loop().create_future()
        return fit_waiters[job_id]

    async def wake_reviews():
        app.state.review_wakeup.set()

    async def drain_reviews(app: FastAPI):
        while True:
            app.state.review_wakeup.clear()
            while True:
                async with app.state.review_lock:
                    with store.transaction() as repo:
                        fit = repo.one("SELECT id, role_id, priority FROM role_fit_scores WHERE level='l2' AND status='queued' "
                                       'ORDER BY priority DESC, id ASC LIMIT 1')
                        cv = (repo.one("SELECT r.id, r.strict, c.role_id FROM cv_reviews r JOIN cv_versions c ON c.id=r.cv_version_id "
                                       "WHERE r.status='queued' ORDER BY r.id LIMIT 1") if not fit or not fit['priority'] else None)
                    pending = cv or fit
                    if not pending:
                        break
                    table = 'cv_reviews' if cv else 'role_fit_scores'
                    job_id = pending['id']
                    waiter = fit_completion(job_id) if not cv else None
                    try:
                        if cv:
                            await review_role(store, cv['role_id'], strict=bool(cv['strict']), queued_id=job_id)
                        else:
                            result = await run_l2(store, pending['role_id'], queued_id=job_id, manual=bool(pending['priority']))
                    except DomainError as error:
                        # The job records its failure; a manual request also receives the error.
                        result = error
                    except Exception as error:
                        LOG.error('%s job %s failed with %s', table, job_id, type(error).__name__)
                        with store.transaction(write=True) as repo:
                            result = repo.update(table, job_id, status='failed',
                                                 error_code='review_failed' if cv else 'fit_failed')
                    if waiter is not None:
                        fit_waiters.pop(job_id).set_result(result)
            await app.state.review_wakeup.wait()

    source_lock = asyncio.Lock()

    async def sync_sources():
        while True:
            await asyncio.sleep(30)
            try:
                async with source_lock:
                    await run_in_threadpool(run_due_sources, store)
                await wake_reviews()
            except sqlite3.OperationalError:
                LOG.exception('Could not sync scheduled job sources.')

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store.initialize()
        with store.transaction(write=True) as repo:
            for table in ('cv_reviews', 'cl_reviews'):
                repo.connection.execute(f"UPDATE {table} SET status='failed', error_code='review_interrupted' "
                                        "WHERE status='running'")
            repo.connection.execute("UPDATE role_fit_scores SET status='failed', error_code='fit_interrupted' "
                                    "WHERE level='l2' AND status='running'")
            recover_interrupted(repo)
        app.state.review_lock = asyncio.Lock()
        app.state.review_wakeup = asyncio.Event()
        workers = [asyncio.create_task(drain_reviews(app)), asyncio.create_task(sync_sources())]
        try:
            yield
        finally:
            for worker in workers:
                worker.cancel()
            for worker in workers:
                with suppress(asyncio.CancelledError):
                    await worker
            await muse.close()

    app = FastAPI(title='CV_Auto', lifespan=lifespan, docs_url=None, redoc_url=None,
                  dependencies=[Security(HTTPBearer(auto_error=False))])
    app.state.store = store
    if dev:
        app.add_middleware(CORSMiddleware, allow_origins=list(LocalAPI.DEV_ORIGINS),
                           allow_methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'],
                           allow_headers=['Authorization', 'Content-Type'])
    # The local trust boundary must also run on browser preflights.
    app.add_middleware(LocalAPI, token=token if token is not None else load_token('cvauto'), port=port, dev=dev)

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, error: DomainError):
        return JSONResponse({'detail': str(error), 'code': error.code}, status_code=error.status)

    @app.exception_handler(sqlite3.IntegrityError)
    async def constraint_error(request: Request, error: sqlite3.IntegrityError):
        return JSONResponse({'detail': 'The record conflicts with existing data or a database constraint.',
                             'code': 'data_conflict'}, status_code=409)

    @app.exception_handler(RequestValidationError)
    async def request_error(request: Request, error: RequestValidationError):
        return JSONResponse({'detail': [{'loc': list(e['loc']), 'msg': e['msg'], 'type': e['type']}
                                        for e in error.errors()]}, status_code=422)

    @app.get('/api/health')
    async def health():
        with store.transaction() as repo:
            status = counts(repo)
            settings = repo.settings()
        client = ReviewClient.from_settings(settings)
        provider_status = 'ready' if client.provider == 'mock' else 'configured'
        if client.provider == 'copilot-web':
            try:
                async with httpx.AsyncClient(timeout=2, trust_env=False) as http:
                    response = await http.get(client.base_url.removesuffix('/').removesuffix('/v1') + '/health')
                    response.raise_for_status()
                    provider_status = response.json()['adapter_state']
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                provider_status = 'unavailable'
        muse_mode = settings['muse.mode']
        muse_status = 'manual' if muse_mode == 'manual' else ('ready' if muse.configured else 'setup_required')
        return {'ok': True, 'review': {'provider': client.provider, 'model': client.model, 'status': provider_status},
                'muse': {'mode': muse_mode, 'status': muse_status}, **status}

    @app.get('/api/sources')
    def sources():
        with store.transaction() as repo:
            return [source | {'latest_run': repo.one('SELECT * FROM scrape_runs WHERE source_id=? ORDER BY id DESC LIMIT 1',
                                                    source['id'])}
                    for source in repo.all('SELECT * FROM job_sources ORDER BY name COLLATE NOCASE, id')]

    @app.post('/api/sources', status_code=201)
    def add_source(payload: NewSource):
        values = payload.model_dump(exclude={'config_json'})
        config = validate_config(payload.kind, payload.config_json).model_dump(exclude_none=True)
        with store.transaction(write=True) as repo:
            source = repo.insert('job_sources', **values, config_json=config, created_at=now(), updated_at=now())
            return source | {'latest_run': None}

    @app.post('/api/sources/run-all')
    async def sync_all_sources():
        async with source_lock:
            result = await run_in_threadpool(run_all_sources, store)
        await wake_reviews()
        return result

    @app.patch('/api/sources/{source_id}')
    def patch_source(source_id: int, payload: SourcePatch):
        updates = payload.model_dump(exclude_unset=True)
        with store.transaction(write=True) as repo:
            source = repo.get('job_sources', source_id)
            if 'config_json' in updates:
                updates['config_json'] = validate_config(source['kind'], updates['config_json']).model_dump(exclude_none=True)
            if updates:
                source = repo.update('job_sources', source_id, updated_at=now(), **updates)
            return source | {'latest_run': repo.one('SELECT * FROM scrape_runs WHERE source_id=? ORDER BY id DESC LIMIT 1', source_id)}

    @app.delete('/api/sources/{source_id}', status_code=204)
    def delete_source(source_id: int):
        with store.transaction(write=True) as repo:
            repo.delete('job_sources', source_id)

    @app.post('/api/sources/{source_id}/run')
    async def sync_source(source_id: int):
        async with source_lock:
            result = await run_in_threadpool(run_source, store, source_id)
        await wake_reviews()
        return result

    @app.get('/api/sources/{source_id}/runs')
    def source_runs(source_id: int):
        with store.transaction() as repo:
            repo.get('job_sources', source_id)
            return repo.all('SELECT * FROM scrape_runs WHERE source_id=? ORDER BY id DESC LIMIT 30', source_id)

    @app.get('/api/roles')
    def roles(tab: str | None = None, region: Region | None = None, search: str | None = None,
              sort: Literal['deadline', 'fit'] = 'deadline'):
        where: list[str] = []
        params: list[Any] = []
        if tab:
            if tab not in TABS:
                raise DomainError('Unknown role tab.', 422, 'invalid_tab')
            stages = sorted(TABS[tab])
            where.append('stage IN (' + ', '.join(['?'] * len(stages)) + ')')
            params.extend(stages)
        if region:
            where.append('region = ?')
            params.append(region)
        if search:
            where.append("instr(lower(company || ' ' || title || ' ' || coalesce(location, '') || ' ' || coalesce(jd_text, '')), lower(?)) > 0")
            params.append(search.strip())
        ordering = 'fit_total DESC NULLS LAST, ' if sort == 'fit' else ''
        condition = ' WHERE ' + ' AND '.join(where) if where else ''
        with store.transaction() as repo:
            rows = repo.all('SELECT * FROM roles' + condition + ' ORDER BY ' + ordering + 'deadline_at NULLS LAST, id', *params)
            revision = profile_revision(repo)
            return [role_summary(repo, row, profile_rev=revision) for row in rows]

    @app.post('/api/roles', status_code=201)
    def add_role(payload: NewRole, background: BackgroundTasks):
        with store.transaction(write=True) as repo:
            result = role_summary(repo, create_role(repo, payload), detail=True)
        background.add_task(wake_reviews)
        return result

    @app.post('/api/roles/add-by-link', status_code=201)
    def add_by_link(payload: ByLink, background: BackgroundTasks):
        jd = fetch_jd(payload.url)
        model = NewRole(company=payload.company or jd.company, title=payload.title or jd.title or 'Internship', region=payload.region,
                        location=payload.location, job_url=payload.url, ats_url=jd.ats_url, ats_vendor=jd.ats_vendor,
                        ats_req_id=jd.ats_req_id, jd_text=jd.jd_text, deadline_at=jd.deadline_at, deadline_kind=jd.deadline_kind)
        with store.transaction(write=True) as repo:
            role = create_role(repo, model)
            result = role_summary(repo, repo.update('roles', role['id'], deadline_checked_at=now()), detail=True)
        background.add_task(wake_reviews)
        return result

    @app.post('/api/fit/l1-all')
    def fit_l1_all(background: BackgroundTasks):
        with store.transaction(write=True) as repo:
            rows = repo.all("SELECT id FROM roles WHERE stage IN ('INBOX','SHORTLIST') ORDER BY id")
            results = [score_l1(repo, row['id']) for row in rows]
        background.add_task(wake_reviews)
        return results

    @app.post('/api/roles/check-deadlines')
    def deadlines(payload: RoleIds | None = None):
        with store.transaction() as repo:
            rows = ([repo.get('roles', role_id) for role_id in dict.fromkeys(payload.role_ids)]
                    if payload and payload.role_ids else repo.all('SELECT * FROM roles ORDER BY id'))
        results = []
        for row in rows:
            try:
                found = check_deadline(row)
                with store.transaction(write=True) as repo:
                    updates = {key: value for key, value in found.items() if key != 'expired'}
                    repo.update('roles', row['id'], updated_at=now(), **updates)
                results.append({'role_id': row['id'], **found})
            except DomainError as error:
                with store.transaction(write=True) as repo:
                    checked_at = now()
                    repo.update('roles', row['id'], deadline_checked_at=checked_at)
                results.append({'role_id': row['id'], 'error': error.code, 'deadline_checked_at': checked_at})
        return results

    async def run_review(role_id: str, *, strict: bool = False):
        async with app.state.review_lock:
            return await review_role(store, role_id, strict=strict)

    def draft_and_enqueue(role_ids: list[str], variant: Variant) -> list[int]:
        with store.transaction(write=True) as repo:
            rows = [repo.get('roles', role_id) for role_id in role_ids]
            if any(row['stage'] != Stage.SHORTLIST for row in rows):
                raise DomainError('Bulk approval is only for shortlisted roles.')
            return [queue_review(repo, draft_role(repo, store, role_id, variant)['id'])['id'] for role_id in role_ids]

    @app.post('/api/roles/bulk-approve', status_code=202)
    async def bulk_approve(payload: BulkApprove):
        role_ids = list(dict.fromkeys(payload.role_ids))
        review_ids = await run_in_threadpool(draft_and_enqueue, role_ids, payload.variant)
        app.state.review_wakeup.set()
        return {'role_ids': role_ids, 'review_ids': review_ids, 'review_status': 'queued'}

    @app.get('/api/roles/{role_id}')
    def role_detail(role_id: str):
        with store.transaction() as repo:
            role = repo.get('roles', role_id)
            detail = role_summary(repo, role, detail=True)
            attempt = detail['application']
            letters = repo.all('SELECT * FROM cover_letters WHERE role_id=? ORDER BY id DESC', role_id)
            letter = letters[0] if letters else None
            cl_review = completed_review(repo, letter['id'], letter=True) if letter else None
            return detail | {
                'ats_account': manual.account_for(repo, role, attempt) if attempt else None,
                'resume_packet': manual.pending_manual_resume(repo, attempt)
                if attempt and role['stage'] == Stage.APPLYING else None,
                'open_questions': open_questions(repo, detail['cv']),
                'cover_letter': letter, 'cover_letters': letters,
                'cl_reviews': repo.all('SELECT r.* FROM cl_reviews r JOIN cover_letters c ON c.id=r.cover_letter_id '
                                       'WHERE c.role_id=? ORDER BY r.id DESC', role_id),
                'cl_patches': repo.all('SELECT * FROM cl_patches WHERE review_id=? ORDER BY id', cl_review['id'])
                if cl_review else [],
            }

    @app.post('/api/roles/{role_id}/fit/l1')
    def fit_l1(role_id: str, background: BackgroundTasks):
        with store.transaction(write=True) as repo:
            row = score_l1(repo, role_id)
        background.add_task(wake_reviews)
        return row

    @app.post('/api/roles/{role_id}/fit/l2')
    async def fit_l2(role_id: str):
        with store.transaction(write=True) as repo:
            job = queue_l2(repo, role_id)
        job_id = job['id']
        if job['status'] == 'running' and job_id not in fit_waiters:
            return job
        completion = fit_completion(job_id)
        await wake_reviews()
        result = await asyncio.shield(completion)
        if isinstance(result, DomainError):
            raise result
        return result

    @app.post('/api/roles/{role_id}/shortlist')
    def shortlist(role_id: str):
        with store.transaction(write=True) as repo:
            return transition_role(repo, role_id, Event.SHORTLIST)

    @app.post('/api/roles/{role_id}/archive')
    def archive(role_id: str, payload: ArchiveRequest):
        with store.transaction(write=True) as repo:
            if attempt := repo.latest_application(role_id):
                require_idle_attempt(repo, attempt['id'])
            return transition_role(repo, role_id, Event.ARCHIVE, reason=payload.reason)

    @app.post('/api/roles/{role_id}/restore')
    def restore(role_id: str):
        with store.transaction(write=True) as repo:
            return transition_role(repo, role_id, Event.RESTORE)

    @app.post('/api/roles/{role_id}/cv/draft', status_code=201)
    def draft(role_id: str, payload: DraftRequest | None = None):
        with store.transaction(write=True) as repo:
            return draft_role(repo, store, role_id, payload.variant if payload else 'general')

    @app.put('/api/roles/{role_id}/cv/edit')
    def edit(role_id: str, payload: EditRequest):
        with store.transaction(write=True) as repo:
            return edit_cv(repo, store, role_id, payload.doc_json, payload.variant, payload.parent_id)

    @app.get('/api/roles/{role_id}/cv/pdf')
    def pdf(role_id: str, version_id: int | None = None):
        with store.transaction() as repo:
            cv = repo.get('cv_versions', version_id) if version_id is not None else repo.latest_cv(role_id)
            if not cv or cv['role_id'] != role_id:
                raise DomainError('No CV PDF for this role.', 404, 'pdf_missing')
        path = manual.verified_pdf(store, cv)
        return Response(path.read_bytes(), media_type='application/pdf', headers={
            'Content-Disposition': "inline; filename*=UTF-8''" + quote(cv['filename']), 'Cache-Control': 'no-store',
        })

    @app.post('/api/roles/{role_id}/reviews', status_code=201)
    async def review(role_id: str, payload: ReviewRequest | None = None):
        return await run_review(role_id, strict=bool(payload and payload.strict))

    @app.post('/api/roles/{role_id}/cv/prompt-edit', status_code=201)
    async def cv_prompt_edit(role_id: str, payload: PromptEditRequest):
        async with app.state.review_lock:
            return await prompt_edit_cv(store, role_id, payload.instruction, strict=payload.strict)

    @app.post('/api/roles/{role_id}/cl/draft', status_code=201)
    async def cl_draft(role_id: str, payload: CoverLetterDraftRequest | None = None):
        payload = payload or CoverLetterDraftRequest()
        if payload.use_llm:
            async with app.state.review_lock:
                return await draft_cover_letter(store, role_id, variant=payload.variant, use_llm=True, strict=payload.strict)
        return await draft_cover_letter(store, role_id, variant=payload.variant)

    @app.put('/api/roles/{role_id}/cl/edit')
    def cl_edit(role_id: str, payload: CoverLetterEditRequest):
        with store.transaction(write=True) as repo:
            return edit_cover_letter(repo, store, role_id, payload.doc_json, payload.variant, payload.parent_id)

    @app.get('/api/roles/{role_id}/cl/pdf')
    def cl_pdf(role_id: str, version_id: int | None = None):
        with store.transaction() as repo:
            letter = repo.get('cover_letters', version_id) if version_id is not None else repo.latest_cover_letter(role_id)
            if not letter or letter['role_id'] != role_id:
                raise DomainError('No cover letter PDF for this role.', 404, 'pdf_missing')
        path = manual.verified_pdf(store, letter, doc_type='cover_letter')
        return Response(path.read_bytes(), media_type='application/pdf', headers={
            'Content-Disposition': "inline; filename*=UTF-8''" + quote(letter['filename']), 'Cache-Control': 'no-store',
        })

    @app.post('/api/roles/{role_id}/cl/revert', status_code=201)
    def cl_revert(role_id: str):
        with store.transaction(write=True) as repo:
            return revert_cover_letter(repo, role_id)

    @app.post('/api/roles/{role_id}/cl/reviews', status_code=201)
    async def cl_review(role_id: str, payload: ReviewRequest | None = None):
        async with app.state.review_lock:
            return await review_cover_letter(store, role_id, strict=bool(payload and payload.strict))

    @app.post('/api/roles/{role_id}/cl/prompt-edit', status_code=201)
    async def cl_prompt_edit(role_id: str, payload: PromptEditRequest):
        async with app.state.review_lock:
            return await prompt_edit_cover_letter(store, role_id, payload.instruction, strict=payload.strict)

    @app.post('/api/cl-patches/{patch_id}/decision')
    def cl_patch_decision(patch_id: int, payload: PatchDecision):
        with store.transaction(write=True) as repo:
            return decide_patch(repo, patch_id, payload.decision, payload.final_text, letter=True)

    @app.post('/api/roles/{role_id}/cl/apply-staged', status_code=201)
    def cl_apply_staged(role_id: str):
        with store.transaction(write=True) as repo:
            return apply_staged(repo, store, role_id, letter=True)

    @app.post('/api/patches/{patch_id}/decision')
    def patch_decision(patch_id: int, payload: PatchDecision):
        with store.transaction(write=True) as repo:
            return decide_patch(repo, patch_id, payload.decision, payload.final_text)

    @app.post('/api/roles/{role_id}/cv/apply-staged', status_code=201)
    def apply_patches(role_id: str):
        with store.transaction(write=True) as repo:
            return apply_staged(repo, store, role_id)

    @app.post('/api/roles/{role_id}/cv/autofix', status_code=201)
    def autofix(role_id: str):
        with store.transaction(write=True) as repo:
            return autofix_review(repo, store, role_id)

    @app.post('/api/roles/{role_id}/cv/revert', status_code=201)
    def revert(role_id: str):
        with store.transaction(write=True) as repo:
            return revert_cv(repo, store, role_id)

    @app.post('/api/roles/{role_id}/info-answers', status_code=201)
    def info_answer(role_id: str, payload: InfoAnswer):
        with store.transaction(write=True) as repo:
            return answer_question(repo, role_id, payload.question_id, payload.answer, payload.fact_id, pii=payload.pii)

    @app.get('/api/accounts')
    def accounts():
        with store.transaction() as repo:
            return repo.all('SELECT * FROM ats_accounts ORDER BY domain, tenant, email_alias')

    @app.get('/api/roles/{role_id}/cp1-preview')
    def cp1_preview(role_id: str, cover_letter_id: int | None = None):
        with store.transaction() as repo:
            return manual.preview_cp1(repo, role_id, cover_letter_id)

    @app.post('/api/roles/{role_id}/approve-cp1', status_code=201)
    def cp1(role_id: str, payload: CP1):
        with store.transaction(write=True) as repo:
            return manual.approve_cp1(repo, store, role_id, payload)

    @app.post('/api/applications/{application_id}/muse/start-packet')
    async def start(application_id: int):
        with store.transaction(write=True) as repo:
            if repo.settings()['muse.mode'] == 'manual':
                return manual.start_packet(repo, store, application_id)
        return await muse.dispatch_start(store, application_id)

    @app.post('/api/applications/{application_id}/muse/resume-auth')
    async def resume_auth(application_id: int):
        with store.transaction(write=True) as repo:
            if repo.settings()['muse.mode'] == 'manual':
                require_idle_attempt(repo, application_id)
                return manual.resume_auth_packet(repo, store, application_id)
        return await muse.dispatch_resume_auth(store, application_id)

    @app.post('/api/applications/{application_id}/muse/import-report')
    def report(application_id: int, payload: dict | str):
        with store.transaction(write=True) as repo:
            require_idle_attempt(repo, application_id)
            return manual.import_report(repo, application_id, _raw(payload))

    @app.post('/api/applications/{application_id}/approve-cp2')
    def cp2(application_id: int, payload: CP2):
        with store.transaction(write=True) as repo:
            return manual.approve_cp2(repo, application_id, payload)

    @app.post('/api/applications/{application_id}/revise-cv')
    def revise_cv(application_id: int):
        with store.transaction(write=True) as repo:
            return manual.revise_cv(repo, application_id)

    @app.post('/api/applications/{application_id}/muse/confirm-packet')
    async def confirm(application_id: int):
        with store.transaction(write=True) as repo:
            if repo.settings()['muse.mode'] == 'manual':
                return manual.confirm_packet(repo, application_id)
        return await muse.dispatch_confirm(store, application_id)

    @app.post('/api/applications/{application_id}/muse/import-receipt')
    def receipt(application_id: int, payload: dict | str):
        with store.transaction(write=True) as repo:
            require_idle_attempt(repo, application_id)
            return manual.import_receipt(repo, store, application_id, _raw(payload))

    @app.post('/api/applications/{application_id}/muse/outcome-unknown')
    def outcome_unknown(application_id: int):
        with store.transaction(write=True) as repo:
            require_idle_attempt(repo, application_id)
            return manual.mark_outcome_unknown(repo, application_id)

    @app.post('/api/applications/{application_id}/muse/status-packet')
    async def status(application_id: int):
        with store.transaction(write=True) as repo:
            if repo.settings()['muse.mode'] == 'manual':
                return manual.status_packet(repo, application_id)
        return await muse.dispatch_status(store, application_id)

    @app.patch('/api/applications/{application_id}/tracking')
    def tracking(application_id: int, payload: Tracking):
        with store.transaction(write=True) as repo:
            _, role, _ = manual.current_application(repo, application_id)
            if role['stage'] not in POST_SUBMISSION:
                raise DomainError('Tracking is only available for submitted applications.')
            updates = payload.model_dump(exclude_unset=True, exclude={'close'})
            result = repo.update('applications', application_id, **updates)
            if role['stage'] == Stage.SUBMITTED:
                role = transition_role(repo, role['id'], Event.TRACK, application_id=application_id)
            if payload.close and role['stage'] != Stage.CLOSED:
                if result['outcome'] not in ('offer', 'rejected', 'withdrawn'):
                    raise DomainError('Record a final outcome before closing this role.')
                role = transition_role(repo, role['id'], Event.CLOSE, application_id=application_id)
            repo.event('application', application_id, 'tracking_updated', fields=sorted(updates))
            return result | {'stage': role['stage']}

    @app.get('/api/profile/archetypes')
    def archetypes() -> Archetypes:
        with store.transaction() as repo:
            return resolve_archetypes(repo.profile_section('archetypes'), legacy_notes=repo.profile_section('master_notes'))

    @app.put('/api/profile/archetypes')
    def update_archetypes(payload: Archetypes) -> Archetypes:
        with store.transaction(write=True) as repo:
            overrides = {slug: config.model_dump(exclude_unset=True) for slug, config in payload.items()}
            repo.set_profile_section('archetypes', overrides)
            return resolve_archetypes(overrides, legacy_notes=repo.profile_section('master_notes'))

    @app.post('/api/profile/archetypes/prompt')
    async def prompt_archetype(payload: ArchetypePromptRequest):
        async with app.state.review_lock:
            return await assist_archetype(store, payload)

    @app.get('/api/profile/cl-blocks')
    def cl_blocks() -> list[CLBlock]:
        with store.transaction() as repo:
            return repo.profile_section('cl_blocks').get('blocks', [])

    @app.put('/api/profile/cl-blocks')
    def update_cl_blocks(payload: list[CLBlock]) -> list[CLBlock]:
        if len({block.id for block in payload}) != len(payload):
            raise DomainError('Cover letter block IDs must be unique.', 422, 'duplicate_cl_block')
        with store.transaction(write=True) as repo:
            facts = {fact['id'] for fact in repo.facts() if fact['pii'] != 'direct'
                     and fact['kind'] not in ('contact', 'eligibility')}
            if any(set(block.fact_ids) - facts for block in payload):
                raise DomainError('Link cover letter blocks only to existing, non-contact evidence.', 422, 'invalid_cl_fact')
            repo.set_profile_section('cl_blocks', {'blocks': [block.model_dump() for block in payload]})
            return payload

    @app.get('/api/profile/master-notes')
    def master_notes() -> MasterNotes:
        with store.transaction() as repo:
            return MasterNotes.model_validate(repo.profile_section('master_notes'))

    @app.put('/api/profile/master-notes')
    def update_master_notes(payload: MasterNotes) -> MasterNotes:
        with store.transaction(write=True) as repo:
            repo.set_profile_section('master_notes', payload.model_dump())
            return payload

    @app.get('/api/profile/application-details')
    def application_details() -> ApplicationDetails:
        with store.transaction() as repo:
            return ApplicationDetails.model_validate(load_application_details(repo))

    @app.put('/api/profile/application-details')
    def update_application_details(payload: ApplicationDetails) -> ApplicationDetails:
        with store.transaction(write=True) as repo:
            return ApplicationDetails.model_validate(save_application_details(repo, payload.model_dump()))

    @app.get('/api/profile/facts')
    def facts():
        with store.transaction() as repo:
            return repo.facts()

    @app.post('/api/profile/facts', status_code=201)
    def add_fact(payload: ProfileFact):
        with store.transaction(write=True) as repo:
            return repo.insert('profile_facts', id=payload.id or 'fact.' + uuid4().hex, updated_at=now(),
                               **_fact_values(repo, payload))

    @app.get('/api/profile/facts/{fact_id}')
    def get_fact(fact_id: str):
        with store.transaction() as repo:
            return repo.get('profile_facts', fact_id)

    @app.put('/api/profile/facts/{fact_id}')
    def update_fact(fact_id: str, payload: ProfileFact):
        if payload.id and payload.id != fact_id:
            raise DomainError('Fact IDs are immutable.', 422)
        with store.transaction(write=True) as repo:
            return repo.update('profile_facts', fact_id, updated_at=now(), **_fact_values(repo, payload))

    @app.delete('/api/profile/facts/{fact_id}', status_code=204)
    def delete_fact(fact_id: str):
        with store.transaction(write=True) as repo:
            repo.delete('profile_facts', fact_id)

    @app.get('/api/answers')
    def answers():
        with store.transaction() as repo:
            return repo.all('SELECT * FROM answer_bank ORDER BY id')

    @app.post('/api/answers', status_code=201)
    def add_answer(payload: Answer):
        with store.transaction(write=True) as repo:
            return repo.insert('answer_bank', **_answer_fields(repo, payload))

    @app.get('/api/answers/{answer_id}')
    def get_answer(answer_id: int):
        with store.transaction() as repo:
            return repo.get('answer_bank', answer_id)

    @app.put('/api/answers/{answer_id}')
    def update_answer(answer_id: int, payload: Answer):
        with store.transaction(write=True) as repo:
            return repo.update('answer_bank', answer_id, **_answer_fields(repo, payload))

    @app.delete('/api/answers/{answer_id}', status_code=204)
    def delete_answer(answer_id: int):
        with store.transaction(write=True) as repo:
            repo.delete('answer_bank', answer_id)

    @app.get('/api/settings')
    def get_settings():
        with store.transaction() as repo:
            return repo.settings()

    @app.put('/api/settings')
    def update_settings(payload: dict[str, str]):
        with store.transaction(write=True) as repo:
            settings = repo.settings()
            if payload.keys() - settings.keys():
                raise DomainError('Unknown settings key.', 422)
            merged = settings | {key: value.strip() for key, value in payload.items()}
            if merged['review.provider'] not in PROVIDERS or merged['muse.mode'] not in ('manual', 'auto'):
                raise DomainError('Choose a supported review provider and Muse mode.', 422)
            if merged['fit.l2_auto_enabled'] not in ('true', 'false'):
                raise DomainError('fit.l2_auto_enabled must be true or false.', 422)
            for key, maximum in (('fit.l2_auto_threshold', 100), ('fit.l2_daily_cap', 150)):
                value = merged[key]
                if not (value.isascii() and value.isdecimal() and len(value) <= 3 and int(value) <= maximum):
                    raise DomainError(f'{key} must be an integer from 0 to {maximum}.', 422)
            ReviewClient.from_settings(merged).validate_config()
            if merged['muse.mode'] != settings['muse.mode'] and muse.lock.locked():
                raise DomainError('Finish the current Muse handoff before changing modes.', code='muse_busy')
            if (any(key.startswith('review.') and settings[key] != merged[key] for key in payload)
                    and (repo.one("SELECT id FROM cv_reviews WHERE status='queued' LIMIT 1")
                         or repo.one("SELECT id FROM role_fit_scores WHERE level='l2' AND status='queued' LIMIT 1"))):
                raise DomainError('Wait for queued reviews to finish before changing providers.')
            repo.set_settings({key: merged[key] for key in payload})
            return merged

    @app.post('/api/import/irq')
    def irq(payload: dict, background: BackgroundTasks):
        with store.transaction(write=True) as repo:
            try:
                result = import_irq(repo, payload)
            except (ValueError, TypeError) as error:
                raise DomainError('Invalid values in the IRQ export.', 422, 'invalid_irq_export') from error
        background.add_task(wake_reviews)
        return result

    @app.post('/api/seed-demo')
    def seed(background: BackgroundTasks):
        result = seed_demo(store)
        background.add_task(wake_reviews)
        return result

    @app.get('/{asset_path:path}', include_in_schema=False)
    def assets(asset_path: str):
        if asset_path == 'api' or asset_path.startswith('api/'):
            raise DomainError('API route not found.', 404, 'not_found')
        asset = (spa / asset_path).resolve()
        if not asset.is_relative_to(spa):
            raise DomainError('File not found.', 404, 'not_found')
        if asset.is_file():
            return FileResponse(asset)
        index = spa / 'index.html'
        if not Path(asset_path).suffix and index.is_file():
            return FileResponse(index)
        raise DomainError('No local frontend build. The API schema is available at /openapi.json.', 404, 'not_found')

    return app
