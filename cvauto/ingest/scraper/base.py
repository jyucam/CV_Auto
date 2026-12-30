import hashlib
import ipaddress
import json
import re
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from threading import Lock
from time import monotonic, sleep
from typing import Annotated
from urllib.parse import SplitResult, parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from pydantic import Field, PositiveInt, ValidationError, field_validator

from cvauto.db.store import DomainError
from cvauto.domain.models import Input, Region, SourceKind
from cvauto.ingest.fetch_jd import MAX_BYTES, detect_deadline, html_to_text

MAX_ITEMS = 200
MAX_REQUESTS = 12
RUN_TIMEOUT = 45
HOST_INTERVAL = 0.5
Fetcher = Callable[..., tuple[bytes, str, str]]


class SourceConfig(Input):
    include_keywords: list[str] = Field(default_factory=list, max_length=30)
    exclude_keywords: list[str] = Field(default_factory=list, max_length=30)
    locations: list[str] = Field(default_factory=list, max_length=30)
    max_items: int = Field(default=100, ge=1, le=MAX_ITEMS)


class BoardConfig(SourceConfig):
    slug: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$')


class HNConfig(SourceConfig):
    story_id: PositiveInt | None = None


class FeedConfig(SourceConfig):
    url: str = Field(max_length=2048)

    @field_validator('url')
    @classmethod
    def public_https(cls, value: str) -> str:
        if not (parts := web_url(value)) or parts.scheme != 'https' or parts.port not in (None, 443):
            raise ValueError('Use a public HTTPS feed URL.')
        return value


class JsonFeedConfig(FeedConfig):
    items_path: str | None = Field(default=None, max_length=160)
    fields: dict[str, Annotated[str, Field(min_length=1, max_length=160)]] = Field(default_factory=dict)

    @field_validator('fields')
    @classmethod
    def known_fields(cls, value: dict[str, str]) -> dict[str, str]:
        if value.keys() - {'title', 'company', 'location', 'url', 'description', 'deadline_at'}:
            raise ValueError('Map only title, company, location, url, description, and deadline_at.')
        return value


def validate_config(kind: SourceKind, config: dict) -> SourceConfig:
    model = {'hn_hiring': HNConfig, 'rss': FeedConfig, 'json_feed': JsonFeedConfig}.get(kind, BoardConfig)
    try:
        return model.model_validate(config)
    except ValidationError as error:
        detail = '; '.join(f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors())
        raise DomainError(detail, 422, 'invalid_source_config') from error


