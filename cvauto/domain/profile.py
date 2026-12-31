import re
from collections.abc import Iterator
from typing import Any

from cvauto.db.store import DomainError, Repository, Row, now
from cvauto.domain.models import VARIANT_PATTERN, ApplicationDetails


SKILL_ALIASES = {
    'typescript': ('ts',), 'javascript': ('js',), 'c++': ('cpp',), 'c#': ('csharp',),
    'kubernetes': ('k8s',), 'postgresql': ('postgres',), 'python': ('py',), 'go': ('golang',),
    'pytorch': ('torch',), 'react': ('react.js', 'reactjs'), 'node.js': ('nodejs',),
    'aws': ('amazon web services',), 'excel': ('ms excel', 'microsoft excel'),
    'valuation': ('valuations',), 'statistics': ('statistical modelling', 'statistical modeling'),
    'machine learning': ('ml',), 'natural language processing': ('nlp',),
    **dict.fromkeys('sql docker rust java tensorflow azure gcp git linux terraform spark pandas numpy'
                    ' matlab vba bloomberg kdb dcf lbo accounting'.split(), ()),
}

_TAG_TERMS = (
    'python c++ sql typescript javascript react java rust r matlab excel vba kdb bloomberg git linux docker '
    'aws pytorch ml nlp quant statistics probability pricing trading markets risk portfolio derivatives '
    'valuation m&a accounting finance ib banking swe software api backend frontend systems data analytics '
    'research consulting mathematics computing leadership intern internship'
).split()
_TRACK_TERMS = {
    'quant': 'pricing trading stochastic backtest derivatives statistics probability',
    'swe': 'typescript react api backend frontend systems dashboard tests',
    'ib': 'valuation m&a dcf lbo cash-flow accounting comparable',
    'data': 'pipeline sql etl analytics dashboard',
}
_TAG_FIELDS = ('role', 'title', 'org', 'degree', 'context', 'category', 'name', 'bullets', 'description')


def fact_fields(fact: Row) -> dict:
    data = fact['data_json'] or {}
    if 'field' in data:
        return {data['field']: data.get('value', fact['text'])}
    return data.get('fields', data)


def ordered_facts(facts: list[Row], kind: str) -> list[Row]:
    def priority(fact: Row) -> tuple[bool, bool, str]:
        named_contact = kind == 'contact' and bool(fact_fields(fact).keys() & {'name', 'first_name', 'last_name'})
        return (fact['id'] == f'profile.{kind}', named_contact, fact['id'])

    return sorted((fact for fact in facts if fact['kind'] == kind), key=priority)


def skill_name(fact: Row) -> str:
    name = (fact['data_json'] or {}).get('name')
    return name if isinstance(name, str) and name.strip() else fact['text']


def bullet_lines(value: Any) -> list[str]:
    if isinstance(value, str):
        value = value.splitlines()
    return [line.strip() for line in value if isinstance(line, str) and line.strip()] if isinstance(value, list) else []


def variant_bullet_lines(data: dict) -> Iterator[str]:
    if isinstance(variants := data.get('variant_bullets'), dict):
        for bullets in variants.values():
            yield from bullet_lines(bullets)


def clean_fact_data(data: dict | None) -> dict | None:
    if data is None or 'variant_bullets' not in data:
        return data
    variants = data['variant_bullets']
    if not isinstance(variants, dict) or any(
        not isinstance(slug, str) or not re.fullmatch(VARIANT_PATTERN, slug)
        or not (isinstance(bullets, str) or isinstance(bullets, list) and all(isinstance(b, str) for b in bullets))
        for slug, bullets in variants.items()
    ):
        raise DomainError('Use archetype slugs and lists of bullet text or newline-separated text.',
                          422, 'invalid_variant_bullets')
    cleaned = {slug: lines for slug, bullets in variants.items() if (lines := bullet_lines(bullets))}
    data = data.copy()
    if cleaned:
        data['variant_bullets'] = cleaned
    else:
        del data['variant_bullets']
    return data


def infer_tags(kind: str, text: str, data_json: dict | None, known_skills: list[str] | None = None) -> list[str]:
    if kind in ('contact', 'eligibility'):
        return []

    def normalize(value: str) -> str:
        return ' '.join(value.casefold().split())

    data = data_json or {}
    fields = [text, *(data.get(key) for key in _TAG_FIELDS), *variant_bullet_lines(data)]
    if isinstance(data.get('bullets'), list):
        fields.extend(data['bullets'])
    # Keep field boundaries so multiword terms can't match across two fields.
    entry = '\n'.join(normalize(value) for value in fields if isinstance(value, str))

    def mentioned(term: str) -> bool:
        return bool(re.search(rf'(?<![\w+#&]){re.escape(term)}(?![\w+#&])', entry))

    tags = []
    if kind == 'skill':
        name = normalize(skill_name({'text': text, 'data_json': data}))
        if 0 < len(name) <= 48:
            tags.append(name)
    tags.extend(track for track, terms in _TRACK_TERMS.items() if any(mentioned(term) for term in terms.split()))
    if kind == 'skill' and isinstance(category := data.get('category'), str):
        tags.extend(re.findall(r'\w+(?:\+\+|#)?', normalize(category)))
    tags.extend(name for skill in known_skills or [] if (name := normalize(skill)) and mentioned(name))
    tags.extend(term for term in _TAG_TERMS if mentioned(term))
    return list(dict.fromkeys(tags))[:8]


