import math
import re
from collections import Counter
from datetime import UTC, datetime

from cvauto.db.store import Repository, Row, json_sha, now
from cvauto.domain.deadline import expired
from cvauto.domain.profile import fact_fields, ordered_facts, skill_name
from cvauto.render.draft import resolve_archetypes

VERSION = 'l1.v1'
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
ALIASES = {alias: skill for skill, aliases in SKILL_ALIASES.items() for alias in (skill, *aliases)}
TOKEN = re.compile(r'(?<![\w+#])(?:' + '|'.join(map(re.escape, sorted(ALIASES, key=len, reverse=True)))
                   + r'|m&a|[^\W_]+(?:\+\+|#)?)(?![\w+#])', re.I)
STOP = set('a an and are as at be by can for from has have in is it of on or our that the their this to '
           'we will with you your required requirements experience skills years year'.split())
EARLY_CAREER = re.compile(r'\b(?:students?|interns?(?:hips?)?|undergrad(?:uate)?s?|new[ -]grads?|early[ -]career|'
                          r'graduate (?:role|programme|program|scheme)s?|entry[ -]level)\b', re.I)
SENIOR = re.compile(r'\b(?:staff|principal|director|senior|head of|vice president|svp|vp)\b', re.I)
YEARS = re.compile(r'\b(?:[5-9]|[1-9]\d+|five|six|seven|eight|nine|ten)\s*(?:\+\s*|[-–]\s*\d+\s*)?years?\b', re.I)
NO_SPONSOR = re.compile(r'\b(?:without (?:\w+ ){0,2}sponsorship|no (?:\w+ ){0,2}sponsorship|'
                        r'(?:cannot|can[’\']t|won[’\']t|will not|unable to|do(?:es)? not) (?:\w+ ){0,3}sponsor(?:ship)?|'
                        r'sponsorship (?:is |will be )?not (?:available|offered|provided|supported))\b', re.I)
RIGHT_REQUIRED = re.compile(r'\b(?:must (?:already )?(?:have (?:the )?(?:right|authorization|authorisation) to work|'
                            r'be (?:legally )?(?:authorized|authorised|eligible) to work)|'
                            r'(?:right to work|work authori[sz]ation) (?:is )?required)\b', re.I)
PREFERRED = re.compile(r'\b(?:preferred|desirable|nice[ -]to[ -]have|bonus|a plus|optional)\b', re.I)


def profile_revision(repo: Repository) -> str:
    facts = [{k: v for k, v in fact.items() if k != 'updated_at'} for fact in repo.facts()]
    return json_sha({'facts': facts, **{key: repo.profile_section(key)
                     for key in ('master_notes', 'application_details', 'archetypes')}})


def tokens(text: str) -> list[str]:
    # Lowercase 'go' in prose is usually a verb, not the language.
    return [ALIASES.get(m[0].casefold(), m[0].casefold()) for m in TOKEN.finditer(text) if m[0] != 'go']


def _words(text: str) -> set[str]:
    return {word for word in tokens(text) if word not in STOP and not word.isdecimal()}


def _skills(text: str, taxonomy: set[str]) -> set[str]:
    words = tokens(text)
    phrase = ' ' + ' '.join(words) + ' '
    return taxonomy.intersection(words) | {skill for skill in taxonomy - SKILL_ALIASES.keys()
                                           if ' ' + skill + ' ' in phrase}


def _skill_name(fact: Row) -> str:
    name = skill_name(fact).strip()
    return ALIASES.get(name.casefold()) or ' '.join(tokens(name))


def evidence_text(fact: Row) -> str:
    data = fact['data_json'] or {}
    bullets = data.get('bullets')
    fields = [fact['text'], *(data.get(key) for key in ('role', 'title', 'degree', 'description')),
              *(bullets if isinstance(bullets, list) else [bullets])]
    return '\n'.join(dict.fromkeys(value for value in fields if isinstance(value, str) and value.strip()))


def _required_text(jd: str) -> str:
    preferred_section = False
    required = []
    for line in re.split(r'[\n;]+|(?<=[.!?])\s+', jd):
        heading, colon, body = line.partition(':')
        if colon and re.fullmatch(r'[\w /-]{1,45}', heading.strip()):
            preferred_section = bool(PREFERRED.search(heading))
            line = body
        elif re.fullmatch(r'\s*(?:preferred qualifications|nice[ -]to[ -]have|requirements|required qualifications)\s*', line, re.I):
            preferred_section = bool(PREFERRED.search(line))
            continue
        if not preferred_section and not PREFERRED.search(line):
            required.append(line)
    return '\n'.join(required)


def _decision(value) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value or '').strip().casefold()
    if re.match(r'^(?:no|not eligible|not authori[sz]ed|false|none)\b', text):
        return False
    if re.match(r'^(?:yes|eligible|authori[sz]ed|true|needed|required)\b', text):
        return True
    return None


def _normal_name(text: str) -> str:
    return ' '.join(re.findall(r'[^\W_]+', text.casefold()))


def _company_name(text: str) -> str:
    return re.sub(r' (?:ltd|limited|inc|incorporated|llc|plc|corp|corporation)$', '', _normal_name(text))


def _preferences(text: str) -> list[str]:
    return [value.strip() for value in re.split(r'[,;\n]+', text) if value.strip()]


