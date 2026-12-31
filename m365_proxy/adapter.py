import asyncio
import os
from pathlib import Path

from chatproxy_core.backend import RawCompletion
from chatproxy_core.browser import CHANNELS, LiveBrowserBackend, has_visible, insert_prompt, profile_path
from chatproxy_core.errors import ProxyError

MODEL = 'copilot-consumer-web'
CHANNEL = 'msedge'
PROFILE = 'copilot-personal'
REQUIRED = {
    'chat': ('composer', 'send', 'stop', 'assistant_message'),
    'identity': ('sign_in', 'account_checkpoint', 'work_identity', 'connected_data', 'personal_identity'),
}


def selector_path(override: str | Path | None = None) -> Path:
    return Path(override or os.environ.get('CVAUTO_M365_SELECTORS') or 'm365_proxy/selectors.toml')


def default_channel() -> str:
    channel = os.environ.get('CVAUTO_M365_CHANNEL', CHANNEL)
    if channel not in CHANNELS:
        raise ValueError(f'CVAUTO_M365_CHANNEL must be one of: {", ".join(CHANNELS)}.')
    return channel


def default_profile_name(channel: str) -> str:
    return PROFILE if channel == CHANNEL else f'{PROFILE}-{channel}'


class CopilotWebBackend(LiveBrowserBackend):
    def __init__(self, *, selectors: str | Path | None = None, profile: str | Path | None = None,
                 channel: str | None = None, headless: bool = False, allow_loopback_http: bool = False,
                 stable_s: float = 1.5):
        channel = channel or default_channel()
        super().__init__(model=MODEL, selectors=selector_path(selectors), required=REQUIRED,
                         profile=profile_path(default_profile_name(channel), profile), channel=channel, headless=headless,
                         allow_loopback_http=allow_loopback_http, stable_s=stable_s)
        self.identity_class = 'unverified'

    async def _identity(self, *, require_personal: bool = True) -> bool:
        browser = self.require_browser()
        page = browser.page
        identity = browser.pack.sections['identity']
        try:
            browser.pack.check_url(page.url)
            for key in ('work_identity', 'connected_data'):
                if await has_visible(page, identity[key]):
                    raise ProxyError('policy_blocked', f'Copilot shows {key.replace("_", " ")}; stop and review the account.')
            for key, code in (('account_checkpoint', 'account_checkpoint'), ('sign_in', 'auth_required')):
                if await has_visible(page, identity[key]):
                    raise ProxyError(code)
            browser.pack.check_url(page.url)
        except ProxyError as error:
            self.identity_class = 'work_blocked' if error.code == 'policy_blocked' else 'unverified'
            raise
        if require_personal and not await has_visible(page, identity['personal_identity']):
            self.identity_class = 'unverified'
            raise ProxyError('policy_blocked', 'The configured personal account indicator is not visible.')
        return True

    async def preflight(self) -> None:
        browser = self.require_browser()
        async with browser.operation():
            self.identity_class = 'unverified'
            await self._identity(require_personal=False)
            chat = browser.pack.sections['chat']
            await browser.page.locator(chat['composer']).wait_for(state='visible')
            if await browser.page.locator(chat['send']).count() != 1:
                raise ProxyError('bridge_unavailable', 'Copilot Send selector must match one control; see PROXY_SETUP_README.md.')
            await self._identity()
            self.identity_class = 'personal_msa'

    async def probe(self) -> dict[str, tuple[bool, str]]:
        await self.start()
        checks = {'origin, personal identity and blockers': (not self.issue, str(self.issue) if self.issue else 'Personal session verified.')}
        if self.browser and self.browser.page and not self.browser.page.is_closed():
            active = {('chat', key) for key in ('composer', 'send', 'new_chat')}
            checks.update(await self.selector_checks(active))
        return checks

    async def run(self, prompt: str, timeout_s: float) -> RawCompletion:
        browser = self.require_browser()
        capture = None
        try:
            async with asyncio.timeout(timeout_s), browser.operation():
                page = await browser.start()
                await self.preflight()
                self.issue = None
                chat = browser.pack.sections['chat']
                if new_chat := chat.get('new_chat'):
                    await page.locator(new_chat).click()
                else:
                    await browser.navigate(browser.pack.origin)
                await self.preflight()
                baseline = await page.locator(chat['assistant_message']).count()
                await insert_prompt(browser, chat['composer'], prompt)
                await self._identity()
                async with browser.turn() as capture:
                    capture.watch(assistant=chat['assistant_message'], working=chat['stop'], baseline=baseline,
                                  stable_s=self.stable_s, safety=self._identity)
                    await capture.send(chat['send'])
                    text = await capture.waiter
        except (TimeoutError, ProxyError) as error:
            if capture and capture.submitted and (isinstance(error, TimeoutError) or capture.lost
                                                  or error.code == 'bridge_unavailable'):
                self.identity_class = 'unverified'
                raise ProxyError('outcome_unknown') from None
            if isinstance(error, TimeoutError):
                raise ProxyError('upstream_timeout') from None
            if error.code in ('auth_required', 'account_checkpoint', 'bridge_unavailable'):
                self.identity_class = 'unverified'
            raise
        return browser.pack.transport.completion(text)
