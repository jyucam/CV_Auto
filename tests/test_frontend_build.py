import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cvauto.api.app import create_app
from cvauto.db.store import now


DIST = Path(__file__).resolve().parents[1] / 'web' / 'dist'
ORIGIN = 'http://127.0.0.1:8800'
TOKEN = 'frontend-test-token'


def test_root_serves_real_vite_build(tmp_path, monkeypatch):
    index = DIST / 'index.html'
    if not index.is_file():
        pytest.skip('Run scripts/npm.ps1 --prefix web run build to exercise the production SPA.')

    monkeypatch.chdir(DIST.parents[1])
    app = create_app(tmp_path / 'frontend.db', token=TOKEN)
    with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 40000)) as client:
        response = client.get('/')
        assert response.status_code == 200
        assert response.headers['content-type'].startswith('text/html')
        assert response.content == index.read_bytes()
        assets = re.findall(r'(?:src|href)="(/assets/[^"\s]+\.(?:js|css))"', response.text)
        assert {Path(asset).suffix for asset in assets} == {'.js', '.css'}
        for asset in assets:
            served = client.get(asset)
            assert served.status_code == 200
            assert served.content == (DIST / asset.removeprefix('/')).read_bytes()


@pytest.fixture
def profile_browser(tmp_path):
    playwright = pytest.importorskip('playwright.sync_api')
    if not (DIST / 'index.html').is_file():
        pytest.skip('Run scripts/npm.ps1 --prefix web run build to exercise the profile editors.')
    app = create_app(tmp_path / 'frontend.db', web_dist=DIST, token=TOKEN)
    with TestClient(app, base_url=ORIGIN, client=('127.0.0.1', 40000),
                    headers={'Authorization': f'Bearer {TOKEN}'}) as client, playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome')
        page = browser.new_page()

        def serve(route):
            request = route.request
            response = client.request(request.method, request.url, content=request.post_data_buffer, headers=request.headers)
            route.fulfill(status=response.status_code, body=response.content, content_type=response.headers.get('content-type'))

        page.route(f'{ORIGIN}/**', serve)
        yield client, page
        browser.close()


def open_profile(page):
    page.goto(f'{ORIGIN}/#token={TOKEN}')
    page.get_by_role('button', name='Profile', exact=True).click()
    return page.get_by_role('navigation', name='Profile views')


def test_profile_editors_handle_legacy_values(profile_browser):
    from playwright.sync_api import expect

    client, page = profile_browser
    details = '/api/profile/application-details'
    legal_name = 'Avery Jordan Morgan Chan'
    with client.app.state.store.transaction(write=True) as repo:
        repo.set_profile_section('application_details', {'fullLegalName': legal_name, 'legalFirstName': 'Avery',
                                                         'legalLastName': 'Morgan Chan'})
        repo.set_profile_section('archetypes', {'general': {'section_limits': {'constructor': 0}}})
        repo.insert('profile_facts', id='legacy.block', kind='bullet', text='An untagged legacy project.', updated_at=now())
        for name in ('__new__', 'new'):
            repo.insert('profile_facts', id=name, kind='skill', text=f'Skill in {name}',
                        data_json={'category': name}, updated_at=now())

    nav = open_profile(page)
    expect(page.get_by_text('An untagged legacy project.', exact=True)).to_be_visible()
    nav.get_by_role('button', name='Application details').click()
    page.locator('select[name="noticePeriod"]').select_option('2 weeks')
    save_details = page.get_by_role('button', name='Save application details')
    save_details.click()
    saved = page.get_by_text('Application details saved.', exact=True)
    expect(saved).to_be_visible()
    assert client.get(details).json()['fullLegalName'] == legal_name
    page.get_by_label('Legal last name', exact=True).fill('Wong')
    save_details.click()
    expect(saved).to_be_visible()
    assert client.get(details).json()['fullLegalName'] == 'Avery Wong'

    nav.get_by_role('button', name='Skills', exact=True).click()
    page.get_by_role('button', name='Add skill').click()
    page.get_by_label('Skill name').fill('Regression skill')
    category = page.get_by_label(re.compile(r'^Category'))
    new_category = page.get_by_label('New category', exact=True)
    category.select_option(label='+ Add new category…')
    expect(new_category).to_be_visible()
    for name in ('new', '__new__'):
        category.select_option(label=name)
        expect(new_category).to_have_count(0)
    page.get_by_role('button', name='Save skill').click()
    expect(page.get_by_text('Skill saved.', exact=True)).to_be_visible()
    assert next(f['data_json']['category'] for f in client.get('/api/profile/facts').json()
                if f['text'] == 'Regression skill') == '__new__'

    nav.get_by_role('button', name='CV Archetypes').click()
    page.get_by_role('button', name='Edit General', exact=True).click()
    limit = page.get_by_label('constructor', exact=True)
    expect(limit).to_have_value('0')
    page.get_by_role('button', name='Edit Software Engineering', exact=True).click()
    expect(limit).to_have_value('')
    expect(page.get_by_role('button', name='Save archetype')).to_be_enabled()


def test_copilot_discards_superseded_responses_and_marks_edited_drafts(profile_browser):
    from playwright.sync_api import expect

    _, page = profile_browser
    requests = []
    endpoint = f'{ORIGIN}/api/profile/archetypes/prompt'
    page.route(endpoint, requests.append)
    nav = open_profile(page)
    nav.get_by_role('button', name='CV Archetypes').click()
    page.get_by_role('button', name='Add archetype').click()
    slug = page.get_by_label('Slug', exact=False)
    label = page.get_by_label('Label', exact=True)
    ask = page.get_by_role('button', name='Ask Copilot', exact=True)
    slug.fill('first')
    label.fill('Original draft')
    page.get_by_role('button', name='Draft positioning').click()
    with page.expect_request(endpoint):
        ask.click()
    slug.fill('second')
    expect(ask).to_be_enabled()
    with page.expect_request(endpoint):
        ask.click()
    label.fill('Edited while waiting')

    def reply(index, advice):
        route = requests[index]
        with page.expect_event('requestfinished', predicate=lambda request: request == route.request):
            route.fulfill(json={'advice': advice, 'questions': [], 'suggested': dict.fromkeys(
                ('positioning', 'target_direction', 'tailoring_angles', 'guardrails', 'keywords'))})

    reply(1, 'Current reply')
    expect(page.get_by_text('Current reply', exact=True)).to_be_visible()
    expect(page.get_by_text('Draft changed since this reply — review before applying.', exact=True)).to_be_visible()
    reply(0, 'Superseded reply')
    page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    expect(page.get_by_text('Current reply', exact=True)).to_be_visible()
    expect(page.get_by_text('Superseded reply', exact=True)).to_have_count(0)
    slug.fill('third')
    expect(page.get_by_label('Copilot response')).to_have_count(0)
