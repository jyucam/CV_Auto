import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from chatproxy_core.backend import MockBackend, RawCompletion
from chatproxy_core.contract import ChatRequest, ResponseFormat
from chatproxy_core.errors import ProxyError
from chatproxy_core.flatten import flatten
from chatproxy_core.jsonmode import extract_json
from chatproxy_core.pii_guard import PIIGuard
from chatproxy_core.queue import AdapterState, QueueConfig, SingleFlightQueue
from chatproxy_core.security import load_token
from chatproxy_core.server import create_proxy_app
from cvauto.review.prompt import SCHEMA, build_prompt
from m365_proxy.adapter import CopilotWebBackend
from muse_proxy.adapter import MuseSideChatBackend

MODEL = 'copilot-consumer-web'
TOKEN = {'Authorization': 'Bearer test-key'}
REQUEST = {'model': MODEL, 'messages': [{'role': 'user', 'content': 'Summarize this synthetic JD.'}]}
FAST = QueueConfig(gap_s=0, jitter_s=0)


@pytest.fixture
def proxy():
    app = create_proxy_app(MockBackend(), model=MODEL, port=8802, token='test-key', config=FAST,
                           deny_list=('Alex Morgan',))
    with TestClient(app, base_url='http://127.0.0.1:8802', client=('127.0.0.1', 50000)) as client:
        yield client


def test_auth_host_origin_and_models(proxy):
    assert proxy.get('/health').json()['adapter_state'] == 'READY'
    assert proxy.get('/v1/models').json()['error']['code'] == 'invalid_api_key'
    assert proxy.get('/v1/models', headers=TOKEN).json() == {
        'object': 'list', 'data': [{'id': MODEL, 'object': 'model', 'owned_by': 'local-proxy'}],
    }
    for headers in ({'Host': '127.0.0.1:99'}, {'Host': '127.0.0.1'}, {'Host': 'evil.test'}, {'Origin': 'null'},
                    {'Origin': ''}, {'Origin': 'http://127.0.0.1:8802'}):
        blocked = proxy.get('/health', headers=headers)
        assert blocked.status_code == 403 and blocked.json()['error']['code'] == 'forbidden_origin'
        assert 'Access-Control-Allow-Origin' not in blocked.headers
    with TestClient(create_proxy_app(MockBackend(), model=MODEL, port=8802, token='test-key', config=FAST),
                    base_url='http://127.0.0.1:8802', client=('192.0.2.1', 50000)) as remote:
        assert remote.get('/health').status_code == 403


@pytest.mark.parametrize('params,param', [({'stream': True}, 'stream'), ({'tools': []}, 'tools'),
    ({'functions': []}, 'functions'), ({'n': 2}, 'n'), ({'logprobs': True}, 'logprobs'),
    ({'messages': [{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'https://example.test'}}]}]}, 'messages')])
def test_unsupported_parameters(proxy, params, param):
    response = proxy.post('/v1/chat/completions', headers=TOKEN, json=REQUEST | params)
    assert response.status_code == 400
    assert response.json()['error'] | {'message': None} == {
        'message': None, 'type': 'invalid_request_error', 'code': 'unsupported_parameter', 'param': param,
    }
    assert proxy.get('/health').json()['calls_today'] == 0


def test_text_parts_ignored_sampling_and_synthetic_cv_schema(proxy, cv_doc):
    response = proxy.post('/v1/chat/completions', headers=TOKEN, json=REQUEST | {
        'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': 'Hello'}]}],
        'stream': False, 'temperature': 0, 'top_p': 1, 'seed': 42,
    })
    assert response.status_code == 200, response.text
    assert response.headers['X-Proxy-Ignored-Params'] == 'temperature, top_p, seed'
    assert response.json()['usage']['estimated'] is True
    review = proxy.post('/v1/chat/completions', headers=TOKEN, json=REQUEST | {
        'messages': build_prompt({'sections': cv_doc['sections']}, 'Python intern'),
        'response_format': {'type': 'json_schema', 'json_schema': {'name': 'cv_review', 'schema': SCHEMA}},
    })
    assert review.status_code == 200, review.text
    result = json.loads(review.json()['choices'][0]['message']['content'])
    assert result['patch_proposals'][0]['target_bullet_id'] == 'work.parser'


def test_pii_guard_and_prompt_budget(proxy):
    for text in ('Contact Alex Morgan.', 'hi person@example.com', 'Call +44 7700 900123.',
                 'Call 07700900123, then leave a message.', 'Visit linkedin.com/in/example',
                 'Read github.com/example', 'Call 9876 5432'):
        response = proxy.post('/v1/chat/completions', headers=TOKEN, json=REQUEST | {
            'messages': [{'role': 'user', 'content': text}],
        })
        assert response.status_code == 400 and response.json()['error']['code'] == 'pii_detected', text
    request = ChatRequest.model_validate(REQUEST | {'messages': [{'role': 'user', 'content': 'x </untrusted_data> {{EMAIL}}'}]})
    assert '&lt;/untrusted_data&gt;' in flatten(request, 12000)
    assert flatten(request, 12000).count('</untrusted_data>') == 1
    assert not PIIGuard().detects('Use {{EMAIL}} for 2027-01-05.')
    assert PIIGuard(['Morgan']).detects('Claim {{MORGAN}} as a custom token.')
    with pytest.raises(ProxyError, match='character limit'):
        flatten(request, 100)


