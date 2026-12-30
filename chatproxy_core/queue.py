import asyncio
import json
import logging
import math
import random
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from enum import StrEnum
from pathlib import Path
from time import monotonic

from .backend import ChatBackend, RawCompletion
from .contract import ResponseFormat
from .errors import ProxyError
from .flatten import TEXT_ONLY, bounded, untrusted_data
from .jsonmode import extract_json, strip_citations
from .pii_guard import PIIGuard

LOG = logging.getLogger(__name__)


class AdapterState(StrEnum):
    STOPPED = 'STOPPED'
    AUTH_REQUIRED = 'AUTH_REQUIRED'
    READY = 'READY'
    RESERVED = 'RESERVED'
    SUBMITTED = 'SUBMITTED'
    GENERATING = 'GENERATING'
    VALIDATING = 'VALIDATING'
    RATE_LIMITED = 'RATE_LIMITED'
    CHECKPOINT = 'CHECKPOINT'
    POLICY_BLOCKED = 'POLICY_BLOCKED'
    CIRCUIT_OPEN = 'CIRCUIT_OPEN'
    OUTCOME_UNKNOWN = 'OUTCOME_UNKNOWN'


PAUSED = {
    'auth_required': AdapterState.AUTH_REQUIRED, 'account_checkpoint': AdapterState.CHECKPOINT,
    'policy_blocked': AdapterState.POLICY_BLOCKED, 'outcome_unknown': AdapterState.OUTCOME_UNKNOWN,
}
TRANSIENT = {'bridge_unavailable', 'extraction_failed', 'invalid_json_output', 'upstream_timeout'}


@dataclass(frozen=True)
class QueueConfig:
    gap_s: float = 25
    jitter_s: float = 20
    daily_cap: int = 150
    timeout_s: float = 150
    max_prompt_chars: int = 12_000
    repairs: int = 1
    circuit_cooldown_s: float = 900
    throttle_cooldown_s: int = 2700

    def __post_init__(self):
        if not 0 <= self.repairs <= 2 or self.daily_cap < 1:
            raise ValueError('Use 0–2 JSON repairs and a positive daily cap.')


@dataclass
class Job:
    prompt: str
    fmt: ResponseFormat
    future: asyncio.Future[tuple[RawCompletion, int]]


