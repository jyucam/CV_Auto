import json
import shutil
import socket
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from cvauto.db.store import DomainError, Store, now
from cvauto.domain.models import NewRole
from cvauto.domain.roles import create_role
from cvauto.ingest.fetch_jd import detect_ats, extract_ats_tenant, fetch_public, html_to_text
from cvauto.ingest.scraper import base
from cvauto.ingest.scraper.runner import run_due_sources, run_source
from cvauto.review.client import ReviewClient


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / 'scrape.db')
    store.initialize()
    return store


@pytest.fixture(autouse=True)
def no_throttle_delay(monkeypatch):
    monkeypatch.setattr(base, 'HOST_INTERVAL', 0)


def add_source(store, kind, config, **values):
    with store.transaction(write=True) as repo:
        return repo.insert('job_sources', kind=kind, name=kind, config_json=config, created_at=now(), updated_at=now(), **values)['id']


def fake_fetch(payload):
    def fetch(url, *, max_bytes, timeout, accept):
        assert 0 < timeout <= 12 and max_bytes == 2 * 1024 * 1024
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return body, url, accept
    return fetch


def greenhouse_item(slug, *, body='<p>Python &amp; SQL</p>', job_id=71, **values):
    return {'id': job_id, 'company_name': 'Acme', 'title': 'Engineer', 'absolute_url': f'https://boards.greenhouse.io/{slug}/jobs/{job_id}',
            'location': {'name': 'London'}, 'content': body, **values}


ASHBY_URL = 'https://jobs.ashbyhq.com/acme/5e3c4567-9ab1-4578-912a-25356f2b986e'
LEVER_ID = '01234567-89ab-cdef-cafe-89abcdef0123'


@pytest.mark.parametrize(('kind', 'config', 'endpoint', 'payload', 'expected'), [
    ('greenhouse', {'slug': 'acme'}, 'https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true',
     {'jobs': [greenhouse_item('acme', body='&lt;p&gt;Python &amp;amp; SQL&lt;/p&gt;')]}, ('Engineer', 'UK', '71', 'Python & SQL')),
    ('lever', {'slug': 'acme'}, 'https://api.lever.co/v0/postings/acme?mode=json',
     [{'id': LEVER_ID, 'text': 'Platform engineer', 'hostedUrl': f'https://jobs.lever.co/acme/{LEVER_ID}',
       'categories': {'location': 'Hong Kong'}, 'description': '<p>Python</p><script>ignore</script>',
       'lists': [{'text': 'Skills', 'content': '<li>SQL</li>'}]}], ('Platform engineer', 'HK', LEVER_ID, 'Python\nSkills\nSQL')),
    ('ashby', {'slug': 'acme'}, 'https://api.ashbyhq.com/posting-api/job-board/acme',
     {'jobs': [{'title': 'Quant', 'location': 'Paris', 'jobUrl': ASHBY_URL, 'descriptionHtml': '<p>Python</p>'},
               {'title': 'Unlisted', 'isListed': False, 'jobUrl': ASHBY_URL + '0'}]},
     ('Quant', 'OTHER', ASHBY_URL.rsplit('/', 1)[1], 'Python')),
    ('smartrecruiters', {'slug': 'acme'}, 'https://api.smartrecruiters.com/v1/companies/acme/postings?limit=50&offset=0',
     {'totalFound': 1, 'content': [{'id': '12345', 'name': 'Engineer', 'location': {'city': 'Bristol', 'country': 'gb'},
                                    'company': {'name': 'Acme'}, 'description': '<p>Python</p>'}]}, ('Engineer', 'UK', '12345', 'Python')),
    ('workable', {'slug': 'acme'}, 'https://apply.workable.com/api/v1/widget/accounts/acme',
     {'jobs': [{'shortcode': 'ABC789', 'title': 'Intern', 'location': {'city': 'Kowloon'}, 'description': '<div>Python</div>'}]},
     ('Intern', 'HK', 'ABC789', 'Python')),
    ('hn_hiring', {'story_id': 42}, 'https://hn.algolia.com/api/v1/items/42',
     {'children': [{'id': 43, 'text': 'Acme | London | Platform engineer | Onsite<p>Python</p>', 'children': [{'text': 'Not a job'}]}]},
     ('Platform engineer', 'UK', None, 'Python')),
    ('rss', {'url': 'https://feeds.example.com/jobs'}, 'https://feeds.example.com/jobs',
     b'<rss version="2.0"><channel><item><title>Engineer</title><company>Acme</company><location>London</location>'
     b'<link>/jobs/42</link><description><![CDATA[<p>Python</p>]]></description></item></channel></rss>', ('Engineer', 'UK', None, 'Python')),
    ('json_feed', {'url': 'https://raw.githubusercontent.com/acme/tracker/main/jobs.json', 'items_path': 'response.rows',
                   'fields': {'title': 'job.role', 'company': 'job.org', 'location': 'places', 'url': 'job.link', 'description': 'body'}},
     'https://raw.githubusercontent.com/acme/tracker/main/jobs.json',
     {'response': {'rows': [{'job': {'role': 'Engineer', 'org': 'Acme', 'link': 'https://acme.example.com/jobs/9'},
                            'places': ['Remote', 'London'], 'body': '<p>Python</p>'}]}}, ('Engineer', 'UK', None, 'Python')),
])
def test_adapters(store, kind, config, endpoint, payload, expected):
    source_id = add_source(store, kind, config)

    def fetch(url, **options):
        assert url == endpoint
        # Acquiring this lock inside the fetch proves there is no scraper write transaction open.
        with store.transaction(write=True) as repo:
            assert repo.get('job_sources', source_id)['kind'] == kind
        return fake_fetch(payload)(url, **options)

    result = run_source(store, source_id, fetcher=fetch)
    assert result['status'] == 'ok' and result['added_count'] == 1
    assert result['skipped_count'] == int(kind == 'ashby')
    with store.transaction() as repo:
        role, = repo.all('SELECT * FROM roles')
        title, region, req_id, description = expected
        assert (role['title'], role['region'], role['ats_req_id']) == (title, region, req_id)
        assert description in role['jd_text'] and '<' not in role['jd_text'] and 'ignore' not in role['jd_text']
        assert role['source_id'] == source_id and role['stage'] == 'INBOX'
        assert role['ats_tenant'] == config.get('slug', '') and role['dedup_key'] and role['url_hash']


