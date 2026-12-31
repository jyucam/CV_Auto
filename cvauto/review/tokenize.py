import re
import unicodedata
from collections.abc import Set
from dataclasses import dataclass, field
from typing import Any

from chatproxy_core.pii_guard import EMAIL, PROFILE_URL, TOKEN_FIELDS, PIIGuard, literal_pattern, phone_matches
from cvauto.db.store import Row

TOKEN = re.compile(r'\{\{([^{}]*)\}\}')
ORG = re.compile(r'ORG_\d+')
DATE = re.compile(r'\b(?:((?:19|20)\d{2})[-/]\d\d?[-/]\d\d?|\d\d?[-/]\d\d?[-/]((?:19|20)\d{2}))\b')
CONTACT_KEYS = {'name', 'first_name', 'last_name', 'email', 'phone', 'mobile', 'address', 'postcode',
                'linkedin', 'github', 'website', 'portfolio', 'date_of_birth', 'dob', 'location'}
APPLICATION_PII = {
    'fullLegalName': 'name', 'legalFirstName': 'first_name', 'legalLastName': 'last_name', 'preferredName': 'name',
    'chineseFamilyName': 'last_name', 'chineseGivenName': 'first_name',
    'applicationEmail': 'email', 'personalEmail': 'email', 'ukPhone': 'phone', 'hkPhone': 'phone',
    'ukAddressLine1': 'address', 'ukAddressLine2': 'address', 'ukPostcode': 'postcode',
    'hkAddressLine1': 'address', 'hkAddressLine2': 'address',
    'linkedinUrl': 'linkedin', 'githubUrl': 'github', 'portfolioUrl': 'portfolio',
}


class UnsafeReviewText(ValueError):
    pass


@dataclass
class Redaction:
    tokens: dict[str, str]
    direct: set[str]
    ids: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_cv(cls, doc: dict, facts: list[Row], *, strict: bool = False,
                application_details: dict[str, str] | None = None):
        result = cls({}, set())
        for field, value in doc['contact'].items():
            if field.lower() != 'location':
                result.add(field, value, direct=True)
        for fact in facts:
            data = fact['data_json'] or {}
            if fact['pii'] == 'direct' or fact['kind'] == 'contact':
                if fact['pii'] == 'direct':
                    result.add(data.get('field', 'private'), fact['text'], direct=True)
                fields = data.get('fields', data)
                if 'field' in data:
                    result.add(data['field'], data.get('value', fact['text']), direct=True)
                else:
                    for key, value in fields.items():
                        if key in CONTACT_KEYS and key != 'location':
                            result.add(key, value, direct=True)
        details = application_details or {}
        for key, token in APPLICATION_PII.items():
            result.add(token, details.get(key), direct=True)
        if details.get('chineseFamilyName') and details.get('chineseGivenName'):
            result.add('name', details['chineseFamilyName'] + details['chineseGivenName'], direct=True)
        if strict:
            for data in [*(fact['data_json'] or {} for fact in facts), details]:
                for key in ('org', 'organization', 'employer', 'university', 'institution', 'issuer'):
                    index = 1 + sum(bool(ORG.fullmatch(token)) for token in result.tokens)
                    result.add(f'ORG_{index}', data.get(key), direct=True, organization=True)
        return result

    def add(self, field: str, value: Any, *, direct: bool = False, organization: bool = False) -> str:
        if not isinstance(value, str) or not value.strip():
            return ''
        value = value.strip()
        if direct:
            self.direct.add(value)
        for key, existing in self.tokens.items():
            if existing.casefold() == value.casefold():
                return '{{' + key + '}}'
        base = re.sub(r'[^A-Z0-9_]', '_', field.upper())
        if base not in TOKEN_FIELDS and not organization:
            base = 'PRIVATE'
        token, index = base, 2
        while token in self.tokens:
            token, index = f'{base}_{index}', index + 1
        self.tokens[token] = value
        return '{{' + token + '}}'

    def redact_text(self, text: str) -> str:
        text = unicodedata.normalize('NFKC', text)
        pairs = sorted(self.tokens.items(), key=lambda item: -len(item[1]))
        for key, value in pairs:
            # Split existing placeholders so redacting a literal name never rewrites a token.
            pattern = re.compile(r'\{\{[^{}]*\}\}|' + literal_pattern(unicodedata.normalize('NFKC', value)), re.I)
            text = pattern.sub(lambda m: m[0] if m[0].startswith('{{') else '{{' + key + '}}', text)
        text = EMAIL.sub(lambda m: self.add('email', m[0], direct=True), text)
        text = PROFILE_URL.sub(lambda m: self.add('profile_url', m[0], direct=True), text)
        for m in reversed(list(phone_matches(text))):
            text = text[:m.start()] + self.add('phone', m[0], direct=True) + text[m.end():]
        return DATE.sub(lambda m: m[1] or m[2], text)

    def redact_id(self, value: str) -> str:
        # An identifier is opaque. Replacing just a name segment would lose its original case.
        if not TOKEN.search(value) and self.redact_text(value) == value:
            return value
        for alias, original in self.ids.items():
            if original == value:
                return alias
        alias = '{{ID_' + str(len(self.ids) + 1) + '}}'
        self.ids[alias] = value
        return alias

    def redact_field(self, field: dict) -> dict:
        return {'id': self.redact_id(field['id']), 'text': self.redact_text(field['text']),
                'fact_ids': [self.redact_id(key) for key in field['fact_ids']]}

    def redact_cv(self, doc: dict) -> dict:
        return {'sections': [{'heading': self.redact_text(section['heading']),
                              'bullets': [self.redact_field(b) for b in section['bullets']]}
                             for section in doc['sections']]}

    def redact_cover_letter(self, doc: dict) -> dict:
        return {'paragraphs': [self.redact_field(p) | {'role': p['role']} for p in doc['paragraphs']]}

    def rehydrate_id(self, value: str) -> str:
        if value in self.ids:
            return self.ids[value]
        if TOKEN.search(value) or PIIGuard(self.direct).detects(value):
            raise UnsafeReviewText('Review returned a raw identifier or an unknown identifier alias.')
        return value

    def rehydrate(self, text: str, *, allowed_tokens: Set[str] | None = None) -> str:
        if PIIGuard(self.direct).detects(text):
            raise UnsafeReviewText('Review returned raw contact information.')

        def replace(match):
            key = match[1]
            if key not in self.tokens:
                raise UnsafeReviewText('Review returned an unknown placeholder.')
            if allowed_tokens is not None and (key not in allowed_tokens or not ORG.fullmatch(key)):
                raise UnsafeReviewText('Review returned a placeholder not allowed in this bullet.')
            return self.tokens[key]

        hydrated = TOKEN.sub(replace, text)
        if allowed_tokens is not None and hydrated != text:
            contacts = PIIGuard(value for key, value in self.tokens.items() if not ORG.fullmatch(key))
            if contacts.detects(hydrated):
                raise UnsafeReviewText('A review placeholder expanded to contact information.')
        return hydrated
