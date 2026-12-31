import argparse
import asyncio
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import uvicorn

from .backend import MockBackend
from .browser import CHANNELS, LiveBrowserBackend, PersistentBrowser, SelectorPack, profile_path
from .errors import ProxyError
from .queue import QueueConfig
from .security import load_token
from .server import create_proxy_app


async def _login(pack: SelectorPack, profile: Path, channel: str) -> int:
    browser = PersistentBrowser(pack, profile, channel=channel)
    try:
        page = await browser.start()
        print('Dedicated browser opened. Sign in and handle any prompts yourself, then press Enter here.', flush=True)
        # A daemon thread lets asyncio close Playwright on Ctrl+C even while input() is blocked.
        from threading import Thread

        loop, finished = asyncio.get_running_loop(), asyncio.Event()

        def read_enter():
            try:
                input()
            except EOFError:
                pass
            if not loop.is_closed():
                loop.call_soon_threadsafe(finished.set)

        Thread(target=read_enter, daemon=True).start()
        await finished.wait()
        pack.check_url(page.url)
        print('Closed on the configured origin. Run probe to verify sign-in and selectors.')
        return 0
    finally:
        await browser.close()


async def _probe(backend: LiveBrowserBackend) -> int:
    try:
        checks = await backend.probe()
        for name, (passed, detail) in checks.items():
            print(f'{"PASS" if passed else "FAIL"} {name}: {detail}')
        return int(not all(passed for passed, _ in checks.values()))
    finally:
        await backend.close()


def proxy_cli(backend_factory, *, service: str, model: str, port: int, live_config: QueueConfig,
              selectors_path, profile_name: str | Callable[[str], str], channel: str, probe_attachment: bool = False) -> int:
    parser = argparse.ArgumentParser(prog=service)
    commands = parser.add_subparsers(dest='command', required=True)
    for name, help_text in (('serve', 'Start the loopback text proxy.'), ('login', 'Open the dedicated browser for manual sign-in.'),
                            ('probe', 'Check the live profile and selector pack without sending a message.')):
        command = commands.add_parser(name, help=help_text)
        command.add_argument('--selectors', type=Path, help='Path to the local selector TOML file.')
        command.add_argument('--profile', type=Path, help='Dedicated browser profile directory.')
        command.add_argument('--channel', choices=CHANNELS, default=channel)
        if name == 'serve':
            command.add_argument('--mock', action='store_true', help='Serve deterministic offline completions.')
    args = parser.parse_args()
    selectors = selectors_path(args.selectors)

    if args.command != 'serve':
        try:
            if args.command == 'login':
                pack = SelectorPack.load(selectors, {}, origin_only=True)
                name = profile_name(args.channel) if callable(profile_name) else profile_name
                return asyncio.run(_login(pack, profile_path(name, args.profile), args.channel))
            options = {'require_attachment': True} if probe_attachment else {}
            backend = backend_factory(selectors=selectors, profile=args.profile, channel=args.channel, **options)
            return asyncio.run(_probe(backend))
        except (OSError, ValueError, ProxyError) as error:
            print(f'FAIL: {error}. See PROXY_SETUP_README.md.')
            return 1
        except KeyboardInterrupt:
            print('Browser closed.')
            return 130

    config = replace(live_config, gap_s=0, jitter_s=0) if args.mock else live_config
    deny_path = os.environ.get('CVAUTO_PII_DENY_LIST')
    deny_list = tuple(Path(deny_path).read_text(encoding='utf-8').splitlines()) if deny_path else ()
    backend = MockBackend() if args.mock else backend_factory(selectors=selectors, profile=args.profile, channel=args.channel)
    app = create_proxy_app(backend, model=model, port=port, token=load_token(service), config=config,
                           deny_list=deny_list, usage_db=None if args.mock else Path('state') / f'{service}.sqlite3')
    uvicorn.run(app, host='127.0.0.1', port=port, proxy_headers=False, access_log=False)
    return 0