def web_url(url: str) -> SplitResult | None:
    """Check URL structure; fetch_public checks DNS again at the point of use."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or '').rstrip('.')
        if parts.scheme not in ('https', 'http') or parts.username is not None or parts.port == 0 or not host:
            return None
        if '%' in host or any(char.isspace() for char in parts.netloc) or '\\' in parts.netloc:
            return None
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            if '.' not in host or host.endswith(('.localhost', '.local')) or host.replace('.', '').isdigit():
                return None
        else:
            if not ip.is_global or ip.is_multicast:
                return None
        return parts
    except ValueError:
        return None


def canonical_url_hash(url: str | None) -> str | None:
    if not url or not (parts := web_url(url)):
        return None
    query = sorted((key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                   if not key.lower().startswith('utm_') and key.lower() not in {'gh_src', 'fbclid', 'gclid', 'lever-source'})
    host = parts.hostname.rstrip('.')
    host = f'[{host}]' if ':' in host else host
    if parts.port and parts.port != (443 if parts.scheme == 'https' else 80):
        host += f':{parts.port}'
    canonical = urlunsplit((parts.scheme, host, parts.path.rstrip('/') or '/', urlencode(query), ''))
    return hashlib.sha256(canonical.encode()).hexdigest()


def make_dedup_key(company: str, title: str, location: str | None) -> str:
    parts = [re.sub(r'[\W_]+', ' ', unicodedata.normalize('NFKC', part).casefold()).strip()
             for part in (company, title, location or '')]
    return hashlib.sha256('\0'.join(parts).encode()).hexdigest()


_UK = re.compile(r'\b(?:uk|gb|gbr|united kingdom|great britain|england|scotland|wales|northern ireland|london|'
                 r'edinburgh|glasgow|belfast|cardiff|manchester|bristol|birmingham|oxford)\b', re.I)
_HK = re.compile(r'\b(?:hk|hksar|hong[ -]?kong|kowloon|new territories)\b|香港', re.I)


def infer_region(location: str, hint: Region | None = None) -> Region:
    uk, hk = bool(_UK.search(location)), bool(_HK.search(location))
    if uk != hk:
        return 'UK' if uk else 'HK'
    return hint or 'OTHER'


def text(value: object) -> str:
    if isinstance(value, str):
        return value.encode('utf-8', errors='replace').decode('utf-8').strip()
    return str(value) if type(value) is int else ''


def join_text(*values: object, sep: str = ', ') -> str:
    return sep.join(dict.fromkeys(item for value in values if (item := text(value))))


@dataclass(frozen=True)
class ScrapedJob:
    company: str
    title: str
    url: str
    location: str = ''
    description: str = ''
    ats_vendor: str | None = None
    ats_tenant: str = ''
    ats_req_id: str | None = None
    deadline_at: str | None = None
    deadline_kind: str = 'unknown'


def make_job(*, company: object, title: object, url: object, base_url: str, location: object = '',
             description: object = '', deadline: object = '', vendor: str | None = None, tenant: str = '',
             req_id: object = '') -> ScrapedJob:
    try:
        link = urljoin(base_url, link) if (link := text(url)) else ''
    except ValueError:
        link = ''  # Malformed listing links are counted as skips.
    clean = html_to_text(text(description))
    # Try the feed's explicit deadline first, then look for a deadline in the description.
    date_value, kind = detect_deadline(f'Deadline: {text(deadline)}')
    if kind == 'unknown':
        date_value, kind = detect_deadline(clean)
    return ScrapedJob(html_to_text(text(company), max_chars=250), html_to_text(text(title), max_chars=250),
                      link, html_to_text(text(location), max_chars=500), clean, vendor, tenant.casefold(),
                      text(req_id) or None, date_value, kind)


def matches(job: ScrapedJob, config: SourceConfig) -> bool:
    if not job.title or not job.company or not web_url(job.url):
        return False
    haystack = f'{job.company}\n{job.title}\n{job.location}\n{job.description}'.casefold()
    include = [term.casefold() for term in config.include_keywords if term]
    locations = [term.casefold() for term in config.locations if term]
    return ((not include or any(term in haystack for term in include))
            and not any(term.casefold() in haystack for term in config.exclude_keywords if term)
            and (not locations or any(term in job.location.casefold() for term in locations)))


class HostRateLimiter:
    def __init__(self):
        self.lock = Lock()
        self.next_request: dict[str, float] = {}

    def wait(self, host: str, deadline: float):
        with self.lock:
            current = monotonic()
            start = max(current, self.next_request.get(host, current))
            if start >= deadline:
                raise budget_exceeded()
            self.next_request[host] = start + HOST_INTERVAL
        if start > current:
            sleep(start - current)


_RATE_LIMITER = HostRateLimiter()


def budget_exceeded() -> DomainError:
    return DomainError('The source exceeded its request or time budget.', 502, 'source_budget_exceeded')


class FetchRun:
    def __init__(self, fetcher: Fetcher, *, guarded: bool):
        self.fetcher = fetcher
        self.guarded = guarded
        self.deadline = monotonic() + RUN_TIMEOUT
        self.requests = 0

    def before_request(self, url: str):
        if self.requests >= MAX_REQUESTS or monotonic() >= self.deadline:
            raise budget_exceeded()
        self.requests += 1
        _RATE_LIMITER.wait((urlsplit(url).hostname or '').rstrip('.'), self.deadline)

    def fetch(self, url: str, accept: str) -> tuple[bytes, str]:
        options = {'_before_request': self.before_request} if self.guarded else {}
        if not self.guarded:
            self.before_request(url)
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise budget_exceeded()
        raw, final_url, _ = self.fetcher(url, max_bytes=MAX_BYTES, timeout=min(12, remaining), accept=accept, **options)
        if monotonic() >= self.deadline:
            raise budget_exceeded()
        return raw, final_url

    def json(self, url: str) -> tuple[object, str]:
        raw, final_url = self.fetch(url, 'application/json')
        try:
            return json.loads(raw), final_url
        except (ValueError, RecursionError) as error:
            raise invalid_feed('The source did not return valid JSON.') from error


def invalid_feed(detail: str = 'The source did not return a list of jobs.') -> DomainError:
    return DomainError(detail, 502, 'invalid_source_feed')


def items(data: object, limit: int) -> Iterator[dict]:
    if not isinstance(data, list):
        raise invalid_feed()
    return (entry if isinstance(entry, dict) else {} for entry in data[:limit])


def at(data: object, path: str):
    for key in path.split('.') if path else ():
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data
