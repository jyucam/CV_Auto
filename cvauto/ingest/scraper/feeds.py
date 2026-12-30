import re
import xml.etree.ElementTree as ET
from urllib.parse import urlencode, urlsplit

from cvauto.ingest.fetch_jd import html_to_text

from .base import (BoardConfig, FeedConfig, FetchRun, HNConfig, JsonFeedConfig, at, invalid_feed, items,
                   join_text, make_job, text)


def smartrecruiters(run: FetchRun, config: BoardConfig):
    slug = config.slug
    endpoint = f'https://api.smartrecruiters.com/v1/companies/{slug}/postings'
    offset = 0
    while offset < config.max_items:
        limit = min(50, config.max_items - offset)
        data, final_url = run.json(f'{endpoint}?limit={limit}&offset={offset}')
        page = list(items(at(data, 'content'), limit))
        for item in page:
            req_id = text(item.get('id'))
            yield make_job(company=at(item, 'company.name') or slug, title=item.get('name'),
                           url=item.get('postingUrl') or (f'https://jobs.smartrecruiters.com/{slug}/{req_id}' if req_id else ''),
                           base_url=final_url, location=join_text(*(at(item, f'location.{key}') for key in ('city', 'region', 'country')),
                                                                 'Remote' if at(item, 'location.remote') else ''),
                           description=item.get('description'), vendor='smartrecruiters', tenant=slug, req_id=req_id)
        offset += len(page)
        total = at(data, 'totalFound')
        if not page or (offset >= total if isinstance(total, int) else len(page) < limit):
            break


def workable(run: FetchRun, config: BoardConfig):
    slug = config.slug
    data, final_url = run.json(f'https://apply.workable.com/api/v1/widget/accounts/{slug}')
    for item in items(at(data, 'jobs'), config.max_items):
        code = text(item.get('shortcode'))
        location = item.get('location')
        if isinstance(location, dict):
            location = join_text(*(location.get(key) for key in ('city', 'region', 'country')))
        yield make_job(company=at(item, 'company.name') or at(data, 'name') or slug, title=item.get('title'),
                       url=item.get('url') or (f'https://apply.workable.com/{slug}/j/{code}/' if code else ''),
                       base_url=final_url, location=join_text(item.get('location_str') or location, 'Remote' if item.get('telecommuting') else ''),
                       description=item.get('description') or item.get('full_description'),
                       vendor='workable', tenant=slug, req_id=code)


_HN = 'https://hn.algolia.com/api/v1'
_HIRING = re.compile(r'^Ask HN: Who is hiring\?', re.I)
_ROLE = re.compile(r'\b(?:engineers?|developers?|designers?|interns?|scientists?|product|manager|analysts?|'
                   r'founding|full[ -]?stack|back[ -]?end|front[ -]?end|roles?|hiring)\b', re.I)


def hn_hiring(run: FetchRun, config: HNConfig):
    story_id = config.story_id
    if story_id is None:
        query = urlencode({'tags': 'story,author_whoishiring', 'query': 'Ask HN: Who is hiring?', 'hitsPerPage': 10})
        data, _ = run.json(f'{_HN}/search_by_date?{query}')
        story_id = next((item.get('objectID') for item in items(at(data, 'hits'), 10)
                         if _HIRING.match(text(item.get('title'))) and text(item.get('objectID')).isdigit()), None)
        if story_id is None:
            raise invalid_feed('No current Ask HN: Who is hiring? thread was found.')
    data, _ = run.json(f'{_HN}/items/{story_id}')
    for item in items(at(data, 'children'), config.max_items):
        raw = text(item.get('text'))
        clean = html_to_text(raw)
        header = clean.partition('\n')[0]
        parts = [part.strip() for part in header.split('|') if part.strip()]
        if len(parts) < 2 or not text(item.get('id')).isdigit():
            yield None
            continue
        company, *fields = parts
        role = next((field for field in fields if _ROLE.search(field)), None)
        if role is None:
            role = next((line for line in clean.splitlines()[1:] if len(line) <= 100 and _ROLE.search(line)), 'Open roles')
        location = ' | '.join(field for field in fields if field != role and not re.search(r'https?://|@', field))
        yield make_job(company=company, title=role, url=f"https://news.ycombinator.com/item?id={item['id']}",
                       base_url=_HN, location=location, description=raw)


def _xml_text(entry: ET.Element, *names: str) -> str:
    for name in names:
        for child in entry:
            if child.tag.rsplit('}', 1)[-1] == name and (value := ''.join(child.itertext()).strip()):
                return value
    return ''


def rss(run: FetchRun, config: FeedConfig):
    raw, final_url = run.fetch(config.url, 'application/rss+xml, application/atom+xml, application/xml, text/xml')
    markup = raw.replace(b'\0', b'').upper()  # Also check UTF-16/32 before handing bytes to Expat.
    if b'<!DOCTYPE' in markup or b'<!ENTITY' in markup:
        raise invalid_feed('XML feeds must not contain a DOCTYPE or ENTITY declaration.')
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError, LookupError) as error:
        raise invalid_feed('The source did not return valid XML.') from error
    if root.tag == 'rss':
        entries = root.iterfind('./channel/item')
    elif root.tag.rsplit('}', 1)[-1] == 'feed':
        entries = root.iterfind('./{*}entry')
    else:
        raise invalid_feed('Expected an RSS 2.0 or Atom feed.')
    for index, entry in enumerate(entries):
        if index >= config.max_items:
            break
        link = next((el.get('href') for el in entry.findall('{*}link')
                     if el.get('href') and el.get('rel', 'alternate') == 'alternate'), None) or _xml_text(entry, 'link')
        yield make_job(company=_xml_text(entry, 'company', 'employer', 'source', 'author', 'creator')
                               or urlsplit(final_url).hostname, title=_xml_text(entry, 'title'),
                       url=link, base_url=final_url, location=_xml_text(entry, 'location', 'region'),
                       description=_xml_text(entry, 'encoded', 'content', 'description', 'summary'),
                       deadline=_xml_text(entry, 'deadline', 'applicationDeadline'))


_JSON_FIELDS = {
    'title': ('title', 'position', 'name'),
    'company': ('company_name', 'companyName', 'company.name', 'company', 'employer'),
    'location': ('candidate_required_location', 'location', 'locationRestrictions', 'locations'),
    'url': ('url', 'applicationLink', 'application_url', 'job_url', 'apply_url', 'link'),
    'description': ('description', 'job_description', 'excerpt', 'summary'),
    'deadline_at': ('deadline_at', 'applicationDeadline', 'expiryDate', 'deadline'),
}


def json_feed(run: FetchRun, config: JsonFeedConfig):
    data, final_url = run.json(config.url)
    if config.items_path is not None:
        jobs = at(data, config.items_path)
    else:
        jobs = next((at(data, path) for path in ('jobs', 'data', 'items', 'postings') if isinstance(at(data, path), list)), data)
    for item in items(jobs, config.max_items):
        values = {}
        for name, paths in _JSON_FIELDS.items():
            for path in (config.fields[name],) if name in config.fields else paths:
                value = at(item, path)
                if isinstance(value, list) and name == 'location':
                    value = join_text(*value)
                if value := text(value):
                    values[name] = value
                    break
        yield make_job(company=values.get('company'), title=values.get('title'), url=values.get('url'), base_url=final_url,
                       location=values.get('location'), description=values.get('description'), deadline=values.get('deadline_at'))
