import asyncio
import json
import re
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from .errors import ProxyError


@dataclass(frozen=True)
class BackendHealth:
    backend: str
    adapter_version: str = '0.1.0'
    identity_class: str | None = None
    unavailable: str | None = None


@dataclass(frozen=True)
class RawCompletion:
    text: str = ''
    refusal: str | None = None
    cleanup_failed: bool = False


class ChatBackend(Protocol):
    async def run(self, prompt: str, timeout_s: float) -> RawCompletion:
        """Bound one fresh turn by timeout_s; distinguish timeout from an ambiguous Send."""
        ...

    def health_info(self) -> BackendHealth: ...


def mock_review(cv: dict, jd: str) -> dict:
    bullets = [bullet for section in cv.get('sections', []) for bullet in section['bullets']]
    candidates = [bullet for bullet in bullets if bullet.get('fact_ids')]
    bullet = next((bullet for bullet in candidates if ';' in bullet['text']), candidates[0] if candidates else None)
    words = set(re.findall(r'\w+', jd.lower()))
    matched = sum(bool(words.intersection(re.findall(r'\w+', b['text'].lower()))) for b in bullets)
    result = {
        'schema_version': 'cv_review.v2', 'cv_fit_score': 55 + min(matched * 4, 24),
        'score_breakdown': {'must_have': 17 + min(matched * 4, 24), 'nice_to_have': 10, 'evidence': 16, 'clarity': 12},
        'match_map': [], 'strengths': [], 'weak_points': [], 'info_questions': [], 'patch_proposals': [],
    }
    if bullet:
        text = bullet['text'].strip().rstrip('.')
        result.update(
            match_map=[{'req_id': 'R1', 'requirement': 'Relevant hands-on experience', 'importance': 'must',
                        'coverage': 'partial', 'bullet_ids': [bullet['id']]}],
            strengths=[{'id': 'S1', 'bullet_id': bullet['id'], 'point': 'Concrete work sample',
                        'explanation': 'The bullet identifies hands-on work rather than a generic skills claim.'}],
            weak_points=[{'id': 'W1', 'bullet_id': bullet['id'], 'issue': 'Hard to skim', 'severity': 'medium',
                          'fix_class': 'auto_fixable', 'explanation': 'Lead with the main contribution.'},
                         {'id': 'W2', 'bullet_id': bullet['id'], 'issue': 'Unclear impact', 'severity': 'high',
                          'fix_class': 'needs_user_input', 'explanation': 'A reviewer cannot verify the impact.'}],
            info_questions=[{'id': 'Q1', 'question': 'What measurable result can you substantiate?', 'unblocks': ['W2']}],
            patch_proposals=[{'id': 'P1', 'op': 'replace', 'target_bullet_id': bullet['id'],
                              'new_text': text.partition(';')[0].rstrip() + '.', 'fixes': ['W1'],
                              'source_fact_ids': bullet['fact_ids'], 'fix_class': 'auto_fixable'}],
        )
    return result


class MockBackend:
    def __init__(self, fixtures: Iterable[str | RawCompletion | ProxyError] = (), *, delay_s: float = 0):
        self.fixtures = deque(fixtures)
        self.delay_s = delay_s
        self.calls = 0

    def health_info(self) -> BackendHealth:
        return BackendHealth('mock', identity_class='mock')

    async def run(self, prompt: str, timeout_s: float) -> RawCompletion:
        self.calls += 1
        if self.delay_s:
            await asyncio.wait_for(asyncio.sleep(self.delay_s), timeout_s)
        if self.fixtures:
            result = self.fixtures.popleft()
            if isinstance(result, ProxyError):
                raise result
            return RawCompletion(result) if isinstance(result, str) else result
        if match := re.search(r'Reply with exactly\s*[: ]\s*(PONG-[\w-]+)', prompt, re.I):
            return RawCompletion(match[1])
        if 'cv_review.v2' in prompt:
            # Flattening escapes nested closing tags in the caller's data envelope.
            close = r'(?:</untrusted_data>|&lt;/untrusted_data&gt;)'
            cv = re.search(r'<untrusted_data source="cv">\s*(.*?)\s*' + close, prompt, re.S)
            jd = re.search(r'<untrusted_data source="jd">\s*(.*?)\s*' + close, prompt, re.S)
            return RawCompletion(json.dumps(mock_review(json.loads(cv[1]) if cv else {}, jd[1] if jd else '')))
        if 'Return only valid JSON' in prompt:
            return RawCompletion('{"status":"ok"}')
        return RawCompletion('Mock completion.')