def test_smartrecruiters_pagination_is_bounded(store):
    source_id = add_source(store, 'smartrecruiters', {'slug': 'acme', 'max_items': 51})
    requests = []

    def fetch(url, **options):
        query = parse_qs(urlsplit(url).query)
        offset, limit = int(query['offset'][0]), int(query['limit'][0])
        requests.append((offset, limit))
        data = {'totalFound': 900, 'content': [{'id': str(value), 'name': 'Engineer'} for value in range(offset, offset + limit)]}
        return fake_fetch(data)(url, **options)

    assert run_source(store, source_id, fetcher=fetch)['added_count'] == 51
    assert requests == [(0, 50), (50, 1)]


def test_pagination_retains_completed_pages_on_rate_limit(store):
    source_id = add_source(store, 'smartrecruiters', {'slug': 'acme'})
    requests = []

    def fetch(url, **options):
        requests.append(url)
        if len(requests) == 2:
            raise DomainError('Try again later.', 429, 'source_rate_limited')
        return fake_fetch({'totalFound': 9, 'content': [{'id': '1', 'name': 'Engineer'}]})(url, **options)

    result = run_source(store, source_id, fetcher=fetch)
    assert len(requests) == 2 and result['error_code'] == 'source_rate_limited'
    assert (result['fetched_count'], result['added_count']) == (1, 1)


def test_hn_latest_skips_non_hiring_threads(store):
    source_id = add_source(store, 'hn_hiring', {})
    requests = []

    def fetch(url, **options):
        requests.append(urlsplit(url).path)
        data = {'hits': [{'title': 'Ask HN: Who wants to be hired?', 'objectID': '51'},
                         {'title': 'Ask HN: Who is hiring? (January 2028)', 'objectID': '50'}]} if len(requests) == 1 else {
            'children': [{'id': 54, 'text': 'Acme | Backend engineer | Remote<p>Work with Python.</p>'}, {'id': 55, 'text': None}]}
        return fake_fetch(data)(url, **options)

    result = run_source(store, source_id, fetcher=fetch)
    assert requests == ['/api/v1/search_by_date', '/api/v1/items/50']
    assert (result['fetched_count'], result['added_count'], result['skipped_count']) == (2, 1, 1)


