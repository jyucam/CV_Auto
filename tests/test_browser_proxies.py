import asyncio
import json
import socket
import sys
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit

import httpx
import pytest

from chatproxy_core import cli as proxy_cli
from chatproxy_core.browser import SelectorPack
from chatproxy_core.queue import QueueConfig
from chatproxy_core.server import create_proxy_app
from cvauto.api.app import create_app
from cvauto.db.store import now
from cvauto.domain.models import NewRole
from cvauto.domain.roles import create_role, draft_role
from cvauto.muse_bridge import manual
from cvauto.muse_bridge.auto import MuseAutoDispatcher, PlaywrightSideChatTransport
from cvauto.muse_bridge.schemas import CP1
from m365_proxy import cli as copilot_cli
from m365_proxy.adapter import MODEL as COPILOT, CopilotWebBackend, default_channel
from muse_proxy import cli as muse_cli
from muse_proxy.adapter import MODEL as MUSE, MuseSideChatBackend

pytest.importorskip('playwright.async_api')

COPILOT_SELECTORS = '''
[chat]
new_chat = '#new-chat'
composer = '#composer'
send = '#send'
stop = '#working'
assistant_message = '.assistant'
[identity]
sign_in = '#sign-in'
account_checkpoint = '#checkpoint'
work_identity = '#work'
connected_data = '#grounded'
personal_identity = '#personal'
[transport]
url_substring = '/turn'
text_json_path = 'reply.text'
done_field = 'reply.done'
refusal_patterns = ['^I cannot help']
throttle_patterns = ['^Try later']
'''
MUSE_SELECTORS = '''
[side_chat]
new_chat = '#new-side'
composer = '#side #composer'
send = '#side #send'
working = '#side #working'
assistant_message = '#side .assistant'
delete = '#side #delete'
attach_pdf = '#side input[type=file]'
report_block = 'code.language-cvauto-report'
[safety]
sentinel_card = '#sentinel'
sentinel_deny = '#deny'
sign_in = '#sign-in'
account_checkpoint = '#checkpoint'
'''
COPILOT_PAGE = '''
<button id="new-chat">New chat</button><span id="personal">Personal</span>
<textarea id="composer"></textarea><button id="send" disabled>Send</button>
<button id="working" hidden>Stop</button><section id="messages"><p class="assistant">Stale reply</p></section>
<script>
const composer = document.querySelector('#composer'), send = document.querySelector('#send');
const working = document.querySelector('#working'), messages = document.querySelector('#messages');
let fresh = 0;
composer.addEventListener('input', () => send.disabled = !composer.value);
document.querySelector('#new-chat').onclick = () => { fresh++; composer.value = ''; send.disabled = true; };
send.onclick = async () => {
  const prompt = composer.value;
  composer.value = ''; send.disabled = true; working.hidden = false;
  const r = await fetch('/turn', {method: 'POST', body: JSON.stringify({prompt, fresh})});
  if (!r.ok) return;
  await r.text();
  const bubble = document.createElement('p'); bubble.className = 'assistant';
  bubble.textContent = 'Partial'; messages.append(bubble);
  setTimeout(() => {
    bubble.textContent = prompt.includes('REFUSAL') ? 'I cannot help with that request.' :
      prompt.includes('THROTTLE_TEXT') ? 'Try later, too many turns.' : 'DOM reply to ' + prompt;
    working.hidden = true;
  }, 160);
};
</script>
'''
MUSE_PAGE = '''
<a id="new-side" href="/new-side">New Side Chat</a>
<section id="main"><textarea aria-label="Main Chat"></textarea><button onclick="fetch('/main')">Send</button></section>
<section id="side">
  <input type="file" accept="application/pdf"><textarea id="composer"></textarea><button id="send" disabled>Send</button>
  <button id="working" hidden>Working</button><button id="delete">Delete Side Chat</button>
  <section id="messages"><p class="assistant">Stale reply from this Side Chat</p></section>
  <div id="sentinel" role="dialog" hidden><button id="approve">Approve</button><button id="deny">Deny</button></div>
</section>
<script>
const q = s => document.querySelector(s), composer = q('#composer'), send = q('#send');
let uploaded = Promise.resolve(null);
q('input[type=file]').onchange = e => {
  const file = e.target.files[0];
  uploaded = file.arrayBuffer().then(bytes => crypto.subtle.digest('SHA-256', bytes)).then(hash => ({
    filename: file.name, sha256: [...new Uint8Array(hash)].map(i => i.toString(16).padStart(2, '0')).join('')
  }));
};
composer.oninput = () => send.disabled = !composer.value;
q('#delete').onclick = async () => { if (await eventAt('/delete', {})) location.href = '/'; };
async function eventAt(path, body) {
  return await (await fetch(path, {method: 'POST', body: JSON.stringify({chat: location.pathname, ...body})})).json();
}
q('#approve').onclick = async () => { await eventAt('/decision', {decision: 'approve-click'}); q('#sentinel').hidden = true; };
q('#deny').onclick = async () => { await eventAt('/decision', {decision: 'deny-click'}); q('#sentinel').hidden = true; };
// Only used by the test harness to stand in for a human. It is not an Approve button click.
window.fixtureHumanDecision = async () => {
  await eventAt('/decision', {decision: 'human'}); q('#sentinel').hidden = true;
};
send.onclick = async () => {
  const prompt = composer.value;
  composer.value = ''; send.disabled = true; q('#working').hidden = false;
  const reply = await eventAt('/packet', {prompt, pdf: await uploaded});
  if (reply.disconnect) { location.href = '/unexpected'; return; }
  if (reply.silent) return;
  if (reply.sentinel) {
    q('#sentinel').hidden = false;
    while (!q('#sentinel').hidden) await new Promise(resolve => setTimeout(resolve, 25));
  }
  const bubble = document.createElement('div'); bubble.className = 'assistant';
  bubble.textContent = 'Partial'; q('#messages').append(bubble);
  setTimeout(() => {
    if (reply.packet) {
      const code = document.createElement('code'); code.className = 'language-cvauto-report';
      code.style.whiteSpace = 'pre'; code.textContent = JSON.stringify(reply.packet, null, 2); bubble.replaceChildren(code);
    } else {
      bubble.textContent = reply.text;
    }
    q('#working').hidden = true;
  }, 150);
};
</script>
'''


