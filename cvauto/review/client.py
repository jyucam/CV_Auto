import json
import os
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from chatproxy_core.backend import mock_review
from chatproxy_core.errors import CATALOG
from chatproxy_core.flatten import compact_schema
from chatproxy_core.security import load_token
from cvauto.db.store import DomainError
from cvauto.domain.profile import SKILL_ALIASES

from .prompt import SCHEMA, build_prompt, trim_text

PROVIDERS = ('mock', 'copilot-web', 'openai', 'azure-openai', 'ollama')
DEFAULT_URLS = {'copilot-web': 'http://127.0.0.1:8802/v1', 'openai': 'https://api.openai.com/v1',
                'azure-openai': '', 'ollama': 'http://127.0.0.1:11434/v1'}
DEFAULT_MODELS = {'mock': 'cvauto-review-mock', 'copilot-web': 'copilot-consumer-web', 'openai': 'gpt-4.1-mini',
                  'azure-openai': '', 'ollama': 'llama3.1'}
MAX_TOKENS = {'role_fit.v1': 900, 'archetype_assist.v1': 1200, 'prompt_edit.v1': 1400,
              'cl_prompt_edit.v1': 1400, 'cl_draft.v1': 1400,
              'cv_review.v2': 2200, 'cv_review.v1': 2200, 'cl_review.v1': 2200}


def schema_format(schema: dict) -> dict:
    return {'type': 'json_schema', 'json_schema': {'name': schema['title'].replace('.', '_'), 'schema': schema}}


def mock_edit(document: dict, jd: str, version: str) -> dict:
    letter = version.startswith('cl_')
    cv = {'sections': [{'heading': 'Cover letter', 'bullets': document['paragraphs']}]} if letter else document
    review = mock_review(cv, jd)
    proposals = review['patch_proposals']
    if letter:
        for patch in proposals:
            patch['target_paragraph_id'] = patch.pop('target_bullet_id')
    result = {'schema_version': version, 'summary': 'Mock: suggest a shorter lead sentence when evidence is available.',
              'patch_proposals': proposals, 'info_questions': []}
    if version == 'cl_review.v1':
        strengths, weaknesses = review['strengths'], review['weak_points']
        for point in strengths + weaknesses:
            point['paragraph_id'] = point.pop('bullet_id')
        result.update(cl_fit_score=review['cv_fit_score'], strengths=strengths, weak_points=weaknesses,
                      info_questions=review['info_questions'])
    return result


def allowed_keywords(words: list[str], prohibited: list[str]) -> list[str]:
    def normalize(word: str) -> str:
        return ' '.join(unicodedata.normalize('NFKC', word).casefold().split())

    terms = {normalize(skill) for skill in prohibited} - {''}
    if not terms:
        return words
    for canonical, aliases in SKILL_ALIASES.items():
        group = {canonical, *aliases}
        if terms & group:
            terms.update(group)
    pattern = re.compile(r'(?<![\w+#&])(?:' + '|'.join(map(re.escape, sorted(terms))) + r')(?![\w+#&])')
    return [word for word in words if not pattern.search(normalize(word))]


def mock_archetype_assist(advisory: dict) -> dict:
    label = trim_text(advisory['archetype']['label'], len, 150)
    skills = advisory['profile']['skills']
    keywords = allowed_keywords(skills['comfortable'], skills['do_not_list'])
    target = label if allowed_keywords([label], skills['do_not_list']) else 'relevant'
    return {'schema_version': 'archetype_assist.v1',
            'advice': 'Lead with a concrete example and describe what you contributed.',
            'suggested': {'positioning': None, 'target_direction': f'Focus on {target} roles.',
                          'tailoring_angles': 'Lead with the most relevant project or experience.',
                          'guardrails': None, 'keywords': [word for word in keywords if 1 <= len(word) <= 60][:30]},
            'questions': ['Which project best demonstrates your contribution?']}