@pytest.mark.parametrize('payload', [
    {'jobs': [{'title': 'Engineer', 'company_name': 'Acme', 'candidate_required_location': 'London', 'url': 'https://remotive.com/jobs/1'}]},
    {'data': [{'title': 'Engineer', 'company_name': 'Acme', 'location': 'London', 'url': 'https://www.arbeitnow.com/jobs/1'}]},
    {'jobs': [{'title': 'Engineer', 'companyName': 'Acme', 'locationRestrictions': ['United Kingdom'],
               'applicationLink': 'https://himalayas.app/jobs/1'}]},
])
def test_standard_json_feeds(store, payload):
    source_id = add_source(store, 'json_feed', {'url': 'https://jobs.example.com/jobs.json'})
    assert run_source(store, source_id, fetcher=fake_fetch(payload))['added_count'] == 1
    with store.transaction() as repo:
        assert repo.one('SELECT region, company FROM roles') == {'region': 'UK', 'company': 'Acme'}


def test_atom_and_filters(store):
    source_id = add_source(store, 'rss', {'url': 'https://example.com/atom', 'include_keywords': ['python'],
                                         'exclude_keywords': ['senior'], 'locations': ['remote']}, region_hint='HK')
    entries = ''.join(f'<entry><title>{title}</title><author><name>Acme</name></author><link rel="self" href="/atom/{i}"/>'
                      f'<link href="/jobs/{i}"/><location>{location}</location><summary>{description}</summary></entry>'
                      for i, (title, location, description) in enumerate([
                          ('Engineer', 'Remote', 'Python'), ('Senior engineer', 'Remote', 'Python'),
                          ('Analyst', 'London', 'Python'), ('Designer', 'Remote', 'Design')]))
    payload = f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode()
    result = run_source(store, source_id, fetcher=fake_fetch(payload))
    assert (result['fetched_count'], result['added_count'], result['skipped_count']) == (4, 1, 3)
    with store.transaction() as repo:
        assert repo.one('SELECT region, job_url FROM roles') == {'region': 'HK', 'job_url': 'https://example.com/jobs/0'}


@pytest.mark.parametrize(('declaration', 'encoding'), [('<!DOCTYPE rss SYSTEM "https://example.com/example.dtd">', 'utf-8'),
                                                         ('<!ENTITY entity "text">', 'utf-8'),
                                                         ('<!DOCTYPE rss [<!ENTITY entity "text">]>', 'utf-16')])
def test_xml_rejects_declarations_before_parsing(store, declaration, encoding):
    source_id = add_source(store, 'rss', {'url': 'https://example.com/rss'})
    raw = (declaration + '<rss version="2.0"><channel /></rss>').encode(encoding)
    result = run_source(store, source_id, fetcher=fake_fetch(raw))
    assert result['status'] == 'error' and result['error_code'] == 'invalid_source_feed'
    assert 'DOCTYPE or ENTITY' in result['error_detail'] and result['added_count'] == 0


@pytest.fixture
def network(monkeypatch):
    real_client = httpx.Client
    requests = []

    def resolve(host, port, **kwargs):
        ip = '127.0.0.1' if host == 'private.test' else '1.1.1.1'
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, '', (ip, port))]

    def install(handler):
        def response(request):
            assert request.url.host == '1.1.1.1'
            assert request.headers['host'] == request.extensions['sni_hostname']
            requests.append(request)
            return handler(request)

        def make_client(**options):
            assert options['trust_env'] is False
            return real_client(transport=httpx.MockTransport(response), **options)

        monkeypatch.setattr(socket, 'getaddrinfo', resolve)
        monkeypatch.setattr(httpx, 'Client', make_client)
        return requests
    return install


@pytest.mark.parametrize(('url', 'response', 'limit', 'code', 'request_count'), [
    ('https://private.test/jobs', httpx.Response(200), 64, 'invalid_job_url', 0),
    ('https://public.test/jobs', httpx.Response(302, headers={'Location': 'https://private.test/jobs'}), 64, 'invalid_job_url', 1),
    ('https://public.test/jobs', httpx.Response(200, content=b'x' * 65), 64, 'jd_fetch_failed', 1),
    ('https://public.test/jobs', httpx.Response(403), 64, 'source_blocked', 1),
    ('https://public.test/jobs', httpx.Response(429), 64, 'source_rate_limited', 1),
    ('https://public.test/jobs', httpx.Response(500), 64, 'jd_fetch_failed', 1),
    ('https://public.test/jobs', httpx.Response(302, headers={'Location': '/login'}), 64, 'source_blocked', 1),
    ('https://public.test/jobs', httpx.Response(200, text='<title>Just a moment…</title>'), 64, 'source_blocked', 1),
    ('https://public.test/jobs', httpx.Response(200, text='<form><input type="password"></form>'), 64, 'source_blocked', 1),
])
def test_fetch_public_fails_closed(network, url, response, limit, code, request_count):
    requests = network(lambda request: response)
    with pytest.raises(DomainError) as error:
        fetch_public(url, max_bytes=limit, accept='application/json')
    assert error.value.code == code and len(requests) == request_count
    assert all(request.headers['Accept'] == 'application/json' for request in requests)


