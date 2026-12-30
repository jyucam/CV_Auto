import os
import secrets
import subprocess
from tempfile import NamedTemporaryFile
from pathlib import Path

from starlette.types import ASGIApp, Receive, Scope, Send

from .errors import ProxyError


def local_request(scope: Scope, port: int, *, allow_bare_host: bool = False) -> bool:
    client = scope.get('client')
    hosts = [value.lower() for name, value in scope['headers'] if name == b'host']
    allowed = {f'{host}:{port}'.encode() for host in ('127.0.0.1', 'localhost')}
    if allow_bare_host:
        allowed.update((b'localhost', b'127.0.0.1'))
    return client is not None and client[0] == '127.0.0.1' and len(hosts) == 1 and hosts[0] in allowed


def valid_bearer(headers: list[tuple[bytes, bytes]], token: str) -> bool:
    values = [value for key, value in headers if key == b'authorization']
    if len(values) != 1:
        return False
    scheme, _, supplied = values[0].partition(b' ')
    return scheme.lower() == b'bearer' and secrets.compare_digest(supplied, token.encode())


class ProxySecurity:
    def __init__(self, app: ASGIApp, *, port: int, token: str):
        if not token:
            raise ValueError('A nonempty bearer token is required.')
        self.app, self.port, self.token = app, port, token

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        if not local_request(scope, self.port) or any(k == b'origin' for k, _ in scope['headers']):
            await ProxyError('forbidden_origin').response()(scope, receive, send)
        elif scope['path'] != '/health' and not valid_bearer(scope['headers'], self.token):
            await ProxyError('invalid_api_key').response()(scope, receive, send)
        else:
            await self.app(scope, receive, send)


def load_token(service: str) -> str:
    if override := os.environ.get('CVAUTO_PROXY_TOKEN'):
        return override
    base = Path(os.environ.get('LOCALAPPDATA', Path.home() / '.local' / 'share'))
    directory = base / 'CV_Auto' / service
    path = directory / 'token'
    if not path.exists():
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == 'nt':
            identity = subprocess.check_output(['whoami'], text=True).strip()
            subprocess.run(['icacls', str(directory), '/inheritance:r', '/grant:r',
                            f'{identity}:(OI)(CI)F'], check=True, capture_output=True)
        with NamedTemporaryFile(dir=directory, delete_on_close=False, mode='w', encoding='ascii') as file:
            file.write(secrets.token_urlsafe(32) + '\n')
            file.close()
            try:
                os.link(file.name, path)
            except FileExistsError:
                pass  # Another process published a complete token first.
    token = path.read_text(encoding='ascii').strip()
    if not token:
        raise ValueError(f'Token file is empty: {path}')
    return token
