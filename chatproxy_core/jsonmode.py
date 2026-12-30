import json
import re
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from referencing.exceptions import Unresolvable

from .errors import ProxyError

CITATIONS = re.compile(r'\[\^\d+\^?\]|【\d+†[^】]*】')
SOURCES = re.compile(r'^\s*(?:\*\*)?Sources\s*:(?:\*\*)?.*\Z', re.I | re.M | re.S)
FENCES = re.compile(r'^\s*```(?:json)?[ \t]*$', re.I | re.M)


def strip_citations(text: str) -> str:
    return CITATIONS.sub('', SOURCES.sub('', text)).strip()


def _normalized(text: str) -> str:
    # Curly quotes delimit a string only outside a normal JSON string; keep prose inside it intact.
    chunks = re.findall(r'"(?:\\.|[^"\\])*"|“[^”]*”|[^"“]+|["“]', text, re.S)
    return ''.join('"' + chunk[1:-1].replace('"', '\\"') + '"' if chunk.startswith('“') and
                   chunk.endswith('”') else chunk for chunk in chunks).lstrip('\ufeff')


def _first_balanced(text: str) -> str:
    stack: list[str] = []
    start = None
    quoted = escaped = False
    for index, char in enumerate(text):
        if not stack:
            if char in '{[':
                start = index
                stack.append('}' if char == '{' else ']')
            continue
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '{[':
            stack.append('}' if char == '{' else ']')
        elif char in '}]':
            if char != stack.pop():
                return ''
            if not stack:
                return text[start:index + 1]
    return ''


def _reject_constant(value: str):
    raise ValueError(f'Not a JSON constant: {value}')


def extract_json(text: str, *, schema: dict | None = None, object_only: bool = False) -> Any:
    candidate = _first_balanced(_normalized(FENCES.sub('', strip_citations(text))))
    # Match whole strings first so a comma inside a string can never be repaired.
    candidate = re.sub(r'"(?:\\.|[^"\\])*"|,\s*(?=[}\]])',
                       lambda m: m[0] if m[0].startswith('"') else '', candidate, flags=re.S)
    try:
        result = json.loads(candidate, parse_constant=_reject_constant)
        if object_only and not isinstance(result, dict):
            raise ValueError('Expected an object.')
        if schema is not None:
            Draft202012Validator(schema).validate(result)
        return result
    except (ValueError, ValidationError, Unresolvable, RecursionError) as error:
        raise ProxyError('invalid_json_output') from error