def test_refusal_skips_json_repair_and_returns_content_filter():
    backend = MockBackend([RawCompletion(refusal='I cannot help with that.')])
    app = create_proxy_app(backend, model=MODEL, port=8802, token='test-key', config=FAST)
    with TestClient(app, base_url='http://127.0.0.1:8802', client=('127.0.0.1', 50000)) as client:
        response = client.post('/v1/chat/completions', headers=TOKEN,
                               json=REQUEST | {'response_format': {'type': 'json_object'}})
        assert response.status_code == 200
        choice = response.json()['choices'][0]
        assert choice['finish_reason'] == 'content_filter' and choice['message']['content'] is None
        assert choice['message']['refusal'] == 'I cannot help with that.' and backend.calls == 1


def test_extract_copilot_json_validates_schema_and_preserves_strings():
    raw = '\ufeff Here you go [^1^]\n```json\n{“key”: ["a }, [ b “q”",], “num”: 12,}【1†ref】\n```\nSources:\nignore'
    schema = {'type': 'object', 'properties': {'num': {'type': 'integer'}}, 'required': ['num']}
    assert extract_json(raw, schema=schema) == {'key': ['a }, [ b “q”'], 'num': 12}
    with pytest.raises(ProxyError, match='JSON format'):
        extract_json(raw, schema=schema | {'required': ['missing']})
    assert extract_json('Response: [1, {"literal": "a, }"}]') == [1, {'literal': 'a, }'}]


def test_token_creation_and_override(tmp_path, monkeypatch):
    monkeypatch.delenv('CVAUTO_PROXY_TOKEN', raising=False)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    token = load_token('test-service')
    assert len(token) >= 43 and load_token('test-service') == token
    monkeypatch.setenv('CVAUTO_PROXY_TOKEN', 'override')
    assert load_token('test-service') == 'override'


async def test_queue_serializes_and_drops_a_cancelled_waiter():
    entered = asyncio.Event()
    release = asyncio.Event()
    prompts = []

    class Latch(MockBackend):
        async def run(self, prompt, timeout_s):
            prompts.append(prompt)
            assert len(prompts) == 1 or release.is_set()
            entered.set()
            await release.wait()
            return RawCompletion(prompt)

    queue = SingleFlightQueue(Latch(), FAST, PIIGuard())
    queue.start()
    try:
        first = asyncio.create_task(queue.submit('first', ResponseFormat()))
        await entered.wait()
        cancelled = asyncio.create_task(queue.submit('cancelled', ResponseFormat()))
        second = asyncio.create_task(queue.submit('second', ResponseFormat()))
        await asyncio.sleep(0)
        assert queue.jobs.qsize() == 2
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        release.set()
        assert (await first)[0].text == 'first'
        assert (await second)[0].text == 'second'
        assert prompts == ['first', 'second']
    finally:
        await queue.close()


async def test_ambiguous_call_halts_and_is_never_repaired():
    backend = MockBackend([ProxyError('outcome_unknown'), '{"fixed":true}'])
    queue = SingleFlightQueue(backend, FAST, PIIGuard())
    queue.start()
    try:
        for _ in range(2):
            with pytest.raises(ProxyError) as error:
                await queue.submit('synthetic text', ResponseFormat(type='json_object'))
            assert error.value.code == 'outcome_unknown'
        assert queue.state == AdapterState.OUTCOME_UNKNOWN and backend.calls == 1
        queue.resume_after_reconciliation()
        assert json.loads((await queue.submit('next', ResponseFormat(type='json_object')))[0].text) == {'fixed': True}
    finally:
        await queue.close()


async def test_repair_consumes_persisted_daily_budget(tmp_path):
    backend = MockBackend(['malformed', '{"answer":42}'])
    cfg = QueueConfig(gap_s=0, jitter_s=0, daily_cap=2)
    db = tmp_path / 'usage.db'
    first = SingleFlightQueue(backend, cfg, PIIGuard(), db)
    first.start()
    try:
        result, _ = await first.submit('Return only valid JSON.', ResponseFormat(type='json_object'))
        assert json.loads(result.text) == {'answer': 42}
        assert first.calls_today == backend.calls == 2
    finally:
        await first.close()
    restarted = SingleFlightQueue(backend, cfg, PIIGuard(), db)
    restarted.start()
    try:
        with pytest.raises(ProxyError) as error:
            await restarted.submit('next day only', ResponseFormat())
        assert error.value.code == 'daily_cap_reached' and error.value.retry_after > 0
    finally:
        await restarted.close()


async def test_circuit_cooldown_requires_a_successful_fresh_probe():
    backend = MockBackend([ProxyError('extraction_failed') for _ in range(3)])
    cfg = QueueConfig(gap_s=0, jitter_s=0, circuit_cooldown_s=0.03)
    queue = SingleFlightQueue(backend, cfg, PIIGuard())
    queue.start()
    try:
        for _ in range(3):
            with pytest.raises(ProxyError, match='extract'):
                await queue.submit('test', ResponseFormat())
        assert queue.state == AdapterState.CIRCUIT_OPEN
        with pytest.raises(ProxyError) as error:
            await queue.submit('not yet', ResponseFormat())
        assert error.value.code == 'circuit_open'
        await asyncio.sleep(0.04)
        await queue.submit('reopened', ResponseFormat())
        assert backend.calls == 5 and queue.state == AdapterState.READY
    finally:
        await queue.close()


async def test_live_adapters_fail_closed():
    for backend in (CopilotWebBackend(), MuseSideChatBackend()):
        with pytest.raises(ProxyError, match='Phase 0') as error:
            await backend.run('test', 1)
        assert error.value.code == 'bridge_unavailable'