class Site(ThreadingHTTPServer):
    daemon_threads = True
    kind = 'copilot'
    blocker = ''
    scenario = 'sentinel'
    status_reports_receipt = False
    stale_resume = True
    chats = 0

    def __init__(self):
        super().__init__(('127.0.0.1', 0), Handler)
        self.turns, self.actions = [], []
        self.origin = f'http://127.0.0.1:{self.server_port}'

    def pack(self, directory, text):
        path = directory / 'fixture-selectors.toml'
        path.write_text(f'origin = "{self.origin}"\n' + text, encoding='utf-8')
        return path


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, body, *, status=200, mime='text/html; charset=utf-8'):
        body = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, path):
        self.send_response(302)
        self.send_header('Location', path)
        self.end_headers()

    def do_GET(self):
        site = self.server
        path = urlsplit(self.path).path
        if path == '/login':
            return self.reply('<button id="sign-in">Sign in manually</button>')
        if path == '/unexpected':
            return self.reply('Unexpected page after Send')
        if path == '/new-side':
            site.chats += 1
            return self.redirect(f'/side/{site.chats}')
        if path == '/main':
            site.actions.append('main')
            return self.reply('Wrong chat', status=409)
        if site.kind == 'muse':
            return self.reply(MUSE_PAGE if path.startswith('/side/') else '<a id="new-side" href="/new-side">New Side Chat</a>')
        if site.blocker == 'login':
            return self.redirect('/login')
        marker = f'<span id="{site.blocker}">Blocked identity</span>' if site.blocker else ''
        return self.reply(marker + COPILOT_PAGE)

    def do_POST(self):
        site = self.server
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/turn':
            site.turns.append(data)
            prompt = data['prompt']
            if 'DISCONNECT' in prompt:
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            if 'HTTP_429' in prompt:
                return self.reply('{}', status=429)
            if 'HTTP_401' in prompt:
                return self.reply('{}', status=401)
            if 'SSE' in prompt:
                return self.reply('data: {"reply":{"text":"sse "}}\n\ndata: {"reply":{"text":"reply"}}\n\ndata: [DONE]\n\n',
                                  mime='text/event-stream')
            message = {'text': 'JSON network reply', 'done': 'NETWORK' in prompt}
            return self.reply(json.dumps({'reply': message}), mime='application/json')
        if self.path == '/delete':
            site.actions.append(('delete', data['chat']))
            return self.reply('true', mime='application/json')
        if self.path == '/decision':
            site.actions.append((data['decision'], data['chat']))
            return self.reply('true', mime='application/json')
        site.turns.append(data)
        if not data['prompt'].startswith('{'):
            reply = {'sentinel': 'SENTINEL' in data['prompt'], 'text': 'Muse text reply'}
        else:
            packet = json.loads(data['prompt'])
            kind = packet['cvauto']
            envelope = {key: packet[key] for key in ('application_id', 'nonce')}
            receipt = envelope | {'cvauto': 'SUBMISSION_RECEIPT.v1', 'status': 'SUBMITTED',
                                  'submitted_at': '2028-01-20T18:00:00Z', 'confirmation_ref': 'fixture-123',
                                  'receipt_summary': 'Fictional ATS confirmation.'}
            if kind == 'START_APPLICATION.v1':
                upload = (data['pdf'] or {}) | {'uploaded_ok': bool(data['pdf'])}
                if site.scenario == 'auth':
                    reply = {'sentinel': True, 'packet': envelope | {'cvauto': 'FORM_REVIEW_REPORT.v1', 'seq': 3,
                             'status': 'BLOCKED', 'blocker_codes': ['account_signup_required']}}
                else:
                    reply = {'sentinel': True, 'packet': envelope | {'cvauto': 'FORM_REVIEW_REPORT.v1', 'seq': 1,
                             'status': 'READY_FOR_REVIEW', 'cv_upload': upload, 'final_page_summary': 'Stopped before Submit.'}}
            elif kind == 'RESUME_AUTH.v1':
                reply = {'packet': envelope | {'cvauto': 'FORM_REVIEW_REPORT.v1', 'seq': 3 if site.stale_resume else 4,
                         'status': 'READY_FOR_REVIEW', 'cv_upload': site.turns[0]['pdf'] | {'uploaded_ok': True}}}
            elif kind == 'CONFIRM_SUBMIT.v1':
                reply = {'sentinel': site.scenario == 'sentinel', 'disconnect': site.scenario == 'disconnect',
                         'silent': site.scenario == 'silent', 'packet': receipt}
            else:
                # Non-receipt replies must now be structured; the bridge strips URL paths and parameters.
                reply = {'packet': receipt if site.status_reports_receipt else envelope | {
                    'cvauto': 'STATUS_REPORT.v1', 'submitted': False,
                    'ats_origin': 'https://ats.example.test/review?session=synthetic-query-secret#private',
                    'summary': 'Still checking; no verified receipt.',
                }}
        self.reply(json.dumps(reply), mime='application/json')