def test_dns_lookup_is_bounded(network, monkeypatch):
    requests = network(lambda request: pytest.fail('Do not connect before DNS returns'))
    release = Event()

    def slow_resolver(*args, **kwargs):
        release.wait(2)
        return []

    monkeypatch.setattr(socket, 'getaddrinfo', slow_resolver)
    try:
        with pytest.raises(DomainError) as error:
            fetch_public('https://public.test/', timeout=0.05)
        assert error.value.code == 'jd_fetch_failed' and isinstance(error.value.__cause__, httpx.TimeoutException)
        assert not requests
    finally:
        release.set()


def test_redirect_limit_and_run_request_budget(store, network, monkeypatch):
    def redirect(request):
        hops = int(request.url.path.lstrip('/') or 0)
        return httpx.Response(302, headers={'Location': f'/{hops + 1}'}) if hops < 6 else httpx.Response(200, json=[])

    requests = network(redirect)
    assert fetch_public('https://public.test/0') == (b'[]', 'https://public.test/6', 'application/json')
    assert len(requests) == 7
    requests.clear()
    # A seventh redirect is never followed.
    network(lambda request: httpx.Response(302, headers={'Location': '/'}))
    with pytest.raises(DomainError, match='six redirects'):
        fetch_public('https://public.test/')
    assert len(requests) == 7
    requests.clear()
    monkeypatch.setattr(base, 'MAX_REQUESTS', 2)
    source_id = add_source(store, 'json_feed', {'url': 'https://public.test/'})
    result = run_source(store, source_id)
    assert result['error_code'] == 'source_budget_exceeded' and len(requests) == 2


@pytest.mark.parametrize(('url', 'tenant'), [
    ('https://job-boards.greenhouse.io/Acme/jobs/5', 'acme'),
    ('https://boards.greenhouse.io/embed/job_app?for=Acme&token=3', 'acme'),
    (f'https://jobs.eu.lever.co/Acme/{LEVER_ID}', 'acme'),
    (ASHBY_URL, 'acme'),
    ('https://wd1.myworkdaysite.com/recruiting/Acme/careers/job/London/Engineer_R0001', 'acme'),
    ('https://acme.wd1.myworkdayjobs.com/en-US/careers/job/London/Engineer_R0001', 'acme'),
    ('https://jobs.smartrecruiters.com/Acme/42-engineer', 'acme'),
    ('https://apply.workable.com/Acme/j/CODE/', 'acme'),
    ('https://apply.workable.com/j/CODE/', ''),
])
def test_ats_tenant(url, tenant):
    assert extract_ats_tenant(url) == tenant


def test_ashby_id_and_bounded_plain_text():
    assert detect_ats(ASHBY_URL) == ('ashby', ASHBY_URL.rsplit('/', 1)[1])
    assert html_to_text('<head>ignore</head><p>Python</p><p>SQL</p><style>ignore</style>', max_chars=6) == 'Python'


