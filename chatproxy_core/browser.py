import asyncio
import json
import os
import re
import tomllib
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .backend import BackendHealth, RawCompletion
from .errors import ProxyError

if TYPE_CHECKING:
    from playwright.async_api import Locator, Page, Request, Response, WebSocket

BROWSER_ARGS = ['--disable-background-timer-throttling', '--disable-renderer-backgrounding',
                '--disable-backgrounding-occluded-windows']
CHANNELS = ('msedge', 'chrome')
ACTION_MS = 10_000


def profile_path(name: str, override: str | Path | None = None) -> Path:
    base = Path(os.environ.get('LOCALAPPDATA', Path.home() / '.local' / 'share')) / 'CV_Auto' / 'profiles'
    return Path(override or Path(os.environ.get('CVAUTO_PROFILE_ROOT', base)) / name).resolve()


def _origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlsplit(url)
    scheme = {'ws': 'http', 'wss': 'https'}.get(parsed.scheme, parsed.scheme)
    port = parsed.port
    return scheme, parsed.hostname or '', port if port is not None else {'http': 80, 'https': 443}.get(scheme)


@dataclass(frozen=True)
class TransportSpec:
    url_substring: str = ''
    text_json_path: str = ''
    done_field: str = ''
    done_value: str | int | float | bool = True
    snapshot_mode: bool = False
    refusal_patterns: tuple[re.Pattern, ...] = ()
    throttle_patterns: tuple[re.Pattern, ...] = ()

    @classmethod
    def load(cls, table: dict) -> 'TransportSpec':
        if not isinstance(table, dict) or table.keys() - cls.__dataclass_fields__.keys():
            raise ValueError('Invalid or unknown [transport] keys.')
        options = dict(table)
        for key in ('url_substring', 'text_json_path', 'done_field'):
            if key in table and not isinstance(table[key], str):
                raise ValueError(f'[transport].{key} must be a string.')
        if (table.get('text_json_path') or table.get('done_field')) and not table.get('url_substring', '').strip():
            raise ValueError('[transport] extraction requires a specific url_substring.')
        if 'snapshot_mode' in table and not isinstance(table['snapshot_mode'], bool):
            raise ValueError('[transport].snapshot_mode must be a boolean.')
        if 'done_value' in table and type(table['done_value']) not in (str, bool, int, float):
            raise ValueError('[transport].done_value must be a string, number or boolean.')
        for key in ('refusal_patterns', 'throttle_patterns'):
            if key in table:
                if not isinstance(table[key], list) or not all(isinstance(item, str) and item for item in table[key]):
                    raise ValueError(f'[transport].{key} must be an array of nonempty regex strings.')
                try:
                    options[key] = tuple(re.compile(item, re.I) for item in table[key])
                except re.error:
                    raise ValueError(f'[transport].{key} contains an invalid regex.') from None
        return cls(**options)

    def completion(self, text: str, *, cleanup_failed: bool = False) -> RawCompletion:
        if any(pattern.search(text) for pattern in self.throttle_patterns):
            raise ProxyError('upstream_rate_limited')
        if any(pattern.search(text) for pattern in self.refusal_patterns):
            return RawCompletion(refusal=text, cleanup_failed=cleanup_failed)
        return RawCompletion(text, cleanup_failed=cleanup_failed)


@dataclass(frozen=True)
class SelectorPack:
    origin: str
    sections: dict[str, dict[str, str]]
    transport: TransportSpec

    @classmethod
    def load(cls, path: Path, required: dict[str, tuple[str, ...]], *,
             allow_loopback_http: bool = False, origin_only: bool = False) -> 'SelectorPack':
        with path.open('rb') as file:
            data = tomllib.load(file)
        origin = data.get('origin')
        parsed = urlsplit(origin) if isinstance(origin, str) else None
        if (not parsed or not parsed.hostname or parsed.username is not None or parsed.path not in ('', '/')
                or parsed.query or parsed.fragment or any(c.isspace() for c in origin) or '\\' in origin
                or (parsed.scheme != 'https' and not (allow_loopback_http and parsed.scheme == 'http'
                                                       and parsed.hostname in ('127.0.0.1', 'localhost', '::1')))):
            raise ValueError('Set origin to the exact HTTPS origin (scheme, host and optional port; no page path).')
        _origin(origin)  # Validate the port too.
        if origin_only:
            return cls(origin.rstrip('/'), {}, TransportSpec())
        sections = {}
        missing = []
        for section, keys in required.items():
            table = data.get(section, {})
            if not isinstance(table, dict) or any(not isinstance(value, str) for value in table.values()):
                raise ValueError(f'[{section}] must contain selector strings.')
            sections[section] = {key: value.strip() for key, value in table.items() if value.strip()}
            missing.extend(f'[{section}].{key}' for key in keys if key not in sections[section])
        if missing:
            raise ValueError('Missing selectors: ' + ', '.join(missing) + '.')
        return cls(origin.rstrip('/'), sections, TransportSpec.load(data.get('transport', {})))

    def check_url(self, url: str) -> None:
        parsed = urlsplit(url)
        host = parsed.hostname or ''
        if host == 'mcas.ms' or host.endswith('.mcas.ms'):
            raise ProxyError('policy_blocked', 'Defender session proxy detected; use an unmanaged personal session.')
        if host in ('login.live.com', 'login.microsoftonline.com') or 'login' in parsed.path.lower().split('/'):
            raise ProxyError('auth_required')
        if parsed.scheme not in ('http', 'https') or parsed.username is not None or _origin(url) != _origin(self.origin):
            raise ProxyError('policy_blocked', 'The browser left the configured origin.')