@pytest.fixture
def site():
    with Site() as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


@asynccontextmanager
async def client_for(app, port=8800):
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app, client=('127.0.0.1', 50000)),
                                     base_url=f'http://127.0.0.1:{port}',
                                     headers={'Authorization': 'Bearer test'}) as client:
            yield client


def browser_options(site, tmp_path, selectors):
    return dict(selectors=site.pack(tmp_path, selectors), profile=tmp_path / 'browser-profile',
                headless=True, allow_loopback_http=True, stable_s=0.25)


@asynccontextmanager
async def proxy_for(backend, model, port):
    app = create_proxy_app(backend, model=model, port=port, token='test',
                           config=QueueConfig(gap_s=0, jitter_s=0, timeout_s=8))
    async with client_for(app, port) as proxy:
        async def send(content):
            return await proxy.post('/v1/chat/completions', json={'model': model,
                                    'messages': [{'role': 'user', 'content': content}]})
        yield proxy, send


@pytest.mark.parametrize(('env_channel', 'cli_options', 'channel', 'profile'), [
    (None, [], 'msedge', 'copilot-personal'),
    ('chrome', [], 'chrome', 'copilot-personal-chrome'),
    (None, ['--channel', 'chrome'], 'chrome', 'copilot-personal-chrome'),
    ('chrome', ['--channel', 'msedge', '--profile', 'custom'], 'msedge', 'custom'),
])
def test_copilot_cli_resolves_same_profile_for_login_probe_and_serve(monkeypatch, tmp_path, env_channel,
                                                                    cli_options, channel, profile):
    monkeypatch.delenv('CVAUTO_M365_CHANNEL', raising=False)
    if env_channel:
        monkeypatch.setenv('CVAUTO_M365_CHANNEL', env_channel)
    profile_root = tmp_path / 'profiles'
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('CVAUTO_PROFILE_ROOT', str(profile_root))
    selectors = tmp_path / 'copilot.toml'
    selectors.write_text('origin = "https://copilot.example.test"\n' + COPILOT_SELECTORS, encoding='utf-8')
    monkeypatch.setenv('CVAUTO_M365_SELECTORS', str(selectors))
    observed = []

    async def login(pack, path, selected_channel):
        observed.append((path, selected_channel))
        return 0

    def record_backend(backend, **kwargs):
        browser = backend.require_browser()
        observed.append((browser.profile, browser.channel))

    async def probe(backend):
        record_backend(backend)
        return 0

    monkeypatch.setattr(proxy_cli, '_login', login)
    monkeypatch.setattr(proxy_cli, '_probe', probe)
    monkeypatch.setattr(proxy_cli, 'create_proxy_app', record_backend)
    monkeypatch.setattr(proxy_cli, 'load_token', lambda _: 'test')
    monkeypatch.setattr(proxy_cli.uvicorn, 'run', lambda *args, **kwargs: None)
    for action in ('login', 'probe', 'serve'):
        monkeypatch.setattr(sys, 'argv', ['copilot-proxy', action, *cli_options])
        assert copilot_cli.main() == 0
    expected = (tmp_path if profile == 'custom' else profile_root) / profile
    assert observed == [(expected, channel)] * 3
    browser = CopilotWebBackend().require_browser()
    default_profile = 'copilot-personal-chrome' if env_channel else 'copilot-personal'
    assert (browser.profile, browser.channel) == (profile_root / default_profile, env_channel or 'msedge')
    muse_selectors = tmp_path / 'muse.toml'
    muse_selectors.write_text('origin = "https://muse.example.test"\n' + MUSE_SELECTORS, encoding='utf-8')
    assert MuseSideChatBackend(selectors=muse_selectors).require_browser().profile == profile_root / 'muse'


