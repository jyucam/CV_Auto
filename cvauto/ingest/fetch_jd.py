import ipaddress
import re
import socket
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from time import monotonic
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import httpx

from cvauto.db.store import DomainError, now
from cvauto.domain.deadline import expired

MAX_BYTES = 2 * 1024 * 1024
_DNS_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix='cvauto-dns')


class JDParser(HTMLParser):
    BLOCKS = set('p div section article main header footer li ul ol h1 h2 h3 h4 h5 br tr'.split())
    SKIP = set('script style nav noscript svg template footer head'.split())

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip: list[str] = []
        self.parts: list[str] = []
        self.title: list[str] = []
        self.in_title = False
        self.company = ''

    def handle_starttag(self, tag, attrs):
        if tag == 'meta':
            meta = dict(attrs)
            if meta.get('property') == 'og:site_name':
                self.company = (meta.get('content') or '').strip()
        if tag == 'title':
            self.in_title = True
        if tag in self.SKIP:
            self.skip.append(tag)
        if tag in self.BLOCKS and not self.skip:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag == 'title':
            self.in_title = False
        if self.skip and self.skip[-1] == tag:
            self.skip.pop()
        if tag in self.BLOCKS and not self.skip:
            self.parts.append('\n')

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if not self.skip:
            self.parts.append(data)

    def text(self) -> str:
        lines = (' '.join(line.split()) for line in ''.join(self.parts).splitlines())
        return '\n'.join(dict.fromkeys(line for line in lines if line))


def html_to_text(raw_html: str, *, max_chars: int = 20_000) -> str:
    parser = JDParser()
    parser.feed(raw_html)
    parser.close()
    return parser.text()[:max_chars].rstrip()


def _suffix(host: str, suffix: str) -> bool:
    return host == suffix or host.endswith('.' + suffix)


def detect_ats(url: str) -> tuple[str, str | None]:
    parsed = urlsplit(url)
    host, path = parsed.hostname or '', unquote(parsed.path).rstrip('/')
    query = {k.lower(): values[0] for k, values in parse_qs(parsed.query).items()}
    if any(_suffix(host, name) for name in ('myworkdayjobs.com', 'myworkdaysite.com')):
        match = re.search(r'_([A-Z0-9][A-Z0-9-]+)(?:/apply)?$', path, re.I)
        return 'workday', (match[1] if match else query.get('jobreqid'))
    if _suffix(host, 'greenhouse.io') or _suffix(host, 'greenhouse.com') or query.get('gh_jid'):
        match = re.search(r'/jobs/(\d+)', path)
        return 'greenhouse', (match[1] if match else query.get('gh_jid'))
    if _suffix(host, 'lever.co'):
        match = re.search(r'/([\da-f]{8}(?:-[\da-f]+){4})(?:/apply)?$', path, re.I)
        return 'lever', match[1] if match else None
    if _suffix(host, 'ashbyhq.com'):
        match = re.search(r'^/[^/]+/([^/]+)(?:/application)?$', path)
        return 'ashby', match[1] if host == 'jobs.ashbyhq.com' and match else None
    if _suffix(host, 'smartrecruiters.com'):
        match = re.search(r'^/[^/]+/([0-9]+)(?:-|/|$)', path)
        return 'smartrecruiters', match[1] if match else None
    if _suffix(host, 'workable.com'):
        match = re.search(r'/j/([\w-]+)(?:/apply)?$', path)
        return 'workable', match[1] if match else None
    if _suffix(host, 'taleo.net'):
        return 'taleo', query.get('job') or query.get('jobid') or query.get('reqid')
    if _suffix(host, 'icims.com'):
        match = re.search(r'/jobs/(\d+)', path)
        return 'icims', match[1] if match else query.get('job')
    return 'custom', query.get('gh_jid') or query.get('reqid')


