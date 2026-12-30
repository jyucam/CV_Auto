from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cvauto.api.app import create_app


@pytest.fixture
def cv_doc():
    return {'contact': {'name': 'Alex Morgan', 'email': 'alex.morgan@example.com', 'phone': '+44 7700 900123'},
            'sections': [{'heading': 'Experience', 'bullets': [
                {'id': 'work.parser', 'text': ('Built a Python parser; documented edge cases and put together a reproducible checklist '
                                        'for testing malformed time series records across multiple environments.'), 'fact_ids': ['work.parser']},
            ]}]}


@pytest.fixture
def api(tmp_path: Path):
    app = create_app(tmp_path / 'cv.db', token='api-test-token', web_dist=tmp_path / 'dist')
    with TestClient(app, base_url='http://127.0.0.1:8800', client=('127.0.0.1', 40000),
                    headers={'Authorization': 'Bearer api-test-token'}) as client:
        yield client


@pytest.fixture
def add_profile(api, cv_doc):
    for fact in (
        {'id': 'contact', 'kind': 'contact', 'text': 'Alex Morgan', 'pii': 'direct', 'data_json': cv_doc['contact']},
        {'id': 'work.parser', 'kind': 'experience', 'text': cv_doc['sections'][0]['bullets'][0]['text'],
         'data_json': {'org': 'Northbridge Analytics'}, 'tags': ['python', 'parser']},
        {'id': 'elig.uk', 'kind': 'eligibility', 'text': 'Eligible to work in the UK.',
         'data_json': {'right_to_work_uk': 'Yes'}},
    ):
        response = api.post('/api/profile/facts', json=fact)
        assert response.status_code == 201, response.text