async def has_visible(page: 'Page', selector: str | None) -> bool:
    if selector:
        for node in await page.locator(selector).all():
            if await node.is_visible():
                return True
    return False


def extract_json_path(obj: object, dotted_path: str) -> object:
    for key in dotted_path.split('.'):
        if isinstance(obj, dict):
            obj = obj.get(key)
        elif isinstance(obj, list) and key.isascii() and key.isdecimal() and int(key) < len(obj):
            obj = obj[int(key)]
        else:
            return None
    return obj


async def wait_stable_text(page: 'Page', selector: str, working: str, baseline: int, stable_s: float,
                           check: Callable[[], Awaitable[tuple[bool, str]]],
                           read_message: Callable[['Locator'], Awaitable[str]] | None = None) -> str:
    previous, changed = '', monotonic()
    while True:
        clear, network_text = await check()
        if clear and network_text:
            return network_text
        text = ''
        if clear and not await has_visible(page, working):
            messages = (await page.locator(selector).all())[baseline:]
            parts = []
            for message in messages:
                if not await message.is_visible():
                    continue
                part = await read_message(message) if read_message else await message.inner_text()
                parts.append(part.strip())
            text = '\n\n'.join(filter(None, parts))
        if text != previous:
            previous, changed = text, monotonic()
        if text and monotonic() - changed >= stable_s:
            # A blocker or a completion event can arrive while reading the DOM.
            clear, network_text = await check()
            if clear:
                return network_text or text
            previous = ''
        await asyncio.sleep(0.1)


class PersistentBrowser:
    def __init__(self, pack: SelectorPack, profile: Path, *, channel: str, headless: bool = False):
        if channel not in CHANNELS:
            raise ValueError('Use the installed msedge or chrome channel.')
        self.pack, self.profile, self.channel, self.headless = pack, profile, channel, headless
        self.page = self.context = self._playwright = self._turn = None
        self._crashed = False

    @asynccontextmanager
    async def operation(self):
        try:
            from playwright.async_api import Error
        except ImportError:
            raise ProxyError('bridge_unavailable', "Install Playwright with pip install -e '.[browser]'.") from None
        try:
            yield
        except Error:
            # Playwright diagnostics may contain the page URL, selector or page contents.
            raise ProxyError('bridge_unavailable', 'Browser operation failed. Check the browser, profile lock and selectors; '
                                                  'see PROXY_SETUP_README.md.') from None

    async def start(self) -> 'Page':
        if self.page and not self.page.is_closed() and not self._crashed:
            return self.page
        await self.close()
        async with self.operation():
            from playwright.async_api import async_playwright

            self._playwright = await async_playwright().start()
            try:
                self.context = await self._playwright.chromium.launch_persistent_context(
                    user_data_dir=str(self.profile), channel=self.channel, headless=self.headless,
                    args=BROWSER_ARGS, timeout=ACTION_MS,
                )
                self.context.set_default_timeout(ACTION_MS)
                self.page = next((page for page in self.context.pages if page.url == 'about:blank'), None)
                if self.page is None:
                    self.page = await self.context.new_page()
                self._crashed = False
                self.page.on('crash', self._on_crash)
                self.page.on('websocket', self._on_websocket)
                # Let the attended login command open redirects, but never type there.
                await self.page.goto(self.pack.origin, wait_until='domcontentloaded')
            except BaseException:
                await self.close()
                raise
        return self.page

    async def close(self) -> None:
        if self._playwright:
            try:
                if self.context:
                    await self.context.close()
            finally:
                await self._playwright.stop()
                self.page = self.context = self._playwright = None

    def _on_crash(self, _page) -> None:
        self._crashed = True

    def _on_websocket(self, socket: 'WebSocket') -> None:
        if not self.pack.transport.url_substring or not self.matches_transport(socket.url):
            return

        def frame(data):
            if self._turn and self._turn.submitted:
                self._turn.ingest(data)

        def disconnected(*_):
            if self._turn and self._turn.submitted and not self._turn.done:
                self._turn.lost = True

        socket.on('framereceived', frame)
        socket.on('socketerror', disconnected)
        socket.on('close', disconnected)

    def matches_transport(self, url: str) -> bool:
        # Only the configured first-party turn endpoint is read, never auth traffic or headers.
        return (_origin(url) == _origin(self.pack.origin)
                and self.pack.transport.url_substring in urlsplit(url).path)

    async def navigate(self, url: str) -> None:
        self.pack.check_url(url)
        await self.page.goto(url, wait_until='domcontentloaded')
        self.pack.check_url(self.page.url)

    @asynccontextmanager
    async def turn(self):
        capture = TurnCapture(self)
        self._turn = capture
        try:
            yield capture
        finally:
            self._turn = None
            await capture.close()


