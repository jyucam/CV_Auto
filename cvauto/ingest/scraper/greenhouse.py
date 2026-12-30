from html import unescape

from .base import BoardConfig, FetchRun, at, items, make_job, text


def scrape(run: FetchRun, config: BoardConfig):
    slug = config.slug
    data, final_url = run.json(f'https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true')
    for item in items(at(data, 'jobs'), config.max_items):
        content = text(item.get('content'))
        if '&lt;' in content and '<' not in content:
            content = unescape(content)
        yield make_job(company=item.get('company_name') or slug, title=item.get('title'),
                       url=item.get('absolute_url'), base_url=final_url, location=at(item, 'location.name'),
                       description=content, vendor='greenhouse', tenant=slug, req_id=item.get('id'))
