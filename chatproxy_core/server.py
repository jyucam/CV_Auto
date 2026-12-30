import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError

from .backend import ChatBackend
from .contract import (AssistantMessage, ChatCompletion, ChatRequest, Choice, Health,
                       ModelInfo, ModelsResponse, Usage)
from .errors import ProxyError
from .flatten import flatten
from .pii_guard import PIIGuard
from .queue import AdapterState, QueueConfig, SingleFlightQueue
from .security import ProxySecurity


def create_proxy_app(backend: ChatBackend, *, model: str, port: int, token: str,
                     config: QueueConfig | None = None, deny_list: tuple[str, ...] = (),
                     usage_db: Path | None = None) -> FastAPI:
    config = config or QueueConfig()
    guard = PIIGuard(deny_list)
    queue = SingleFlightQueue(backend, config, guard, usage_db)

    @asynccontextmanager
    async def lifespan(app):
        try:
            if start := getattr(backend, 'start', None):
                await start()
            queue.start()
            yield
        finally:
            await queue.close()
            if close := getattr(backend, 'close', None):
                await close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(ProxySecurity, port=port, token=token)
    app.state.queue = queue

    @app.exception_handler(ProxyError)
    async def proxy_error(request: Request, exc: ProxyError):
        return exc.response()

    @app.exception_handler(RequestValidationError)
    async def malformed(request: Request, exc: RequestValidationError):
        loc = exc.errors()[0]['loc']
        param = str(loc[1]) if len(loc) > 1 and isinstance(loc[1], str) else None
        return ProxyError('unsupported_parameter', param=param).response()

    @app.get('/health', response_model_exclude_none=False)
    async def health() -> Health:
        info = backend.health_info()
        state = AdapterState.STOPPED if info.unavailable == 'bridge_unavailable' else queue.state
        return Health(adapter_state=state, backend=info.backend, identity_class=info.identity_class,
                      queue_depth=queue.jobs.qsize(), calls_today=queue.calls_today, daily_cap=config.daily_cap,
                      last_success_at=queue.last_success_at, adapter_version=info.adapter_version)

    @app.get('/v1/models')
    async def models() -> ModelsResponse:
        return ModelsResponse(data=[ModelInfo(id=model)])

    @app.post('/v1/chat/completions', response_model=ChatCompletion)
    async def completions(payload: ChatRequest, request: Request, response: Response):
        if payload.model != model:
            raise ProxyError('unsupported_parameter', 'Model is not served by this proxy.', param='model')
        prompt = flatten(payload, config.max_prompt_chars)
        guard.check(prompt)

        async def disconnected():
            while (await request.receive())['type'] != 'http.disconnect':
                continue

        result = asyncio.create_task(queue.submit(prompt, payload.response_format))
        monitor = asyncio.create_task(disconnected())
        try:
            await asyncio.wait((result, monitor), return_when=asyncio.FIRST_COMPLETED)
            if not result.done():
                return Response(status_code=499)
            raw, prompt_chars = result.result()
        finally:
            for task in (result, monitor):
                if not task.done():
                    task.cancel()
            await asyncio.gather(result, monitor, return_exceptions=True)
        if payload.ignored:
            response.headers['X-Proxy-Ignored-Params'] = ', '.join(payload.ignored)
        if raw.cleanup_failed:
            response.headers['X-Proxy-Thread-Cleanup'] = 'failed'
        prompt_tokens, completion_tokens = prompt_chars // 4, len(raw.refusal or raw.text) // 4
        return ChatCompletion(id='chatcmpl-' + uuid4().hex, created=int(time.time()), model=model,
                              choices=[Choice(message=AssistantMessage(content=raw.text if raw.refusal is None else None,
                                                                       refusal=raw.refusal),
                                              finish_reason='content_filter' if raw.refusal else 'stop')],
                              usage=Usage(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                                          total_tokens=prompt_tokens + completion_tokens))
    return app
