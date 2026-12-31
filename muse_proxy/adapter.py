import asyncio
import os
from pathlib import Path
from urllib.parse import urlsplit

from chatproxy_core.backend import RawCompletion
from chatproxy_core.browser import LiveBrowserBackend, has_visible, insert_prompt, profile_path
from chatproxy_core.errors import ProxyError

MODEL = 'muse-web'
CHANNEL = 'chrome'
PROFILE = 'muse'
REQUIRED = {
    'side_chat': ('new_chat', 'composer', 'send', 'working', 'assistant_message', 'delete'),
    'safety': ('sentinel_card', 'sign_in', 'account_checkpoint'),
}
AUTO_REQUIRED = REQUIRED | {'side_chat': (*REQUIRED['side_chat'], 'attach_pdf')}


def selector_path(override: str | Path | None = None) -> Path:
    return Path(override or os.environ.get('CVAUTO_MUSE_SELECTORS') or 'muse_proxy/selectors.toml')


def default_profile_name(channel: str) -> str:
    return PROFILE if channel == CHANNEL else f'{PROFILE}-{channel}'


class MuseSideChatBackend(LiveBrowserBackend):
    def __init__(self, *, selectors: str | Path | None = None, profile: str | Path | None = None,
                 channel: str = CHANNEL, headless: bool = False, allow_loopback_http: bool = False,
                 stable_s: float = 1.5, require_attachment: bool = False):
        super().__init__(model=MODEL, selectors=selector_path(selectors),
                         required=AUTO_REQUIRED if require_attachment else REQUIRED,
                         profile=profile_path(default_profile_name(channel), profile), channel=channel, headless=headless,
                         allow_loopback_http=allow_loopback_http, stable_s=stable_s)

    @property
    def chat(self) -> dict[str, str]:
        return self.require_browser().pack.sections['side_chat']

    async def check_safety(self) -> bool:
        browser = self.require_browser()
        page, safety = browser.page, browser.pack.sections['safety']
        browser.pack.check_url(page.url)
        for key, code in (('account_checkpoint', 'account_checkpoint'), ('sign_in', 'auth_required')):
            if await has_visible(page, safety[key]):
                raise ProxyError(code)
        browser.pack.check_url(page.url)
        return True

    async def sentinel_visible(self) -> bool:
        browser = self.require_browser()
        return await has_visible(browser.page, browser.pack.sections['safety']['sentinel_card'])

    async def preflight(self) -> None:
        browser = self.require_browser()
        async with browser.operation():
            await self.check_safety()
            if await self.sentinel_visible():
                raise ProxyError('policy_blocked', 'An existing Sentinel decision must be handled in Muse first.')
            if not await has_visible(browser.page, self.chat['new_chat']):
                raise ProxyError('bridge_unavailable', 'Muse New Side Chat control not found; see PROXY_SETUP_README.md.')

    def check_ref(self, ref: str) -> None:
        browser = self.require_browser()
        browser.pack.check_url(ref)
        parts = urlsplit(ref)
        # Only persist a stable chat path, never an authentication callback URL or its parameters.
        if parts.path in ('', '/') or parts.query or parts.fragment:
            raise ProxyError('bridge_unavailable', 'Muse must provide a stable Side Chat URL path without query or fragment.')

    async def _ready_chat(self, ref: str) -> None:
        page = self.require_browser().page
        self.check_ref(ref)
        await self.check_safety()
        await page.locator(self.chat['composer']).wait_for(state='visible')
        if page.url != ref or await page.locator(self.chat['send']).count() != 1:
            raise ProxyError('bridge_unavailable', 'Muse Side Chat URL or Send selector could not be verified.')
        if await self.sentinel_visible():
            raise ProxyError('policy_blocked', 'Handle the existing Sentinel decision in Muse before sending anything else.')
        if await has_visible(page, self.chat['working']):
            raise ProxyError('bridge_unavailable', 'This Side Chat is still working; inspect it in Muse before sending another packet.')

    async def open_side_chat(self) -> str:
        browser = self.require_browser()
        page = await browser.start()
        await self.preflight()
        prior = page.url
        await page.locator(self.chat['new_chat']).click()
        await page.wait_for_url(lambda url: url != prior, wait_until='domcontentloaded')
        ref = page.url
        await self._ready_chat(ref)
        return ref

    async def resume_side_chat(self, ref: str) -> None:
        browser = self.require_browser()
        self.check_ref(ref)
        await browser.start()
        await self.check_safety()
        if await self.sentinel_visible():
            raise ProxyError('policy_blocked', 'Handle the existing Sentinel decision in Muse before reopening a chat.')
        await browser.navigate(ref)
        await self._ready_chat(ref)

    async def probe(self) -> dict[str, tuple[bool, str]]:
        browser = self.browser
        try:
            browser = self.require_browser()
            async with browser.operation():
                await self.open_side_chat()
        except ProxyError as error:
            self.issue = error
        else:
            self.issue = None
        checks = {'origin, blockers and fresh Side Chat': (not self.issue, str(self.issue) if self.issue else 'Empty Side Chat opened.')}
        if browser and browser.page and not browser.page.is_closed():
            active = {('side_chat', key) for key in ('new_chat', 'composer', 'send', 'delete', 'attach_pdf')}
            checks.update(await self.selector_checks(active))
            if 'attach_pdf' in self.chat:
                from playwright.async_api import Error

                try:
                    inputs = await browser.page.locator(self.chat['attach_pdf']).evaluate_all(
                        '(els) => els.filter(el => el.matches("input[type=file]")).length')
                except Error:
                    inputs = 0
                checks['PDF file input'] = (inputs == 1, 'File input verified.' if inputs == 1 else 'Must target a Side Chat file input.')
        return checks

    async def _delete(self, ref: str) -> bool:
        browser = self.require_browser()
        try:
            async with asyncio.timeout(5), browser.operation():
                await self.check_safety()
                if browser.page.url != ref:
                    return False
                button = browser.page.locator(self.chat['delete'])
                card = browser.page.locator(browser.pack.sections['safety']['sentinel_card'])
                # Never treat an action in the approval card as a Delete control.
                if await button.and_(card.or_(card.locator('css=*'))).count():
                    return False
                await button.click()
                await browser.page.wait_for_url(lambda url: url != ref, wait_until='domcontentloaded')
                browser.pack.check_url(browser.page.url)
        except (ProxyError, TimeoutError):
            return False
        return True

    async def run(self, prompt: str, timeout_s: float) -> RawCompletion:
        browser = self.require_browser()
        page = capture = ref = None
        sentinel_seen = denied = False

        async def text_only() -> bool:
            nonlocal sentinel_seen, denied
            await self.check_safety()
            if await self.sentinel_visible():
                sentinel_seen = True
                safety = browser.pack.sections['safety']
                if deny := safety.get('sentinel_deny'):
                    control = page.locator(safety['sentinel_card']).get_by_role('button', name='Deny', exact=True)
                    await control.and_(page.locator(deny)).click(timeout=2_000)
                    denied = True
                raise ProxyError('policy_blocked')
            return True

        try:
            async with asyncio.timeout(timeout_s), browser.operation():
                ref = await self.open_side_chat()
                self.issue = None
                page = browser.page
                chat = self.chat
                baseline = await page.locator(chat['assistant_message']).count()
                await insert_prompt(browser, chat['composer'], prompt)
                await self.check_safety()
                async with browser.turn() as capture:
                    capture.watch(assistant=chat['assistant_message'], working=chat['working'], baseline=baseline,
                                  stable_s=self.stable_s, safety=text_only)
                    await capture.send(chat['send'])
                    text = await capture.waiter
        except (TimeoutError, ProxyError) as error:
            if sentinel_seen:
                await self._delete(ref)
                message = ('denied and aborted.' if denied else 'aborted without approval; check the Side Chat in Muse.')
                raise ProxyError('policy_blocked', f'Sentinel approval card triggered during text-only proxy call; {message}') from None
            if capture and capture.submitted and (isinstance(error, TimeoutError) or capture.lost
                                                  or error.code == 'bridge_unavailable'):
                raise ProxyError('outcome_unknown') from None
            if ref and (not capture or not capture.submitted):
                await self._delete(ref)
            if isinstance(error, TimeoutError):
                raise ProxyError('upstream_timeout') from None
            raise
        cleanup_failed = not await self._delete(ref)
        return browser.pack.transport.completion(text, cleanup_failed=cleanup_failed)
