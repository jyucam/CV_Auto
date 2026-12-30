import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Protocol

from chatproxy_core.browser import insert_prompt
from chatproxy_core.errors import ProxyError
from cvauto.db.store import DomainError, Repository, Store, canonical_json, now
from cvauto.domain.fsm import Event, transition_role
from cvauto.domain.models import Stage
from muse_proxy.adapter import MuseSideChatBackend

from . import manual
from .schemas import StatusReport

REPORT_HANDOFFS = {'START_APPLICATION', 'RESUME_AUTH'}
ACTIVE_AUTO = "transport = 'auto' AND status IN ('queued','running','awaiting_sentinel')"


def require_idle_attempt(repo: Repository, application_id: int) -> None:
    if repo.one(f'SELECT id FROM muse_jobs WHERE application_id = ? AND {ACTIVE_AUTO}', application_id):
        raise DomainError('Finish or close the active Side Chat before changing this handoff.', code='muse_busy')


def recover_interrupted(repo: Repository) -> None:
    """Recover the durable Send boundary on restart, without sending any packets."""
    for job in repo.all(f'SELECT * FROM muse_jobs WHERE {ACTIVE_AUTO}'):
        app = repo.get('applications', job['application_id'])
        role = repo.get('roles', app['role_id'])
        current = repo.latest_application(role['id'])['id'] == app['id']
        if current and job['kind'] == 'CONFIRM_SUBMIT' and job['sent_at'] and role['stage'] == Stage.SUBMITTING:
            manual.mark_outcome_unknown(repo, app['id'])
            repo.update('muse_jobs', job['id'], done_at=now())
        else:
            repo.update('muse_jobs', job['id'], status='blocked', error_code='bridge_unavailable', done_at=now())
            if current and job['kind'] in REPORT_HANDOFFS and role['stage'] == Stage.APPLYING:
                transition_role(repo, role['id'], Event.APPLICATION_BLOCKED, application_id=app['id'])


class SideChatTransport(Protocol):
    async def attach_pdfs(self, paths: list[Path]) -> None: ...
    async def send_packet(self, packet: str) -> None: ...
    async def poll_report(self, timeout_s: float) -> str: ...
    async def handle_sentinel_wait(self) -> None:
        """Wait for the person using Muse to decide; never click either button."""
        ...


class PlaywrightSideChatTransport:
    def __init__(self, *, selectors: str | Path | None = None, profile: str | Path | None = None,
                 headless: bool = False, allow_loopback_http: bool = False, stable_s: float = 1.5):
        self.backend = MuseSideChatBackend(selectors=selectors, profile=profile, headless=headless,
                                           allow_loopback_http=allow_loopback_http, stable_s=stable_s,
                                           require_attachment=True)
        self.capture = None
        self.on_send = self.on_sentinel = None

    @property
    def browser(self):
        return self.backend.require_browser()

    async def close(self) -> None:
        await self.backend.close()

    async def _check_chat(self) -> None:
        await self.backend.check_safety()
        if self.browser.page.url != self.capture.start_url:
            raise ProxyError('bridge_unavailable', 'The Side Chat changed before the packet was sent.')

    async def attach_pdfs(self, paths: list[Path]) -> None:
        field = self.browser.page.locator(self.backend.chat['attach_pdf'])
        if not await field.evaluate('(el) => el.matches("input[type=file]")'):
            raise ProxyError('bridge_unavailable', 'The Side Chat attachment selector must match a file input.')
        if len(paths) > 1 and not await field.evaluate('(el) => el.multiple'):
            raise ProxyError('bridge_unavailable', 'The Side Chat file input does not support multiple documents.')
        await self._check_chat()
        await field.set_input_files([str(path) for path in paths])

    @asynccontextmanager
    async def turn(self, on_send: Callable[[], None], on_sentinel: Callable[[bool], None]):
        async with self.browser.turn() as capture:
            self.capture, self.on_send, self.on_sentinel = capture, on_send, on_sentinel
            try:
                yield
            finally:
                self.capture = self.on_send = self.on_sentinel = None

    async def send_packet(self, packet: str) -> None:
        chat, page = self.backend.chat, self.browser.page
        if await self.backend.sentinel_visible():
            raise ProxyError('policy_blocked', 'Resolve the existing Sentinel decision before sending a packet.')
        baseline = await page.locator(chat['assistant_message']).count()
        await self._check_chat()
        await insert_prompt(self.browser, chat['composer'], packet)
        self.capture.watch(assistant=chat['assistant_message'], working=chat['working'], baseline=baseline,
                           stable_s=self.backend.stable_s, safety=self._check_sentinel, read_message=self._read_message)
        await self.capture.send(chat['send'], before_send=self.on_send)

    async def _read_message(self, message) -> str:
        if selector := self.backend.chat.get('report_block'):
            blocks = await message.locator(selector).all_inner_texts()
            if blocks:
                return '\n\n'.join(f'```cvauto-report\n{block.strip()}\n```' for block in blocks)
        return await message.inner_text()

    async def _check_sentinel(self) -> bool:
        await self.backend.check_safety()
        if await self.backend.sentinel_visible():
            await self.handle_sentinel_wait()
            return False
        return True

    async def handle_sentinel_wait(self) -> None:
        self.on_sentinel(True)
        while await self.backend.sentinel_visible():
            self.capture.check_connection()
            await self.backend.check_safety()
            await asyncio.sleep(0.1)
        self.capture.check_connection()
        self.on_sentinel(False)

    async def poll_report(self, timeout_s: float) -> str:
        async with asyncio.timeout(timeout_s):
            return await self.capture.waiter


