import re
from collections import defaultdict

from cvauto.db.store import DomainError, Row
from cvauto.domain.models import Archetype, Archetypes, CVDocument, Variant
from cvauto.domain.profile import bullet_lines, fact_fields, ordered_facts, skill_name

SECTION_ORDER = ('Education', 'Experience', 'Projects', 'Additional Experience', 'Technical Skills', 'Awards')
HEADINGS = {'education': 'Education', 'experience': 'Experience', 'bullet': 'Projects',
            'skill': 'Technical Skills', 'award': 'Awards'}
SECTION_LIMITS = {'Education': 2, 'Experience': 5, 'Projects': 4, 'Additional Experience': 3,
                  'Technical Skills': 3, 'Awards': 2}
DEFAULT_ARCHETYPES = {
    slug: Archetype(label=label, keywords=terms.split(), section_limits=SECTION_LIMITS)
    for slug, (label, terms) in {
        'general': ('General', ''),
        'quant': ('Quant', 'quant quantitative statistics probability python c++ markets research modelling trading '
                          'stochastic backtest derivatives pricing'),
        'swe': ('Software Engineering', 'swe software engineering developer python java typescript tests api systems '
                                        'c++ git sql backend frontend web full-stack react'),
        'ib': ('Investment Banking', 'ib investment banking valuation excel finance financial modelling m&a accounting dcf lbo'),
        'startup': ('Startup', 'startup startup-stage founder prototype mvp product growth generalist iteration'),
        'ai-ml': ('AI / Machine Learning', 'ai machine learning ml nlp pytorch tensorflow inference training llm modelling'),
    }.items()
}


TAILORING_FIELDS = {'positioning': 'positioning', 'target_direction': 'targetDirection',
                    'tailoring_angles': 'tailoringAngles', 'guardrails': 'guardrails'}


def resolve_archetypes(overrides: dict | None = None, *, legacy_notes: dict | None = None) -> Archetypes:
    overrides = overrides or {}
    configs = DEFAULT_ARCHETYPES.copy()
    if legacy_notes:
        general = overrides.get('general')
        explicit = general if isinstance(general, dict) else general.model_fields_set if isinstance(general, Archetype) else ()
        seed = {field: legacy_notes[key] for field, key in TAILORING_FIELDS.items()
                if field not in explicit and legacy_notes.get(key)}
        configs['general'] = configs['general'].model_copy(update=seed)
    for slug, value in overrides.items():
        if isinstance(value, Archetype):
            value = value.model_dump(exclude_unset=True)
        elif not isinstance(value, dict):
            value = {'keywords': value}  # Level 1 also accepted stored keyword strings and lists.
        if isinstance(value.get('keywords'), str):
            value = value | {'keywords': value['keywords'].split()}
        base = configs[slug].model_dump() if slug in configs else {'label': slug}
        configs[slug] = Archetype.model_validate(base | value | {
            'section_limits': SECTION_LIMITS | value.get('section_limits', {}),
        })
    return configs


def archetype_tailoring(archetypes: Archetypes, variant: str | None = 'general') -> dict[str, str]:
    general = archetypes.get('general', DEFAULT_ARCHETYPES['general'])
    selected = archetypes.get(variant or 'general', general)
    context = {key: getattr(selected, field) or getattr(general, field)
               for field, key in TAILORING_FIELDS.items() if field != 'guardrails'}
    guardrails = (general.guardrails, selected.guardrails)
    return context | {'guardrails': '\n'.join(dict.fromkeys(filter(None, guardrails)))}


def keywords(value: str) -> set[str]:
    return set(re.findall(r'[\w]+(?:\+\+|#)?', value.casefold()))


