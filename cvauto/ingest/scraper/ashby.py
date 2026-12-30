from .base import BoardConfig, FetchRun, at, items, make_job


def scrape(run: FetchRun, config: BoardConfig):
    slug = config.slug
    data, final_url = run.json(f'https://api.ashbyhq.com/posting-api/job-board/{slug}')
    for item in items(at(data, 'jobs'), config.max_items):
        if item.get('isListed') is False:
            yield None
            continue
        yield make_job(company=at(data, 'organization.name') or slug, title=item.get('title'),
                       url=item.get('jobUrl') or item.get('applyUrl'), base_url=final_url,
                       location=item.get('location'), description=item.get('descriptionHtml') or item.get('descriptionPlain'),
                       vendor='ashby', tenant=slug, req_id=item.get('id'))