@dataclass(frozen=True)
class ReviewClient:
    provider: str
    base_url: str
    model: str

    @classmethod
    def from_settings(cls, settings: dict[str, str]):
        provider = settings['review.provider']
        return cls(provider, settings['review.base_url'] or DEFAULT_URLS.get(provider, ''),
                   settings['review.model'] or DEFAULT_MODELS[provider])

    def validate_config(self):
        if self.provider == 'mock':
            return
        try:
            url = urlsplit(self.base_url)
            port = url.port
        except ValueError as error:
            raise DomainError('Invalid review provider base URL.', 422, 'provider_config') from error
        local = url.hostname in ('127.0.0.1', 'localhost')
        if (not self.model or not url.hostname or port == 0 or url.username is not None or url.query or url.fragment
                or (url.scheme != 'https' and not (local and url.scheme == 'http'))
                or (self.provider == 'copilot-web' and not local)):
            raise DomainError('Configure a model and a valid provider base URL (HTTPS or loopback HTTP).',
                              422, 'provider_config')

    async def complete(self, cv: dict, jd: str, *, messages: list[dict[str, str]] | None = None,
                       schema: dict = SCHEMA) -> str:
        if self.provider == 'mock':
            if schema['title'] == 'archetype_assist.v1':
                return json.dumps(mock_archetype_assist(cv))
            if schema['title'] == 'role_fit.v1':
                return json.dumps({'schema_version': 'role_fit.v1', 'l2_score': 80, 'apply_priority': 'maybe',
                                   'seniority_check': 'unclear', 'top_strengths': [], 'key_gaps': [], 'red_flags': [],
                                   'recommended_variant': 'general', 'cover_letter_recommended': False,
                                   'summary': 'Deterministic mock result; no external analysis was performed.'})
            if schema['title'] in ('prompt_edit.v1', 'cl_draft.v1', 'cl_review.v1', 'cl_prompt_edit.v1'):
                return json.dumps(mock_edit(cv, jd, schema['title']))
            return json.dumps(mock_review(cv, jd))
        self.validate_config()
        headers = {}
        if self.provider == 'copilot-web':
            headers['Authorization'] = f'Bearer {load_token("copilot-proxy")}'
        elif self.provider in ('openai', 'azure-openai'):
            env = 'OPENAI_API_KEY' if self.provider == 'openai' else 'AZURE_OPENAI_API_KEY'
            key = os.environ.get(env)
            if not key:
                raise DomainError(f'Set {env} before requesting a review.', 503, 'provider_config')
            headers = {'api-key': key} if self.provider == 'azure-openai' else {'Authorization': f'Bearer {key}'}
        request_messages = messages or build_prompt(cv, jd)
        if self.provider == 'ollama':
            response_format = {'type': 'json_object'}
            request_messages = [request_messages[0] | {'content': request_messages[0]['content'] + '\nSchema: '
                                                       + compact_schema(schema)}, *request_messages[1:]]
        else:
            response_format = schema_format(schema)
        payload = {'model': self.model, 'messages': request_messages, 'stream': False, 'response_format': response_format}
        if self.provider in ('openai', 'azure-openai'):
            payload['max_tokens'] = MAX_TOKENS.get(schema['title'], 2200)
        try:
            async with httpx.AsyncClient(timeout=180, trust_env=False) as client:
                response = await client.post(self.base_url.rstrip('/') + '/chat/completions', headers=headers, json=payload)
            response.raise_for_status()
        except httpx.TimeoutException as error:
            raise DomainError('The review provider timed out; no automatic retry was made.', 504, 'upstream_timeout') from error
        except httpx.HTTPStatusError as error:
            code = 'provider_error'
            if self.provider == 'copilot-web':
                try:
                    candidate = error.response.json()['error']['code']
                except (ValueError, KeyError, TypeError):
                    candidate = None
                if isinstance(candidate, str) and candidate in CATALOG:
                    code = candidate
            raise DomainError(f'Review provider returned HTTP {error.response.status_code}.',
                              error.response.status_code if code != 'provider_error' else 502, code) from error
        except httpx.RequestError as error:
            raise DomainError('Could not reach the configured review provider; no retry was made.', 503, 'bridge_unavailable') from error
        try:
            choice = response.json()['choices'][0]
            message = choice['message']
            if choice['finish_reason'] == 'content_filter' or message.get('refusal'):
                raise DomainError('The configured provider refused this review.', 502, 'review_refused')
            if not isinstance(message['content'], str):
                raise TypeError
            return message['content']
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
            raise DomainError('Provider did not return a chat completion.', 502, 'extraction_failed') from error
