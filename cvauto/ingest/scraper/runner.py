import hashlib

from cvauto.db.store import DomainError, Repository, Row, Store, now
from cvauto.domain.models import NewRole, Stage
from cvauto.domain.roles import create_role
from cvauto.fit.level1 import score_l1
from cvauto.ingest.fetch_jd import detect_ats, extract_ats_tenant, fetch_public

from . import ashby, feeds, greenhouse, lever
from .base import Fetcher, FetchRun, ScrapedJob, canonical_url_hash, infer_region, make_dedup_key, matches, validate_config

_ADAPTERS = {'greenhouse': greenhouse.scrape, 'lever': lever.scrape, 'ashby': ashby.scrape,
             'smartrecruiters': feeds.smartrecruiters, 'workable': feeds.workable, 'hn_hiring': feeds.hn_hiring,
             'rss': feeds.rss, 'json_feed': feeds.json_feed}


def _matching_role(repo: Repository, job: ScrapedJob, vendor: str, tenant: str, req_id: str | None) -> Row | None:
    if req_id and (role := repo.one('SELECT * FROM roles WHERE ats_vendor=? AND ats_tenant=? AND ats_req_id=?',
                                    vendor, tenant, req_id)):
        return role
    if role := repo.one('SELECT * FROM roles WHERE url_hash=?', canonical_url_hash(job.url)):
        return role
    # Similar listings within the same ATS can be separate requisitions. Don't override known identities.
    return repo.one("SELECT * FROM roles WHERE dedup_key=? AND NOT (ats_vendor IS ? AND ats_tenant<>'' "
                    "AND ?<>'' AND ats_req_id IS NOT NULL AND ? IS NOT NULL) "
                    "ORDER BY stage='INBOX', created_at, id LIMIT 1",
                    make_dedup_key(job.company, job.title, job.location), vendor, tenant, req_id)


def _save_job(repo: Repository, job: ScrapedJob, source: Row) -> str:
    detected_vendor, detected_id = detect_ats(job.url)
    vendor = job.ats_vendor or detected_vendor
    tenant = job.ats_tenant or extract_ats_tenant(job.url, vendor)
    req_id = job.ats_req_id or (detected_id if vendor == detected_vendor else None)
    role = _matching_role(repo, job, vendor, tenant, req_id)
    if role is None:
        create_role(repo, NewRole(company=job.company, title=job.title, location=job.location or None,
                                  region=infer_region(job.location, source['region_hint']), job_url=job.url,
                                  ats_url=job.url, ats_vendor=vendor, ats_req_id=req_id,
                                  jd_text=job.description or None, deadline_at=job.deadline_at,
                                  deadline_kind=job.deadline_kind), ats_tenant=tenant, source_id=source['id'])
        return 'added_count'
    if role['stage'] == Stage.INBOX:
        jd_sha = hashlib.sha256(job.description.encode()).hexdigest() if job.description else None
        if jd_sha != role['jd_sha'] or job.deadline_at != role['deadline_at']:
            repo.update('roles', role['id'], jd_sha=jd_sha, jd_text=job.description or None, deadline_at=job.deadline_at,
                        deadline_kind=job.deadline_kind, updated_at=now())
            repo.event('role', role['id'], 'scrape_updated', source_id=source['id'])
            score_l1(repo, role['id'])
            return 'updated_count'
    return 'skipped_count'


def run_source(store: Store, source_id: int, *, fetcher: Fetcher | None = None) -> Row:
    with store.transaction() as repo:
        source = repo.get('job_sources', source_id)
    started = now()
    counts = dict(fetched_count=0, added_count=0, updated_count=0, skipped_count=0)
    jobs: list[ScrapedJob] = []
    error = None
    try:
        config = validate_config(source['kind'], source['config_json'])
        run = FetchRun(fetcher or fetch_public, guarded=fetcher is None)
        for job in _ADAPTERS[source['kind']](run, config):
            counts['fetched_count'] += 1
            if job and matches(job, config):
                jobs.append(job)
            else:
                counts['skipped_count'] += 1
    except DomainError as failure:
        error = failure

    with store.transaction(write=True) as repo:
        repo.get('job_sources', source_id)
        for job in jobs:
            counts[_save_job(repo, job, source)] += 1
        finished = now()
        status = 'error' if error else 'ok'
        result = repo.insert('scrape_runs', source_id=source_id, started_at=started, finished_at=finished, status=status,
                             error_code=error.code if error else None, error_detail=str(error) if error else None, **counts)
        repo.update('job_sources', source_id, last_run_at=finished, last_status=status,
                    last_error=result['error_detail'], updated_at=finished)
        repo.event('job_source', source_id, 'scrape_run', run_id=result['id'], status=status,
                   error_code=result['error_code'], **counts)
        return result


def _run_sources(store: Store, sources: list[Row], fetcher: Fetcher | None) -> list[Row]:
    results = []
    for source in sources:
        try:
            results.append(run_source(store, source['id'], fetcher=fetcher))
        except DomainError as error:
            if error.code != 'not_found':
                raise
            # The source was deleted after this batch selected it.
    return results


def run_all_sources(store: Store, *, fetcher: Fetcher | None = None) -> list[Row]:
    with store.transaction() as repo:
        sources = repo.all('SELECT id FROM job_sources WHERE enabled=1 ORDER BY id')
    return _run_sources(store, sources, fetcher)


def run_due_sources(store: Store, *, fetcher: Fetcher | None = None) -> list[Row]:
    with store.transaction() as repo:
        sources = repo.all('SELECT id FROM job_sources WHERE enabled=1 AND '
                           "julianday(coalesce(last_run_at, created_at)) + poll_interval_mins / 1440.0 <= julianday('now') ORDER BY id")
    return _run_sources(store, sources, fetcher)