class TurnCapture:
    def __init__(self, browser: PersistentBrowser):
        self.browser, self.page = browser, browser.page
        self.spec = browser.pack.transport
        self.submitted = self.done = self.lost = False
        self.error: ProxyError | None = None
        self.text = ''
        self.start_url = self.page.url
        self.requests: set['Request'] = set()
        self.reads: set[asyncio.Task] = set()
        self.waiter: asyncio.Task | None = None
        self.listeners = {'request': self._request, 'response': self._response, 'requestfailed': self._request_failed,
                          'framenavigated': self._navigation, 'close': self._disconnect, 'crash': self._disconnect}
        for name, handler in self.listeners.items():
            self.page.on(name, handler)

    def _disconnect(self, _) -> None:
        if self.submitted:
            self.lost = True

    def _navigation(self, frame) -> None:
        if frame == self.page.main_frame:
            self._disconnect(frame)

    def _request(self, request: 'Request') -> None:
        if (self.submitted and request.resource_type in ('xhr', 'fetch')
                and (self.spec.url_substring or request.method == 'POST') and self.browser.matches_transport(request.url)):
            self.requests.add(request)

    def _request_failed(self, request: 'Request') -> None:
        if self.spec.url_substring and request in self.requests and not self.done:
            self.lost = True

    def _response(self, response: 'Response') -> None:
        if response.request not in self.requests:
            return
        if response.status in (401, 403, 429):
            self.error = ProxyError('upstream_rate_limited' if response.status == 429 else 'auth_required')
        elif self.spec.url_substring and (self.spec.text_json_path or self.spec.done_field) and response.ok:
            task = asyncio.create_task(self._read(response))
            self.reads.add(task)
            task.add_done_callback(self.reads.discard)

    async def _read(self, response: 'Response') -> None:
        from playwright.async_api import Error

        try:
            mime = (await response.header_value('content-type') or '').split(';', 1)[0].strip().lower()
            if mime == 'text/event-stream' or mime.endswith('/json') or mime.endswith('+json'):
                self.ingest(await response.body(), sse=mime == 'text/event-stream')
        except Error:
            # This body is unavailable; an intact page can still supply the completed DOM reply.
            return

    def ingest(self, data: str | bytes, *, sse: bool = False) -> None:
        text = data.decode('utf-8', errors='replace') if isinstance(data, bytes) else data
        records = (re.split(r'\r?\n\r?\n', text.strip()) if sse else [text])
        for record in records:
            if self.done:
                break
            if sse:
                record = '\n'.join(line[5:].lstrip(' ') for line in record.splitlines() if line.startswith('data:'))
                if record == '[DONE]':
                    self.done = True
                    break
            try:
                obj = json.loads(record)
            except ValueError:
                continue
            if self.spec.text_json_path and isinstance(piece := extract_json_path(obj, self.spec.text_json_path), str):
                self.text = piece if self.spec.snapshot_mode else self.text + piece
            if self.spec.done_field:
                marker = extract_json_path(obj, self.spec.done_field)
                self.done = type(marker) is type(self.spec.done_value) and marker == self.spec.done_value

    def check_connection(self) -> None:
        if self.lost or self.page.is_closed():
            raise ProxyError('outcome_unknown' if self.submitted else 'bridge_unavailable')
        if self.error:
            raise self.error

    def watch(self, *, assistant: str, working: str, baseline: int, stable_s: float,
              safety: Callable[[], Awaitable[bool]], read_message: Callable[['Locator'], Awaitable[str]] | None = None) -> None:
        async def check():
            self.check_connection()
            clear = await safety()
            self.check_connection()
            return self.submitted and clear, self.text.strip() if self.done else ''

        self.waiter = asyncio.create_task(wait_stable_text(self.page, assistant, working, baseline, stable_s, check, read_message))

    async def send(self, selector: str, before_send: Callable[[], None] | None = None) -> None:
        button = self.page.locator(selector)
        await button.click(trial=True)
        if self.waiter.done():
            self.waiter.result()
        self.check_connection()
        self.browser.pack.check_url(self.page.url)
        if self.page.url != self.start_url:
            raise ProxyError('bridge_unavailable', 'The chat changed before Send; nothing was sent.')
        if before_send:
            before_send()
        # The click can reach the page even if Playwright never acknowledges it.
        self.submitted = True
        await button.click(no_wait_after=True)
        self.check_connection()

    async def close(self) -> None:
        for name, handler in self.listeners.items():
            self.page.remove_listener(name, handler)
        tasks = [*self.reads, *([self.waiter] if self.waiter else [])]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def insert_prompt(browser: PersistentBrowser, composer: str, prompt: str) -> None:
    browser.pack.check_url(browser.page.url)
    field = browser.page.locator(composer)
    await field.focus()
    if not await field.evaluate('(el) => el === document.activeElement && !el.readOnly && '
                                '(el.isContentEditable ? !el.textContent.trim() : '
                                'el.matches("textarea, input[type=text], input:not([type])") && !el.value)'):
        raise ProxyError('bridge_unavailable', 'The composer selector must focus an empty, editable text field.')
    browser.pack.check_url(browser.page.url)
    await browser.page.keyboard.insert_text(prompt)