def extract_ats_tenant(url: str, vendor: str | None = None) -> str:
    parsed = urlsplit(url)
    host = parsed.hostname or ''
    parts = unquote(parsed.path).strip('/').split('/')
    vendor = vendor or detect_ats(url)[0]
    slug = ''
    if vendor == 'greenhouse' and any(_suffix(host, domain) for domain in ('greenhouse.io', 'greenhouse.com')):
        if parts[:2] == ['v1', 'boards']:
            slug = parts[2] if len(parts) > 2 else ''
        elif parts[0] == 'embed':
            slug = parse_qs(parsed.query).get('for', [''])[0]
        elif parts[0] != 'jobs':
            slug = parts[0]
    elif vendor == 'lever' and _suffix(host, 'lever.co'):
        slug = parts[2] if parts[:2] == ['v0', 'postings'] and len(parts) > 2 else parts[0]
    elif vendor == 'ashby' and _suffix(host, 'ashbyhq.com'):
        slug = parts[2] if parts[:2] == ['posting-api', 'job-board'] and len(parts) > 2 else parts[0]
    elif vendor == 'workday':
        if _suffix(host, 'myworkdaysite.com') and parts[0] == 'recruiting' and len(parts) > 1:
            slug = parts[1]
        elif _suffix(host, 'myworkdayjobs.com') and host != 'myworkdayjobs.com':
            slug = host.split('.')[0]
    elif vendor == 'smartrecruiters' and _suffix(host, 'smartrecruiters.com'):
        slug = parts[2] if parts[:2] == ['v1', 'companies'] and len(parts) > 2 else parts[0]
    elif vendor == 'workable' and _suffix(host, 'workable.com'):
        if parts[:4] == ['api', 'v1', 'widget', 'accounts']:
            slug = parts[4] if len(parts) > 4 else ''
        elif parts[0] != 'j':
            slug = parts[0]
    return slug.casefold()


DEADLINE = re.compile(r'(?:application\s+deadline|closing\s+date|closing\s+on|applications\s+close|apply\s+by|deadline)'
                      r'\s*[:–-]?\s*(?:is\s+)?(\d{4}-\d{2}-\d{2}|\d{1,2} +[a-z]{3,9} +\d{4}|'
                      r'[a-z]{3,9} +\d{1,2},? +\d{4})', re.I)


def detect_deadline(text: str) -> tuple[str | None, str]:
    if match := DEADLINE.search(text):
        for fmt in ('%Y-%m-%d', '%d %B %Y', '%d %b %Y', '%B %d, %Y', '%b %d, %Y', '%B %d %Y', '%b %d %Y'):
            try:
                return datetime.strptime(match[1], fmt).date().isoformat(), 'fixed'
            except ValueError:
                continue
    if re.search(r'rolling (?:basis|deadline|applications)|until (?:the )?(?:position|role) is filled', text, re.I):
        return None, 'rolling'
    return None, 'unknown'


def _public_target(url: str, *, timeout: float) -> tuple[httpx.URL, dict, dict]:
    try:
        parsed = httpx.URL(url)
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        if parsed.scheme not in ('http', 'https') or not parsed.host or parsed.userinfo or port not in (80, 443):
            raise ValueError
        lookup = _DNS_POOL.submit(socket.getaddrinfo, parsed.raw_host.decode(), port, type=socket.SOCK_STREAM)
        try:
            addresses = [ipaddress.ip_address(item[4][0]) for item in lookup.result(timeout=timeout)]
        except TimeoutError as error:
            lookup.cancel()
            raise httpx.TimeoutException('DNS lookup timed out.') from error
    except (ValueError, OSError, httpx.InvalidURL) as error:
        raise DomainError('Enter a resolvable public HTTP(S) job URL.', 422, 'invalid_job_url') from error
    if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
        raise DomainError('Job URLs must resolve to public addresses.', 422, 'invalid_job_url')
    # Connect to the checked address without resolving again. Preserve HTTP routing and TLS identity.
    target = parsed.copy_with(host=str(min(addresses, key=lambda ip: ip.version)))
    return target, {'Host': parsed.netloc.decode()}, {'sni_hostname': parsed.raw_host.decode()}


_LOGIN_PATH = re.compile(r'/(?:log-?in|sign-?in|captcha)(?:[/.]|$)|/cdn-cgi/challenge-platform/', re.I)
_CHALLENGE_HTML = re.compile(
    rb'<title\b[^<>]*>\s*(?:just a moment|access denied|captcha|verify (?:you are|that you are) human|'
    rb'(?:log[ -]?in|sign[ -]?in)(?=\s*(?:<|[-|:])))|'
    rb'<input\b[^<>]*\btype\s*=\s*["\']?password\b|'
    rb'<(?:div|iframe|form)\b[^<>]*(?:\b(?:g-recaptcha|h-captcha|cf-turnstile)\b|/cdn-cgi/challenge-platform/)', re.I)