@pytest.mark.parametrize(('options', 'channel', 'profile'), [([], 'chrome', 'muse'),
                                                             (['--channel', 'msedge'], 'msedge', 'muse-msedge')])
def test_muse_login_and_backend_use_channel_scoped_profiles(monkeypatch, tmp_path, options, channel, profile):
    selectors = tmp_path / 'muse.toml'
    selectors.write_text('origin = "https://muse.example.test"\n' + MUSE_SELECTORS, encoding='utf-8')
    monkeypatch.setenv('CVAUTO_PROFILE_ROOT', str(tmp_path))
    monkeypatch.setattr(sys, 'argv', ['muse-proxy', 'login', '--selectors', str(selectors), *options])

    async def login(pack, path, selected_channel):
        assert (path, selected_channel) == (tmp_path / profile, channel)
        return 0

    monkeypatch.setattr(proxy_cli, '_login', login)
    assert muse_cli.main() == 0
    browser = MuseSideChatBackend(selectors=selectors, channel=channel).require_browser()
    assert (browser.profile, browser.channel) == (tmp_path / profile, channel)


def test_invalid_copilot_channel_env_is_rejected(monkeypatch):
    monkeypatch.setenv('CVAUTO_M365_CHANNEL', 'firefox')
    with pytest.raises(ValueError, match='CVAUTO_M365_CHANNEL'):
        default_channel()
    with pytest.raises(ValueError, match='CVAUTO_M365_CHANNEL'):
        CopilotWebBackend()