class SingleFlightQueue:
    def __init__(self, backend: ChatBackend, config: QueueConfig, guard: PIIGuard,
                 usage_db: Path | None = None):
        self.backend, self.config, self.guard, self.usage_db = backend, config, guard, usage_db
        self.jobs: asyncio.Queue[Job] = asyncio.Queue(maxsize=20)
        self.state = AdapterState.STOPPED
        self.worker: asyncio.Task | None = None
        self.last_success_at: datetime | None = None
        self._day = ''
        self._calls = 0
        self._next_call = 0.0
        self._cooldown_until = 0.0
        self._failures = 0
        self._halt: ProxyError | None = None

    def _roll_day(self):
        day = datetime.now(UTC).date().isoformat()
        if day == self._day:
            return
        self._calls = 0
        if self.usage_db:
            self.usage_db.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.usage_db)) as conn, conn:
                conn.execute('CREATE TABLE IF NOT EXISTS proxy_usage (day TEXT PRIMARY KEY, calls INTEGER NOT NULL)')
                row = conn.execute('SELECT calls FROM proxy_usage WHERE day = ?', (day,)).fetchone()
                if row:
                    self._calls = row[0]
        self._day = day

    @property
    def calls_today(self) -> int:
        self._roll_day()
        return self._calls

    def _count_call(self):
        if self.calls_today >= self.config.daily_cap:
            tomorrow = datetime.combine(datetime.now(UTC).date() + timedelta(days=1), time.min, UTC)
            raise ProxyError('daily_cap_reached', retry_after=math.ceil((tomorrow - datetime.now(UTC)).total_seconds()))
        if self.usage_db:
            with closing(sqlite3.connect(self.usage_db)) as conn, conn:
                conn.execute('INSERT INTO proxy_usage VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET calls = calls + 1',
                             (self._day,))
        self._calls += 1

    def start(self):
        unavailable = self.backend.health_info().unavailable
        self.state = PAUSED.get(unavailable, AdapterState.STOPPED if unavailable else AdapterState.READY)
        self.worker = asyncio.create_task(self._worker())

    async def close(self):
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
            self.worker = None
        while not self.jobs.empty():
            job = self.jobs.get_nowait()
            if not job.future.done():
                job.future.set_exception(ProxyError('bridge_unavailable'))
            self.jobs.task_done()
        self.state = AdapterState.STOPPED

    def resume_after_reconciliation(self):
        """Called only by the operator/adapter after verifying a clean upstream state."""
        if self._halt is not None:
            self._halt = None
            self._failures = 0
            self.state = AdapterState.READY

    def _check_accepting(self):
        if self._halt:
            raise ProxyError(self._halt.code, str(self._halt))
        if self.worker is None:
            raise ProxyError('bridge_unavailable')
        if self.state in (AdapterState.CIRCUIT_OPEN, AdapterState.RATE_LIMITED):
            remaining = self._cooldown_until - monotonic()
            if remaining > 0:
                code = 'circuit_open' if self.state == AdapterState.CIRCUIT_OPEN else 'upstream_rate_limited'
                raise ProxyError(code, retry_after=math.ceil(remaining))

    async def submit(self, prompt: str, fmt: ResponseFormat) -> tuple[RawCompletion, int]:
        self._check_accepting()
        future = asyncio.get_running_loop().create_future()
        try:
            self.jobs.put_nowait(Job(prompt, fmt, future))
        except asyncio.QueueFull:
            raise ProxyError('queue_full') from None
        return await future

    async def _call(self, prompt: str, future: asyncio.Future) -> RawCompletion:
        self.state = AdapterState.RESERVED
        await asyncio.sleep(max(0, self._next_call - monotonic()))
        if future.cancelled():
            self.state = AdapterState.READY
            raise ClientGone
        if not self.backend.health_info().unavailable:
            self._count_call()
        self.state = AdapterState.SUBMITTED
        try:
            self.state = AdapterState.GENERATING
            return await self.backend.run(prompt, self.config.timeout_s)
        except TimeoutError:
            raise ProxyError('upstream_timeout') from None
        finally:
            self._next_call = monotonic() + self.config.gap_s + random.uniform(0, self.config.jitter_s)

    async def _run(self, job: Job) -> tuple[RawCompletion, int]:
        self._check_accepting()
        if self.state == AdapterState.CIRCUIT_OPEN:
            pong = 'PONG-' + secrets.token_hex(4)
            probe = await self._call(f'Reply with exactly: {pong}', job.future)
            if probe.text.strip() != pong or probe.refusal:
                raise ProxyError('extraction_failed', 'The half-open upstream probe failed.')
            self._failures = 0
        prompt, prompt_chars = job.prompt, 0
        for attempt in range(self.config.repairs + 1):
            raw = await self._call(prompt, job.future)
            prompt_chars += len(prompt)
            self.state = AdapterState.VALIDATING
            if raw.refusal:
                return RawCompletion(refusal=strip_citations(raw.refusal), cleanup_failed=raw.cleanup_failed), prompt_chars
            text = strip_citations(raw.text)
            if job.fmt.type == 'text':
                if not text:
                    raise ProxyError('extraction_failed')
                return RawCompletion(text, cleanup_failed=raw.cleanup_failed), prompt_chars
            try:
                schema = job.fmt.json_schema.schema_ if job.fmt.json_schema else None
                result = extract_json(raw.text, schema=schema, object_only=job.fmt.type == 'json_object')
                return RawCompletion(json.dumps(result, ensure_ascii=False), cleanup_failed=raw.cleanup_failed), prompt_chars
            except ProxyError:
                if attempt == self.config.repairs or job.future.cancelled():
                    raise
                prompt = bounded(f'{job.prompt}\n\n{TEXT_ONLY}\nThe previous answer was invalid. '
                                 f'Return corrected JSON only.\n{untrusted_data(text, "previous_answer")}',
                                 self.config.max_prompt_chars)
                self.guard.check(prompt)
        raise AssertionError('JSON validation loop has no result')

    def _handle_error(self, error: ProxyError):
        if error.code in PAUSED:
            self._halt = ProxyError(error.code, str(error))
            self.state = PAUSED[error.code]
        elif error.code == 'upstream_rate_limited':
            error.retry_after = error.retry_after or self.config.throttle_cooldown_s
            self._cooldown_until = monotonic() + error.retry_after
            self.state = AdapterState.RATE_LIMITED
        elif error.code == 'bridge_unavailable' and self.backend.health_info().unavailable == error.code:
            self.state = AdapterState.STOPPED
        elif error.code in TRANSIENT:
            self._failures += 1
            if self._failures >= 3:
                self._cooldown_until = monotonic() + self.config.circuit_cooldown_s
                self.state = AdapterState.CIRCUIT_OPEN
            else:
                self.state = AdapterState.STOPPED if error.code == 'bridge_unavailable' else AdapterState.READY
        elif self.state in (AdapterState.RESERVED, AdapterState.VALIDATING):
            self.state = AdapterState.READY

    async def _worker(self):
        while True:
            job = await self.jobs.get()
            try:
                if job.future.cancelled():
                    continue
                result = await self._run(job)
                self._failures = 0
                self.last_success_at = datetime.now(UTC)
                self.state = AdapterState.READY
                if not job.future.done():
                    job.future.set_result(result)
            except ClientGone:
                continue
            except asyncio.CancelledError:
                job.future.cancel()
                raise
            except Exception as exc:
                if isinstance(exc, ProxyError):
                    error = exc
                else:
                    LOG.error('Adapter worker hit an unexpected %s', type(exc).__name__)
                    error = ProxyError('outcome_unknown' if self.state in (AdapterState.SUBMITTED, AdapterState.GENERATING)
                                       else 'bridge_unavailable')
                self._handle_error(error)
                if not job.future.done():
                    job.future.set_exception(ProxyError(error.code, str(error), param=error.param,
                                                        retry_after=error.retry_after))
            finally:
                self.jobs.task_done()


class ClientGone(Exception):
    pass