def test_dedup_tenants_updates_and_no_llm(store, monkeypatch):
    llm = AsyncMock(side_effect=AssertionError('Scraping must not call a review provider'))
    monkeypatch.setattr(ReviewClient, 'complete', llm)
    alpha = add_source(store, 'greenhouse', {'slug': 'alpha'})
    beta = add_source(store, 'greenhouse', {'slug': 'beta'})

    def scrape(source_id, slug, body='Python'):
        return run_source(store, source_id, fetcher=fake_fetch({'jobs': [greenhouse_item(slug, body=body)]}))

    assert scrape(alpha, 'alpha')['added_count'] == scrape(beta, 'beta')['added_count'] == 1
    assert scrape(alpha, 'alpha')['skipped_count'] == scrape(beta, 'beta')['skipped_count'] == 1
    with store.transaction() as repo:
        roles = repo.all('SELECT * FROM roles ORDER BY ats_tenant')
        assert [(role['ats_tenant'], role['ats_req_id'], role['stage']) for role in roles] == [('alpha', '71', 'INBOX'), ('beta', '71', 'INBOX')]
        assert roles[0]['dedup_key'] == roles[1]['dedup_key']
    assert scrape(alpha, 'alpha', 'Python + SQL. Apply by 2028-08-01')['updated_count'] == 1
    with store.transaction(write=True) as repo:
        role = repo.get('roles', roles[0]['id'])
        assert role['deadline_at'] == '2028-08-01' and role['jd_sha'] != roles[0]['jd_sha']
        protected = repo.update('roles', role['id'], stage='SHORTLIST')
    assert scrape(alpha, 'alpha', 'Changed JD')['skipped_count'] == 1
    with store.transaction() as repo:
        assert repo.get('roles', protected['id']) == protected
        assert not repo.all('SELECT * FROM cv_reviews')
        assert len(repo.all("SELECT * FROM events WHERE entity='job_source' AND type='scrape_run'")) == 6
    llm.assert_not_called()


def test_dedup_uses_canonical_url_then_company_title_location(store):
    with store.transaction(write=True) as repo:
        role = create_role(repo, NewRole(company='Acme Inc.', title='Platform Engineer', location='London UK',
                                         job_url='https://acme.example.com/jobs/2/?utm_medium=search#top'))
    source_id = add_source(store, 'json_feed', {'url': 'https://feeds.example.com/jobs'})
    url_match = {'company_name': 'Unrelated', 'title': 'Different title', 'url': 'https://ACME.example.com:443/jobs/2'}
    text_match = {'company_name': 'ACME INC', 'title': 'platform engineer', 'location': 'London, UK', 'url': 'https://acme.example.com/jobs/3'}
    assert run_source(store, source_id, fetcher=fake_fetch([url_match, text_match]))['skipped_count'] == 2
    with store.transaction() as repo:
        assert repo.all('SELECT * FROM roles') == [role]


def test_deadline_only_change_updates_inbox(store):
    source_id = add_source(store, 'json_feed', {'url': 'https://example.com/jobs.json'})
    item = {'company_name': 'Acme', 'title': 'Engineer', 'url': 'https://example.com/jobs/1', 'description': 'Python'}
    assert run_source(store, source_id, fetcher=fake_fetch([item]))['added_count'] == 1
    assert run_source(store, source_id, fetcher=fake_fetch([item | {'deadline': '2028-03-15'}]))['updated_count'] == 1
    with store.transaction() as repo:
        assert repo.one('SELECT deadline_at, deadline_kind FROM roles') == {'deadline_at': '2028-03-15', 'deadline_kind': 'fixed'}


def test_due_sources_respect_interval_and_enabled_state(store):
    due = add_source(store, 'greenhouse', {'slug': 'acme'}, poll_interval_mins=1, last_run_at='2020-01-01T00:00:00+00:00')
    add_source(store, 'greenhouse', {'slug': 'unused'}, enabled=0, last_run_at='2020-01-01T00:00:00+00:00')
    add_source(store, 'greenhouse', {'slug': 'not-due'}, poll_interval_mins=60)
    fetcher = fake_fetch({'jobs': []})
    assert [result['source_id'] for result in run_due_sources(store, fetcher=fetcher)] == [due]
    assert run_due_sources(store, fetcher=fetcher) == []


