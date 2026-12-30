import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cvauto.api.app import create_app


def test_root_serves_real_vite_build(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    dist = root / 'web' / 'dist'
    index = dist / 'index.html'
    if not index.is_file():
        pytest.skip('Run scripts/npm.ps1 --prefix web run build to exercise the production SPA.')

    monkeypatch.chdir(root)
    app = create_app(tmp_path / 'frontend.db', token='frontend-test-token')
    with TestClient(app, base_url='http://127.0.0.1:8800', client=('127.0.0.1', 40000)) as client:
        response = client.get('/')
        assert response.status_code == 200
        assert response.headers['content-type'].startswith('text/html')
        assert response.content == index.read_bytes()
        assets = re.findall(r'(?:src|href)="(/assets/[^"\s]+\.(?:js|css))"', response.text)
        assert {Path(asset).suffix for asset in assets} == {'.js', '.css'}
        for asset in assets:
            served = client.get(asset)
            assert served.status_code == 200
            assert served.content == (dist / asset.removeprefix('/')).read_bytes()