@pytest.mark.parametrize('channel', ['msedge', 'chrome'])
async def test_copilot_network_dom_and_refusal(site, tmp_path, channel):
    backend = CopilotWebBackend(channel=channel, **browser_options(site, tmp_path, COPILOT_SELECTORS))
    async with proxy_for(backend, COPILOT, 8802) as (proxy, send):
        assert (await proxy.get('/health')).json()['identity_class'] == 'personal_msa'
        assert all(passed for passed, _ in (await backend.probe()).values())
        choice = (await send('NETWORK — exact text\nsecond line')).json()['choices'][0]
        assert choice['message']['content'] == 'JSON network reply'
        assert 'NETWORK — exact text\nsecond line' in site.turns[0]['prompt']
        choice = (await send('SSE')).json()['choices'][0]
        assert choice['message']['content'] == 'sse reply'
        choice = (await send('DOM only')).json()['choices'][0]
        assert 'DOM reply' in choice['message']['content'] and 'Stale reply' not in choice['message']['content']
        choice = (await send('REFUSAL')).json()['choices'][0]
        assert choice['finish_reason'] == 'content_filter' and choice['message']['refusal'] == 'I cannot help with that request.'
        assert [turn['fresh'] for turn in site.turns] == [1, 2, 3, 4]
        response = await send('THROTTLE_TEXT')
        assert (response.status_code, response.json()['error']['code']) == (429, 'upstream_rate_limited')


@pytest.mark.parametrize('blocker,prompt,status,code,health', [
    ('work', 'blocked', 403, 'policy_blocked', 'POLICY_BLOCKED'),
    ('login', 'blocked', 503, 'auth_required', 'AUTH_REQUIRED'),
    ('checkpoint', 'blocked', 503, 'account_checkpoint', 'CHECKPOINT'),
    ('', 'HTTP_401', 503, 'auth_required', 'AUTH_REQUIRED'),
    ('', 'HTTP_429', 429, 'upstream_rate_limited', 'RATE_LIMITED'),
    ('', 'DISCONNECT', 502, 'outcome_unknown', 'OUTCOME_UNKNOWN'),
])
async def test_copilot_stops_on_blockers_and_disconnect(site, tmp_path, blocker, prompt, status, code, health):
    site.blocker = blocker
    backend = CopilotWebBackend(**browser_options(site, tmp_path, COPILOT_SELECTORS))
    async with proxy_for(backend, COPILOT, 8802) as (proxy, send):
        result = await send(prompt)
        assert (result.status_code, result.json()['error']['code']) == (status, code)
        assert (await proxy.get('/health')).json()['adapter_state'] == health
        if code == 'outcome_unknown':
            assert (await send('no replay')).json()['error']['code'] == code
        assert len(site.turns) == (0 if blocker else 1)


async def test_muse_text_uses_fresh_side_chats_cleans_up_and_denies(site, tmp_path):
    site.kind = 'muse'
    backend = MuseSideChatBackend(**browser_options(site, tmp_path, MUSE_SELECTORS))
    async with proxy_for(backend, MUSE, 8801) as (_, send):
        assert all(passed for passed, _ in (await backend.probe()).values())
        result = await send('A plain text turn')
        assert result.json()['choices'][0]['message']['content'] == 'Muse text reply'
        assert 'X-Proxy-Thread-Cleanup' not in result.headers
        result = await send('SENTINEL')
        assert (result.status_code, result.json()['error']['code']) == (403, 'policy_blocked')
        assert site.actions == [('delete', '/side/2'), ('deny-click', '/side/3'), ('delete', '/side/3')]
        assert [turn['chat'] for turn in site.turns] == ['/side/2', '/side/3']