def profile_fields(facts: list[Row], *, eligibility: bool = False) -> dict:
    fields: dict = {}
    kinds = ('education', 'eligibility', 'contact') if eligibility else ('contact',)
    for kind in kinds:
        for fact in ordered_facts(facts, kind):
            fields.update(fact_fields(fact))
    if 'name' not in fields and (fields.get('first_name') or fields.get('last_name')):
        fields['name'] = ' '.join(str(fields[key]) for key in ('first_name', 'last_name') if fields.get(key))
    return fields


def _entry_text(fact: Row, data: dict, *, variant: Variant | None = None) -> str:
    kind = fact['kind']
    if kind == 'skill':
        name = skill_name(fact)
        return f'{name} (learning)' if data.get('comfort') == 'learning' else name

    def first_text(*keys: str) -> str:
        return next((data[key].strip() for key in keys if isinstance(data.get(key), str)), '')

    title = first_text(*{'education': ('degree', 'title'), 'experience': ('role', 'title')}.get(kind, ('title',)))
    org_keys = {'education': ('university', 'org', 'institution'), 'bullet': ('context', 'org'), 'award': ('issuer', 'org')}
    org = first_text(*org_keys.get(kind, ('org',)))
    dates = first_text('date', 'dates') if kind == 'award' else first_text('dates', 'date')
    heading = ' · '.join(filter(None, (title, org, dates, first_text('location'), first_text('grade'))))
    variants = data.get('variant_bullets')
    tailored = bullet_lines(variants.get(variant)) if variant and isinstance(variants, dict) else []
    bullets = tailored or data.get('bullets')
    if isinstance(bullets, list):
        lines = bullet_lines(bullets)
        bullets = ' '.join(line if line.endswith(('.', '!', '?')) else line + '.' for line in lines) if len(lines) > 1 else ''.join(lines)
    body = (bullets.strip() if isinstance(bullets, str) else '') or first_text('description')
    # An explicit empty default on a tailored block must not fall back to another variant's fact text.
    if not body and not (variants and data.get('bullets') == []):
        body = fact['text']
    return f'{heading} — {body}' if heading and body and body not in (heading, title, org) else heading or body


def build_draft(facts: list[Row], role: Row, variant: Variant = 'general', *,
                archetypes: dict | None = None) -> CVDocument:
    config = resolve_archetypes(archetypes).get(variant)
    if config is None:
        raise DomainError('Choose an archetype from your profile.', 422, 'unknown_archetype')
    terms = keywords(' '.join(role.get(key) or '' for key in ('jd_text', 'title')))
    variant_terms = keywords(' '.join(config.keywords))
    pinned = {fact_id: i for i, fact_id in enumerate(dict.fromkeys(config.pinned_fact_ids))}
    sections: dict[str, list] = defaultdict(list)

    def score(fact: Row):
        tags = keywords(' '.join(fact['tags'] or []))
        words = keywords(_entry_text(fact, fact['data_json'] or {}, variant=variant))
        return (pinned.get(fact['id'], len(pinned)),
                -(3 * len(terms & tags) + len(terms & words) + 2 * len(variant_terms & (tags | words))), fact['id'])

    def included(fact: Row) -> bool:
        data = fact['data_json'] or {}
        return (fact['kind'] in HEADINGS and fact['pii'] != 'direct' and not data.get('review_answer')
                and data.get('comfort') != 'do_not_list'
                and (fact['id'] in pinned or not data.get('variants') or variant in data['variants']))

    for fact in sorted(filter(included, facts), key=score):
        data = fact['data_json'] or {}
        section = data.get('section', HEADINGS[fact['kind']])
        if text := _entry_text(fact, data, variant=variant):
            sections[section].append({'id': fact['id'], 'text': text, 'fact_ids': [fact['id']]})
    fields = profile_fields(facts)
    headings = (*SECTION_ORDER, *sorted(sections.keys() - set(SECTION_ORDER)))
    return CVDocument(contact={key: str(value) for key, value in fields.items() if value is not None and value != ''},
                      sections=[{'heading': key, 'bullets': selected} for key in headings
                                if (selected := sections[key][:config.section_limits.get(key, 3)])])
