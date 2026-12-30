from .base import BoardConfig, FetchRun, at, items, join_text, make_job


def scrape(run: FetchRun, config: BoardConfig):
    slug = config.slug
    data, final_url = run.json(f'https://api.lever.co/v0/postings/{slug}?mode=json')
    for item in items(data, config.max_items):
        groups = item.get('lists')
        details = [join_text(at(group, 'text'), at(group, 'content'), sep='\n')
                   for group in groups] if isinstance(groups, list) else []
        yield make_job(company=item.get('company') or slug, title=item.get('text'),
                       url=item.get('hostedUrl') or item.get('applyUrl'), base_url=final_url,
                       location=at(item, 'categories.location'), vendor='lever', tenant=slug, req_id=item.get('id'),
                       description=join_text(item.get('description') or item.get('descriptionPlain'), *details,
                                             item.get('additional') or item.get('additionalPlain'), sep='\n'))