def normalize_application_details(raw: dict[str, Any] | None) -> dict[str, str]:
    raw = raw or {}
    details = {key: str(value).strip() if value is not None else ''
               for key, value in raw.items() if key in ApplicationDetails.model_fields}
    if not details.get('ukImmigrationStatus') and str(raw.get('britishCitizen')).strip().casefold() == 'yes':
        details['ukImmigrationStatus'] = 'British citizen'
    first, last = details.get('legalFirstName', ''), details.get('legalLastName', '')
    full = details.get('fullLegalName', '')
    if full and not (first or last):
        first, *rest = full.split(maxsplit=1)
        details.update(legalFirstName=first, legalLastName=''.join(rest))
    elif not full and (first or last):
        details['fullLegalName'] = ' '.join(filter(None, (first, last)))
    return details


def load_application_details(repo: Repository) -> dict[str, str]:
    return normalize_application_details(repo.profile_section('application_details'))


def _synced_fields(details: dict[str, str]) -> tuple[dict, dict]:
    def value(key: str) -> str:
        return details.get(key, '')

    def location(*keys: str) -> str:
        return ', '.join(dict.fromkeys(value(key) for key in keys if value(key)))

    uk_location = location('ukCity', 'ukCountry')
    hk_location = location('hkDistrict', 'hkRegion', 'hkCountry')
    if value('correspondencePreference') == 'HK':
        city, phone = hk_location or uk_location, value('hkPhone') or value('ukPhone')
    else:
        city, phone = uk_location or hk_location, value('ukPhone') or value('hkPhone')
    graduation = value('expectedGraduation')
    year = re.search(r'\b(?:19|20)\d{2}\b', graduation)
    first, last = value('legalFirstName'), value('legalLastName')
    name = value('preferredName') or value('fullLegalName') or ' '.join(filter(None, (first, last)))
    degree = ' '.join(filter(None, (value('degreeType'), value('course'))))
    return (
        {'name': name, 'first_name': first, 'last_name': last, 'email': value('applicationEmail'),
         'phone': phone, 'location': city,
         'linkedin': value('linkedinUrl'), 'github': value('githubUrl'), 'website': value('portfolioUrl')},
        {'right_to_work_uk': value('rightToWorkUk'), 'right_to_work_hk': value('rightToWorkHk'),
         'sponsorship_uk': value('sponsorshipUk'), 'sponsorship_hk': value('sponsorshipHk'),
         'university': value('university'), 'degree': degree, 'graduation_date': graduation,
         'grad_year': int(year[0]) if year else ''},
    )


def _sync_fact(repo: Repository, kind: str, current: dict, previous: dict):
    changes = {key: value for key, value in current.items() if value or previous[key]}
    if not changes:
        return
    fact_id = f'profile.{kind}'
    # Keep the existing primary ID so answer and CV citations still resolve.
    matches = ordered_facts(repo.all('SELECT * FROM profile_facts WHERE kind = ?', kind), kind)
    fact = matches[-1] if matches else None
    fields = fact_fields(fact).copy() if fact else {}
    if 'name' in changes:
        old_name = fields.get('name') or ' '.join(str(fields[key]) for key in ('first_name', 'last_name') if fields.get(key))
        if changes['name'] != old_name:
            changes.setdefault('first_name', '')
            changes.setdefault('last_name', '')
    fields.update(changes)
    data = (fact['data_json'] or {}) if fact else {}
    if 'fields' in data or 'field' in data:
        data = {key: value for key, value in data.items() if key not in ('field', 'value')} | {'fields': fields}
    else:
        data = fields
    if kind == 'contact':
        text = fields.get('name') or fields.get('email') or fields.get('phone') or 'Contact details'
    else:
        labels = {'right_to_work_uk': 'UK right to work', 'right_to_work_hk': 'HK right to work',
                  'university': 'University', 'graduation_date': 'Expected graduation'}
        text = '; '.join(f'{label}: {fields[key]}' for key, label in labels.items() if fields.get(key)) or 'Eligibility details'
    pii = 'direct' if kind == 'contact' or (fact and fact['pii'] == 'direct') else 'quasi'
    values = {'text': text, 'data_json': data, 'pii': pii, 'updated_at': now()}
    if fact:
        repo.update('profile_facts', fact['id'], **values)
    else:
        repo.insert('profile_facts', id=fact_id, kind=kind, tags=[], **values)


def save_application_details(repo: Repository, details: dict[str, str]) -> dict[str, str]:
    previous = load_application_details(repo)
    name_keys = ('legalFirstName', 'legalLastName')
    full = details.get('fullLegalName', '')
    parts = tuple(details.get(key, '') for key in name_keys)
    old_parts = tuple(previous.get(key, '') for key in name_keys)
    if full and full == previous.get('fullLegalName') and any(parts) and parts != old_parts:
        details = details | {'fullLegalName': ''}
    elif full and full != previous.get('fullLegalName') and parts == old_parts:
        details = details | dict.fromkeys(name_keys, '')
    details = normalize_application_details(details)
    for kind, current, old in zip(('contact', 'eligibility'), _synced_fields(details), _synced_fields(previous)):
        _sync_fact(repo, kind, current, old)
    repo.set_profile_section('application_details', details)
    return details
