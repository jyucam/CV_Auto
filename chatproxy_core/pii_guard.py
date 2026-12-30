import re
import unicodedata
from collections.abc import Iterable

from .errors import ProxyError

EMAIL = re.compile(r"(?<![\w@])[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+", re.I)
PROFILE_URL = re.compile(
    r"\b(?:https?://)?(?:[\w-]+\.)?(?:linkedin\.com/(?:in|pub)/|(?:github|gitlab|medium|x|twitter)\.com/)"
    r"[^\s<>\"')\]}]+", re.I,
)
PHONE = re.compile(r'(?<![\w.])(?:\+\d{1,3}[ .-]?)?(?:\(\d{2,5}\)|\d{2,5})[ .-]?\d{2,5}[ .-]?\d{3,5}(?![\w%]|\.\d)')
TOKEN_FIELDS = frozenset('NAME FIRST_NAME LAST_NAME EMAIL PHONE MOBILE ADDRESS POSTCODE LINKEDIN GITHUB WEBSITE '
                         'PORTFOLIO DATE_OF_BIRTH DOB LOCATION PROFILE_URL PRIVATE ORG'.split())
REDACTED = re.compile(r'\{\{(?:(?:' + '|'.join(sorted(TOKEN_FIELDS)) + r')(?:_\d+)*|ID_\d+)\}\}')


def phone_matches(text: str):
    for match in PHONE.finditer(text):
        value = match[0]
        digits = sum(c.isdecimal() for c in value)
        if (8 <= digits <= 15 and not re.fullmatch(r'\d{4}[.-]\d\d[.-]\d\d', value)
                and not (value.isdecimal() and re.match(r',\d{3}\b', text[match.end():]))):
            yield match


def literal_pattern(value: str) -> str:
    def needs_boundary(char: str) -> bool:
        # Chinese names can appear inside a sentence without spaces on either side.
        return char.isalnum() and not unicodedata.name(char, '').startswith('CJK ')

    return (r'(?<!\w)' if needs_boundary(value[0]) else '') + re.escape(value) + (
        r'(?!\w)' if needs_boundary(value[-1]) else '')


class PIIGuard:
    def __init__(self, deny_list: Iterable[str] = ()):
        values = [unicodedata.normalize('NFKC', value.strip()) for value in deny_list if value.strip()]
        self.patterns = [re.compile(literal_pattern(value), re.I) for value in values]

    def detects(self, text: str) -> bool:
        text = unicodedata.normalize('NFKC', text)
        # Placeholders are safe by construction, including when a real name equals a token label.
        text = REDACTED.sub(' ', text)
        return bool(EMAIL.search(text) or PROFILE_URL.search(text) or next(phone_matches(text), None)
                    or any(pattern.search(text) for pattern in self.patterns))

    def check(self, text: str):
        if self.detects(text):
            raise ProxyError('pii_detected')