class MuseAutoDispatcher:
    def __init__(self, transport: PlaywrightSideChatTransport | None = None, *, timeout_s: float = 600):
        self.transport = transport if transport is not None else PlaywrightSideChatTransport()
        self.timeout_s = timeout_s
        self.lock = asyncio.Lock()

    @property
    def configured(self) -> bool:
        return self.transport.backend.browser is not None

    def require_ready(self) -> None:
        try:
            self.transport.backend.require_browser()
        except ProxyError as error:
            raise DomainError(str(error), error.status, error.code) from None

    async def close(self) -> None:
        async with self.lock:
            await self.transport.close()

    async def dispatch_start(self, store: Store, application_id: int) -> dict:
        return await self._dispatch(store, application_id, 'START_APPLICATION')

    async def dispatch_resume_auth(self, store: Store, application_id: int) -> dict:
        return await self._dispatch(store, application_id, 'RESUME_AUTH')

    async def dispatch_confirm(self, store: Store, application_id: int) -> dict:
        return await self._dispatch(store, application_id, 'CONFIRM_SUBMIT')

    async def dispatch_status(self, store: Store, application_id: int) -> dict:
        return await self._dispatch(store, application_id, 'STATUS')

    async def _dispatch(self, store: Store, application_id: int, kind: str) -> dict:
        self.require_ready()
        if self.lock.locked():
            raise DomainError('Muse is handling a packet already. Finish it in the browser before sending another.', code='muse_busy')
        async with self.lock:
            transport = self.transport
            browser = transport.browser
            with store.transaction(write=True) as repo:
                require_idle_attempt(repo, application_id)
                if kind == 'START_APPLICATION':
                    packet = manual.start_packet(repo, store, application_id, transport='auto')
                elif kind == 'RESUME_AUTH':
                    packet = manual.resume_auth_packet(repo, store, application_id, transport='auto')
                elif kind == 'CONFIRM_SUBMIT':
                    packet = manual.confirm_packet(repo, application_id, transport='auto')
                else:
                    packet = manual.status_packet(repo, application_id, transport='auto')
                _, role, cv = manual.current_application(repo, application_id)
                dispatch_stage = role['stage']
                job = repo.one('SELECT * FROM muse_jobs WHERE nonce=?', packet['nonce'])
                job_id, ref = job['id'], job['side_chat_ref']
                if kind in ('CONFIRM_SUBMIT', 'STATUS'):
                    previous = repo.one('SELECT side_chat_ref FROM muse_jobs WHERE application_id=? AND kind=? '
                                        'ORDER BY id DESC LIMIT 1', application_id,
                                        'START_APPLICATION' if kind == 'CONFIRM_SUBMIT' else 'CONFIRM_SUBMIT')
                    ref = previous and previous['side_chat_ref']
                    if not ref:
                        raise DomainError('No saved Side Chat for this handoff. Switch to manual and use the original chat.',
                                          code='side_chat_unavailable')
                    repo.update('muse_jobs', job_id, side_chat_ref=ref)

            send_started = False

            def on_send() -> None:
                nonlocal send_started
                with store.transaction(write=True) as repo:
                    _, role, _ = manual.current_application(repo, application_id)
                    if role['stage'] != dispatch_stage or repo.get('muse_jobs', job_id)['status'] != 'running':
                        raise DomainError('This Muse handoff is no longer active.')
                    repo.update('muse_jobs', job_id, sent_at=now())
                send_started = True

            def on_sentinel(visible: bool) -> None:
                with store.transaction(write=True) as repo:
                    job = repo.get('muse_jobs', job_id)
                    if job['status'] != ('running' if visible else 'awaiting_sentinel'):
                        raise DomainError('This Muse handoff is no longer active.')
                    log = [*(job['sentinel_log_json'] or []), {'at': now(), 'event': 'shown' if visible else 'cleared'}]
                    repo.update('muse_jobs', job_id, status='awaiting_sentinel' if visible else 'running', sentinel_log_json=log)

            try:
                async with asyncio.timeout(self.timeout_s), browser.operation():
                    if kind == 'START_APPLICATION':
                        ref = await transport.backend.open_side_chat()
                    else:
                        await transport.backend.resume_side_chat(ref)
                    with store.transaction(write=True) as repo:
                        repo.update('muse_jobs', job_id, side_chat_ref=ref, status='running')
                    async with transport.turn(on_send, on_sentinel):
                        if kind == 'START_APPLICATION':
                            with store.transaction() as repo:
                                paths = manual.verified_documents(store, cv, packet['documents'], repo=repo)
                            await transport.attach_pdfs(paths)
                        await transport.send_packet(canonical_json(packet))
                        raw = await transport.poll_report(self.timeout_s)
                return self._import(store, application_id, kind, packet, job_id, raw)
            except (ProxyError, DomainError, TimeoutError, asyncio.CancelledError) as error:
                unknown = kind == 'CONFIRM_SUBMIT' and send_started
                code = ('outcome_unknown' if unknown else 'upstream_timeout' if isinstance(error, TimeoutError)
                        else 'bridge_unavailable' if isinstance(error, asyncio.CancelledError) else error.code)
                with store.transaction(write=True) as repo:
                    _, role, _ = manual.current_application(repo, application_id)
                    if unknown and role['stage'] == Stage.SUBMITTING:
                        manual.mark_outcome_unknown(repo, application_id)
                        repo.update('muse_jobs', job_id, done_at=now())
                    else:
                        job = repo.get('muse_jobs', job_id)
                        if job['status'] in ('queued', 'running', 'awaiting_sentinel'):
                            repo.update('muse_jobs', job_id, status='blocked', error_code=code, done_at=now())
                            if kind in REPORT_HANDOFFS and role['stage'] == Stage.APPLYING:
                                transition_role(repo, role['id'], Event.APPLICATION_BLOCKED, application_id=application_id)
                if isinstance(error, asyncio.CancelledError):
                    raise
                if unknown:
                    raise DomainError('CONFIRM may have been sent. Do not resend; reconcile with read-only STATUS.', 502, code) from None
                if isinstance(error, DomainError):
                    raise
                if isinstance(error, TimeoutError):
                    error = ProxyError(code)
                raise DomainError(str(error), error.status, code) from None

    @staticmethod
    def _import(store: Store, application_id: int, kind: str, packet: dict, job_id: int, raw: str) -> dict:
        with store.transaction(write=True) as repo:
            repo.update('muse_jobs', job_id, polled_at=now())
            if kind in REPORT_HANDOFFS:
                if not manual.FENCE.search(raw):
                    raise DomainError('Muse did not return a cvauto-report block.', 422, 'invalid_muse_packet')
                return {'packet': packet, **manual.import_report(repo, application_id, raw)}
            try:
                receipt = manual.import_receipt(repo, store, application_id, raw, expected_job_id=job_id)
            except DomainError as error:
                if kind != 'STATUS' or error.code != 'invalid_muse_packet':
                    raise
                status = manual._parse(StatusReport, raw)
                if status.application_id != packet['application_id'] or status.nonce != packet['nonce']:
                    raise DomainError('STATUS report does not match the issued handoff.', 422, 'wrong_muse_job') from None
                payload = status.model_dump(mode='json', exclude_none=True)
                repo.update('muse_jobs', job_id, status='reported', raw_reply=canonical_json(payload), done_at=now())
                return {'packet': packet, 'stage': Stage.OUTCOME_UNKNOWN, 'status_report': payload}
            return {'packet': packet, 'stage': Stage.SUBMITTED, 'application': receipt}