class LiveBrowserBackend:
    """Shared configuration, lifecycle and probe reporting; adapters own site-specific safety checks."""

    def __init__(self, *, model: str, selectors: Path, required: dict[str, tuple[str, ...]], profile: Path,
                 channel: str, headless: bool, allow_loopback_http: bool, stable_s: float):
        self.model, self.selectors, self.required, self.stable_s = model, selectors, required, stable_s
        self.browser = None
        self.issue: ProxyError | None = None
        self.identity_class = None
        try:
            pack = SelectorPack.load(selectors, required, allow_loopback_http=allow_loopback_http)
        except (OSError, ValueError) as error:
            reason = 'Selector pack missing or unreadable.' if isinstance(error, OSError) else str(error)
            self.issue = ProxyError('bridge_unavailable', f'{reason} Complete Phase 0 in PROXY_SETUP_README.md.')
        else:
            self.browser = PersistentBrowser(pack, profile, channel=channel, headless=headless)

    def health_info(self) -> BackendHealth:
        return BackendHealth(self.model, identity_class=self.identity_class, unavailable=self.issue and self.issue.code)

    def require_browser(self) -> PersistentBrowser:
        if self.browser is None:
            raise self.issue
        return self.browser

    async def start(self) -> None:
        try:
            await self.require_browser().start()
            await self.preflight()
        except ProxyError as error:
            self.issue = error
        else:
            self.issue = None

    async def close(self) -> None:
        if self.browser:
            await self.browser.close()

    async def probe(self) -> dict[str, tuple[bool, str]]:
        raise NotImplementedError

    async def preflight(self) -> None:
        raise NotImplementedError

    async def selector_checks(self, active: set[tuple[str, str]]) -> dict[str, tuple[bool, str]]:
        from playwright.async_api import Error

        checks = {}
        browser = self.require_browser()
        for section, selectors in browser.pack.sections.items():
            for key, selector in selectors.items():
                name = f'[{section}].{key}'
                try:
                    count = await browser.page.locator(selector).count()
                except Error:
                    checks[name] = (False, 'Invalid selector or browser disconnected.')
                else:
                    if (section, key) in active and count != 1:
                        checks[name] = (False, f'Expected one match on the idle page; found {count}.')
                    else:
                        checks[name] = (True, f'{count} match(es).' if count else 'Absent in this state; verify when visible.')
        return checks