def fetch_public(url: str, *, max_bytes: int = MAX_BYTES, timeout: float = 12,
                 accept: str | None = None, _before_request: Callable[[str], None] | None = None) -> tuple[bytes, str, str]:
    """Fetch public content, returning its bytes, final URL, and Content-Type header."""
    deadline = monotonic() + timeout
    defaults = {'User-Agent': 'CV_Auto/0.1 (local job listing fetcher)', 'Accept-Encoding': 'identity'}
    if accept:
        defaults['Accept'] = accept
    try:
        with httpx.Client(trust_env=False, limits=httpx.Limits(max_keepalive_connections=0), headers=defaults) as client:
            for hop in range(7):
                if _before_request:
                    _before_request(url)
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise httpx.TimeoutException('Job listing fetch timed out.')
                target, headers, extensions = _public_target(url, timeout=remaining)
                if _LOGIN_PATH.search(urlsplit(url).path):
                    raise DomainError('The source requires sign-in or human verification.', 403, 'source_blocked')
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise httpx.TimeoutException('Job listing fetch timed out.')
                with client.stream('GET', target, headers=headers, extensions=extensions, timeout=remaining) as response:
                    if response.status_code == 429:
                        raise DomainError('The source is rate limiting requests. Try again later.', 429, 'source_rate_limited')
                    if response.status_code in (401, 403) or response.headers.get('cf-mitigated') == 'challenge':
                        raise DomainError('The source requires sign-in or human verification.', 403, 'source_blocked')
                    if response.is_redirect and (location := response.headers.get('location')) and hop < 6:
                        url = urljoin(url, location)
                        client.cookies.clear()
                        continue
                    if response.is_redirect:
                        raise DomainError('Job listing did not resolve within six redirects.', 502, 'jd_fetch_failed')
                    response.raise_for_status()
                    if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                        raise DomainError('The source ignored the uncompressed download request.', 502, 'jd_fetch_failed')
                    chunks = bytearray()
                    for chunk in response.iter_bytes():
                        if monotonic() >= deadline:
                            raise httpx.TimeoutException('Job listing fetch timed out.')
                        if len(chunks) + len(chunk) > max_bytes:
                            raise DomainError('Job listing exceeds the download size limit.', 502, 'jd_fetch_failed')
                        chunks.extend(chunk)
                    if monotonic() >= deadline:
                        raise httpx.TimeoutException('Job listing fetch timed out.')
                    content_type = response.headers.get('content-type', '')
                    if ('html' in content_type.lower() or chunks.lstrip().startswith(b'<')) and _CHALLENGE_HTML.search(chunks):
                        raise DomainError('The source requires sign-in or human verification.', 403, 'source_blocked')
                    return bytes(chunks), url, content_type
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
        raise DomainError('Could not fetch the job listing.', 502, 'jd_fetch_failed') from error


@dataclass(frozen=True)
class JD:
    ats_url: str
    ats_vendor: str
    ats_req_id: str | None
    title: str
    jd_text: str
    deadline_at: str | None
    deadline_kind: str
    company: str = ''


def fetch_jd(url: str) -> JD:
    raw, url, content_type = fetch_public(url)
    text = httpx.Response(200, content=raw, headers={'Content-Type': content_type}).text
    if 'text/html' in content_type.lower() or text.lstrip().startswith('<'):
        parser = JDParser()
        parser.feed(text)
        parser.close()
        clean, title, company = parser.text(), ' '.join(''.join(parser.title).split()), parser.company
    elif 'text/plain' in content_type.lower():
        clean, title, company = text.strip(), '', ''
    else:
        raise DomainError('Job URL did not return HTML or plain text.', 502, 'jd_fetch_failed')
    if not clean:
        raise DomainError('No job description was found. Paste the JD manually.', 422, 'jd_missing')
    deadline_at, deadline_kind = detect_deadline(clean)
    vendor, req_id = detect_ats(url)
    if slug := extract_ats_tenant(url, vendor):
        company = company or slug.replace('-', ' ').title()
    return JD(url, vendor, req_id, title, clean, deadline_at, deadline_kind, company or httpx.URL(url).host)


def check_deadline(role: dict) -> dict:
    date_value, kind = role['deadline_at'], role['deadline_kind']
    url = role['job_url'] or role['ats_url']
    if url:
        jd = fetch_jd(url)
        if jd.deadline_kind != 'unknown':
            date_value, kind = jd.deadline_at, jd.deadline_kind
    return {'deadline_at': date_value, 'deadline_kind': kind, 'deadline_checked_at': now(), 'expired': expired(date_value)}