def test_source_api_crud_and_runs(api, network):
    requests = network(lambda request: httpx.Response(429) if '/paused/' in request.url.path else
                       httpx.Response(200, json={'jobs': [greenhouse_item('acme')]}))
    path = '/api/sources'
    for kind, config in [('bad', {}), ('greenhouse', {'slug': '../board'}), ('rss', {'url': 'http://example.com'}),
                         ('rss', {'url': 'https://127.0.0.1/feed'}), ('json_feed', {'url': 'https://[::1]/feed'}),
                         ('json_feed', {'url': 'https://user:pwd@example.com/feed'})]:
        assert api.post(path, json={'kind': kind, 'name': 'Bad', 'config_json': config}).status_code == 422
    assert api.get(path).json() == []
    response = api.post(path, json={'kind': 'greenhouse', 'name': 'Acme', 'config_json': {'slug': 'acme'}})
    assert response.status_code == 201 and response.json()['latest_run'] is None
    source_id = response.json()['id']
    source = f'{path}/{source_id}'
    paused = api.post(path, json={'kind': 'greenhouse', 'name': 'Paused', 'config_json': {'slug': 'paused'}, 'enabled': False})
    assert paused.status_code == 201
    assert api.patch(source, json={'config_json': {'slug': '?'}}).status_code == 422
    assert api.patch(source, json={'name': None}).status_code == 422
    patched = api.patch(source, json={'name': 'Acme UK', 'region_hint': 'UK', 'enabled': True, 'poll_interval_mins': 30,
                                     'config_json': {'slug': 'acme', 'include_keywords': ['python']}}).json()
    assert patched['name'] == 'Acme UK' and patched['region_hint'] == 'UK' and patched['poll_interval_mins'] == 30
    assert api.patch(source, json={'region_hint': None}).json()['region_hint'] is None

    first = api.post(source + '/run').json()
    assert first['status'] == 'ok' and first['added_count'] == 1
    batch = api.post(path + '/run-all').json()
    assert [(result['source_id'], result['skipped_count']) for result in batch] == [(source_id, 1)]
    assert api.get(source + '/runs').json() == [batch[0], first]
    assert api.get(path).json()[0]['latest_run'] == batch[0]
    failed = api.post(f"{path}/{paused.json()['id']}/run").json()
    assert failed['error_code'] == 'source_rate_limited' and failed['status'] == 'error'
    assert api.get(path).json()[1]['last_error'] == failed['error_detail']
    assert len(requests) == 3
    assert api.delete(source).status_code == 204
    assert api.get(source + '/runs').status_code == api.post(source + '/run').status_code == 404
    role, = api.get('/api/roles?tab=choose_jobs').json()
    assert role['source_id'] is None and role['stage'] == 'INBOX'


def test_existing_demo_database_migrates_on_copy(tmp_path):
    demo = Path(__file__).resolve().parents[1] / 'data' / 'demo' / 'cvauto.db'
    copy = tmp_path / 'demo-copy.db'
    shutil.copyfile(demo, copy)
    if (wal := demo.with_suffix('.db-wal')).is_file() and wal.stat().st_size:
        shutil.copyfile(wal, copy.with_suffix('.db-wal'))
    with closing(sqlite3.connect(copy)) as conn:
        assert 'ats_tenant' not in {column[1] for column in conn.execute('PRAGMA table_info(roles)')}
        timestamp = now()
        for role_id, stage, query in [('legacy-inbox', 'INBOX', ''), ('legacy-shortlist', 'SHORTLIST', '?utm_source=demo')]:
            conn.execute('INSERT INTO roles (id, company, title, region, ats_url, ats_vendor, stage, created_at, updated_at) '
                         'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', (role_id, 'Acme', 'Engineer', 'UK',
                                                               'https://boards.greenhouse.io/acme/jobs/71' + query,
                                                               'greenhouse', stage, timestamp, timestamp))
        conn.commit()
        preserved = {}
        for table in ('roles', 'cv_versions', 'applications', 'muse_jobs', 'events'):
            columns = ', '.join(row[1] for row in conn.execute(f'PRAGMA table_info({table})'))
            query = f'SELECT {columns} FROM {table} ORDER BY id'
            preserved[query] = conn.execute(query).fetchall()

    store = Store(copy)
    store.initialize()
    store.initialize()
    with closing(sqlite3.connect(copy)) as conn:
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
        for query, rows in preserved.items():
            assert conn.execute(query).fetchall() == rows
        retained = conn.execute("SELECT ats_tenant, url_hash, dedup_key FROM roles WHERE id LIKE 'legacy-%' ORDER BY id").fetchall()
        assert retained[0][0] == retained[1][0] == 'acme'
        assert retained[0][1] is None and retained[1][1] is not None and retained[0][2] == retained[1][2]
        assert {row[1] for row in conn.execute('PRAGMA index_list(roles)')} >= {'roles_url_hash', 'roles_dedup_key'}
    with store.transaction(write=True) as repo:
        for slug in ('alpha', 'beta'):
            role = create_role(repo, NewRole(company=slug, title='Engineer', job_url=f'https://boards.greenhouse.io/{slug}/jobs/71'))
            assert role['ats_tenant'] == slug and role['ats_req_id'] == '71'
        with pytest.raises(sqlite3.IntegrityError):
            create_role(repo, NewRole(company='Repeat', title='Different', job_url='https://boards.greenhouse.io/alpha/jobs/71/apply'))