async def decide_fixture_card(api, role_url, transport, site, request):
    async with asyncio.timeout(15):
        while True:
            assert not request.done(), request.result().text if request.done() else ''
            detail = (await api.get(role_url)).json()
            if detail['attempt_status'] == 'awaiting_sentinel':
                break
            await asyncio.sleep(0.05)
    assert detail['needs_user'] and detail['muse_job']['transport'] == 'auto'
    # A second write can acquire the DB while the browser waits, but must not change modes.
    change_mode = await api.put('/api/settings', json={'muse.mode': 'manual'})
    assert change_mode.status_code == 409 and change_mode.json()['code'] == 'muse_busy'
    assert not any(action[0] in ('approve-click', 'deny-click') for action in site.actions)
    assert not request.done()
    await transport.browser.page.evaluate('window.fixtureHumanDecision()')
    return await request


@pytest.mark.parametrize('scenario', ['sentinel', 'disconnect', 'silent', 'auth'])
async def test_muse_auto_api_locks_pdf_waits_for_human_and_never_replays_confirm(site, tmp_path, scenario, cv_doc):
    site.kind, site.scenario = 'muse', scenario
    transport = PlaywrightSideChatTransport(**browser_options(site, tmp_path, MUSE_SELECTORS))
    dispatcher = MuseAutoDispatcher(transport, timeout_s=20)
    app = create_app(tmp_path / 'cv.db', token='test', muse_dispatcher=dispatcher)
    store = app.state.store
    async with client_for(app) as api:
        with store.transaction(write=True) as repo:
            repo.set_settings({'muse.mode': 'auto'})
            repo.insert('profile_facts', id='contact', kind='contact', text=cv_doc['contact']['name'],
                        data_json=cv_doc['contact'], pii='direct', updated_at=now())
            repo.insert('profile_facts', id='f1', kind='experience', text='Built a Python parser.', updated_at=now())
            role = create_role(repo, NewRole(company='Fixture Corp', title='Intern', ats_url='https://ats.example.test/1'))
            cv = draft_role(repo, store, role['id'], 'swe')
            application = manual.approve_cp1(repo, store, role['id'], CP1(cv_version_id=cv['id'], account_policy='create_allowed'))
        role_url, api_url = f"/api/roles/{role['id']}", f"/api/applications/{application['id']}"
        assert (await api.get('/api/health')).json()['muse'] == {'mode': 'auto', 'status': 'ready'}
        assert (await api.post(api_url + '/muse/confirm-packet')).status_code == 409
        start = asyncio.create_task(api.post(api_url + '/muse/start-packet'))
        try:
            response = await decide_fixture_card(api, role_url, transport, site, start)
        finally:
            if not start.done():
                start.cancel()
                await asyncio.gather(start, return_exceptions=True)
        assert response.is_success, response.text
        report = response.json()
        assert report['packet']['account']['auth_strategy'] == 'human_password_manager'
        assert 'password_rule' not in report['packet']['account'] and manual.HUMAN_AUTH in report['packet']['rules']
        assert report['packet']['documents'][0]['sha256'] == site.turns[0]['pdf']['sha256'] == cv['pdf_sha256']
        with store.transaction() as repo:
            job, = repo.all('SELECT * FROM muse_jobs')
            assert job['status'] == ('blocked' if scenario == 'auth' else 'reported')
            assert job['side_chat_ref'] == site.origin + '/side/1'
            assert [entry['event'] for entry in job['sentinel_log_json']] == ['shown', 'cleared']
        if scenario == 'auth':
            assert report['stage'] == 'APPLY_BLOCKED' and report['report']['blocker_codes'] == ['account_signup_required']
            stale = await api.post(api_url + '/muse/resume-auth')
            assert stale.status_code == 409 and stale.json()['code'] == 'stale_report'
            assert (await api.get(role_url)).json()['application']['report_seq'] == 3
            site.stale_resume = False
            response = await api.post(api_url + '/muse/resume-auth')
            assert response.is_success, response.text
            report = response.json()
            detail = (await api.get(role_url)).json()['application']
            assert (detail['id'], detail['attempt'], detail['consent_at'], detail['report_seq']) == (
                application['id'], application['attempt'], application['consent_at'], 4)
            assert report['packet']['cvauto'] == 'RESUME_AUTH.v1'
            with store.transaction() as repo:
                jobs = repo.all("SELECT * FROM muse_jobs WHERE kind='RESUME_AUTH' ORDER BY id")
                assert [j['side_chat_ref'] for j in jobs] == [job['side_chat_ref']] * 2
            assert site.chats == 1 and all(turn['pdf'] is None for turn in site.turns[1:])
        assert report['stage'] == 'PRESUBMIT_REVIEW' and report['documents_upload_verified']
        assert report['report']['cv_upload']['sha256'] == cv['pdf_sha256']
        cp2 = await api.post(api_url + '/approve-cp2', json={'report_sha': report['report_sha']})
        assert cp2.is_success, cp2.text
        assert len(site.turns) == (3 if scenario == 'auth' else 1)  # CP2 does not send CONFIRM.
        assert not (await api.get(role_url)).json()['confirm_issued']
        if scenario == 'silent':
            dispatcher.timeout_s = 2
        confirm = asyncio.create_task(api.post(api_url + '/muse/confirm-packet'))
        try:
            response = await decide_fixture_card(api, role_url, transport, site, confirm) if scenario == 'sentinel' else await confirm
        finally:
            if not confirm.done():
                confirm.cancel()
                await asyncio.gather(confirm, return_exceptions=True)
        if scenario in ('sentinel', 'auth'):
            assert response.is_success, response.text
            assert response.json()['stage'] == 'SUBMITTED'
        else:
            dispatcher.timeout_s = 20
            assert (response.status_code, response.json()['code']) == (502, 'outcome_unknown')
            assert (await api.get(role_url)).json()['stage'] == 'OUTCOME_UNKNOWN'
            assert (await api.post(api_url + '/muse/confirm-packet')).status_code == 409
            response = await api.post(api_url + '/muse/status-packet')
            assert response.is_success, response.text
            result = response.json()
            assert result['stage'] == 'OUTCOME_UNKNOWN' and result['status_report']['ats_origin'] == 'https://ats.example.test'
            assert 'no verified receipt' in result['status_report']['summary']
            with store.transaction() as repo:
                status_job = repo.one("SELECT * FROM muse_jobs WHERE kind='STATUS'")
                assert json.loads(status_job['raw_reply']) == result['status_report']
                assert 'synthetic-query-secret' not in status_job['raw_reply']
            assert (await api.get(role_url)).json()['stage'] == 'OUTCOME_UNKNOWN'
            site.status_reports_receipt = True
            response = await api.post(api_url + '/muse/status-packet')
            assert response.is_success, response.text
            assert response.json()['stage'] == 'SUBMITTED'
        assert (await api.get(role_url)).json()['stage'] == 'SUBMITTED'
        assert {turn['chat'] for turn in site.turns} == {'/side/1'}
        kinds = [json.loads(turn['prompt'])['cvauto'] for turn in site.turns]
        assert kinds == (['START_APPLICATION.v1'] + (['RESUME_AUTH.v1'] * 2 if scenario == 'auth' else [])
                         + ['CONFIRM_SUBMIT.v1'] + (['STATUS.v1'] * 2 if scenario in ('disconnect', 'silent') else []))
        assert site.actions == [('human', '/side/1')] * (2 if scenario == 'sentinel' else 1)


async def test_missing_attachment_is_setup_required_and_origin_requires_https(site, tmp_path):
    selectors = site.pack(tmp_path, MUSE_SELECTORS.replace("attach_pdf = '#side input[type=file]'", ''))
    with pytest.raises(ValueError, match='exact HTTPS origin'):
        SelectorPack.load(selectors, {})
    dispatcher = MuseAutoDispatcher(PlaywrightSideChatTransport(selectors=selectors, allow_loopback_http=True))
    app = create_app(tmp_path / 'cv.db', token='test', muse_dispatcher=dispatcher)
    async with client_for(app) as api:
        with app.state.store.transaction(write=True) as repo:
            repo.set_settings({'muse.mode': 'auto'})
        assert (await api.get('/api/health')).json()['muse']['status'] == 'setup_required'
        response = await api.post('/api/applications/1/muse/start-packet')
        assert response.status_code == 503 and '[side_chat].attach_pdf' in response.json()['detail']