def eligibility(role: Row, title: str, jd: str, required: str, facts: list[Row], notes: dict, details: dict) -> dict:
    job = role['eligibility_json'] if isinstance(role['eligibility_json'], dict) else {}
    fields = {}
    for kind in ('education', 'eligibility'):
        for fact in ordered_facts(facts, kind):
            fields.update(fact_fields(fact))
    suffix = role['region'].title()
    right = _decision(details.get(f'rightToWork{suffix}') or fields.get(f'right_to_work_{suffix.lower()}'))
    sponsor = _decision(details.get(f'sponsorship{suffix}') or fields.get(f'sponsorship_{suffix.lower()}'))
    no_sponsor = (job.get('sponsorship') is False or job.get('visa_sponsorship') is False
                  or bool(NO_SPONSOR.search(jd)))
    needs_right = no_sponsor or job.get('requires_right_to_work') is True or bool(RIGHT_REQUIRED.search(jd))
    graduation = str(details.get('expectedGraduation') or fields.get('graduation_date') or fields.get('grad_year') or '')
    grad_year = re.search(r'\b20\d{2}\b', graduation)
    early = (details.get('currentYear') or (grad_year and int(grad_year[0]) >= datetime.now(UTC).year - 1)
             or EARLY_CAREER.search(' '.join(notes.get(key, '') for key in ('targetDirection', 'positioning'))))
    senior = SENIOR.search(title) or YEARS.search(title + '\n' + required)
    industry_terms = ' ' + _normal_name(' '.join((title, jd, str(job.get('industry', '')), str(job.get('industries', ''))))) + ' '
    return {
        'expired_deadline': 'fail' if expired(role['deadline_at']) else 'pass' if role['deadline_at'] or role['deadline_kind'] == 'rolling' else 'warn',
        'avoided_company': 'fail' if _company_name(role['company']) in {_company_name(name) for name in _preferences(details.get('avoidCompanies', ''))} else 'pass',
        'avoided_industry': 'fail' if any(' ' + _normal_name(name) + ' ' in industry_terms for name in _preferences(details.get('industriesAvoid', ''))) else 'pass',
        'right_to_work': 'fail' if needs_right and right is False else 'warn' if right is False or (needs_right and right is None) else 'pass',
        'no_sponsorship': 'fail' if no_sponsor and sponsor is True else 'warn' if no_sponsor and right is not True and sponsor is None else 'pass',
        'seniority_mismatch': 'fail' if senior and early else 'warn' if senior else 'pass',
    }


def _archetypes(repo: Repository, weights: Counter) -> dict[str, int]:
    return {slug: sum(weights[word] for word in _words(' '.join(config.keywords)))
            for slug, config in resolve_archetypes(repo.profile_section('archetypes')).items()}


def score_l1(repo: Repository, role_id: str, *, enqueue_l2: bool = True) -> Row:
    role = repo.get('roles', role_id)
    facts = repo.facts()
    notes = repo.profile_section('master_notes')
    details = repo.profile_section('application_details')
    title, jd = role['title'], role['jd_text'] or role['job_summary'] or ''
    required = _required_text(jd)
    gates = eligibility(role, title, jd, required, facts, notes, details)
    blockers = [key for key, status in gates.items() if status == 'fail']
    comfort = {}
    priority = {'do_not_list': -1, 'learning': 0.5, 'comfortable': 1}
    evidence = [fact for fact in facts if fact['pii'] != 'direct' and fact['kind'] not in ('contact', 'eligibility')]
    for fact in evidence:
        if fact['kind'] == 'skill' and (name := _skill_name(fact)):
            credit = priority.get((fact['data_json'] or {}).get('comfort'), 1)
            comfort[name] = min(credit, comfort.get(name, 1))
    taxonomy = set(SKILL_ALIASES) | comfort.keys()
    job_skills = _skills(title + '\n' + jd, taxonomy)
    required_skills = _skills(title + '\n' + required, taxonomy)
    documents = [_words(evidence_text(fact) + '\n' + ' '.join(fact['tags'] or [])) for fact in evidence
                 if fact['kind'] != 'skill' or comfort.get(_skill_name(fact)) != -1]
    for key in ('targetDirection', 'positioning'):
        if notes.get(key):
            documents.append(_words(notes[key]))
    frequencies = Counter(word for terms in documents for word in terms)
    weights = Counter(dict.fromkeys(_words(title), 3)) + Counter(dict.fromkeys(_words(jd), 1))
    weighted = {word: weights[word] * (1 + math.log((1 + len(documents)) / (1 + frequencies[word])))
                for word in sorted(weights)}
    lexical = (sum(weight * max(0, comfort.get(word, int(word in frequencies))) for word, weight in weighted.items())
               / sum(weighted.values())) if weighted else 0
    credits = {skill: max(0, comfort.get(skill, int(skill in frequencies))) for skill in sorted(job_skills)}
    prohibited = sorted(skill for skill in required_skills if comfort.get(skill) == -1)
    skill_match = sum(credits.values()) / len(credits) if credits else None
    score = round(100 * lexical if skill_match is None else 70 * skill_match + 30 * lexical) - 15 * len(prohibited)
    score = max(0, min(49 if blockers else 100, score))
    archetypes = _archetypes(repo, weights)
    variant = max(archetypes, key=archetypes.__getitem__)
    row = repo.insert('role_fit_scores', role_id=role_id, level='l1', score=score, status='done',
                      breakdown_json={'eligibility': gates, 'hard_blockers': blockers, 'lexical_score': round(100 * lexical),
                                      'skill_score': round(100 * skill_match) if skill_match is not None else None,
                                      'matched_skills': [skill for skill, credit in credits.items() if credit == 1],
                                      'learning_skills': [skill for skill, credit in credits.items() if credit == 0.5],
                                      'missing_skills': [skill for skill, credit in credits.items() if not credit],
                                      'required_do_not_list': prohibited, 'archetype_scores': archetypes},
                      recommended_variant=variant, jd_sha=role['jd_sha'], profile_rev=profile_revision(repo),
                      scorer_version=VERSION, created_at=now())
    if enqueue_l2:
        from .level2 import maybe_enqueue_l2

        maybe_enqueue_l2(repo, role_id, row)
    return row
