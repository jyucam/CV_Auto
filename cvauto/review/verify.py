import json
import re
import unicodedata
from copy import deepcopy

from cvauto.db.store import Row
from cvauto.domain.profile import skill_name

# Keep punctuation meaningful: 40, 40%, $40, and -40 are different claims.
NUMBER = re.compile(
    r'(?<![\d.])(?:[+\-−]\s*)?(?:[$£€¥]\s*|\b(?:USD|GBP|HKD|EUR)\s+)?'
    r'(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[eE][+\-]?\d+)?'
    r'(?:\s*%|\s+(?:percent(?:age points)?|per cent|USD|GBP|HKD|EUR|basis points)\b|[kKmMbBxX]\b)?',
    re.I,
)
ENTITY = re.compile(r'(?<!\w)(?:[A-Z][A-Za-z0-9]*(?:[.+#-][A-Za-z0-9+#]*)*|[a-z]+[A-Z][A-Za-z0-9]*)(?!\w)')
LEADERSHIP = re.compile(r'\b(?:led|architected|owned|directed|spearheaded|managed|founded|headed|championed)\b')
OPENERS = set('Achieved Analyzed Applied Assisted Automated Built Created Collaborated Contributed '
              'Cut Delivered Designed Developed Documented Enhanced Evaluated Helped Implemented Improved '
              'Increased Integrated Led Managed Modelled Optimized Organised Partnered Performed Presented '
              'Reduced Researched Shipped Streamlined Supported Tested Used Wrote'.split())


def normalize(value: str) -> str:
    return unicodedata.normalize('NFKC', value).replace('−', '-').casefold()


def claims(text: str) -> tuple[set[str], set[str]]:
    metrics = {re.sub(r'[\s,]', '', re.sub(r'\b(?:percent|per cent)\b', '%', normalize(m[0])))
               for m in NUMBER.finditer(text)}
    tools = {normalize(token) for match in ENTITY.finditer(text)
             if (token := match[0].rstrip('.')) and token != 'I' and not (token in OPENERS and
                 (not text[:match.start()].strip() or text[:match.start()].rstrip().endswith(('.', '!', '?', ';'))))}
    return metrics, tools


def _flatten_fact(data, *, include_keys: bool):
    if isinstance(data, dict):
        for key, value in data.items():
            if key == 'variant_bullets':
                yield from _flatten_fact(value, include_keys=False)
            elif key not in ('review_answer', 'question_id', 'review_id'):
                if include_keys:
                    yield key.replace('_', ' ')
                yield from _flatten_fact(value, include_keys=include_keys)
    elif isinstance(data, list):
        for value in data:
            yield from _flatten_fact(value, include_keys=include_keys)
    elif isinstance(data, (str, int, float)) and not isinstance(data, bool):
        yield str(data)


def fact_evidence(fact: Row, *, include_keys: bool = False) -> str:
    return ' '.join([fact['text'], *_flatten_fact(fact['data_json'], include_keys=include_keys)])


def verb_inflation(patch: dict, original: str, evidence: dict[str, Row]) -> bool:
    proposed = set(LEADERSHIP.findall(normalize(patch['new_text'] or '')))
    if not proposed:
        return False
    cited = [fact_evidence(evidence[key]) for key in patch['source_fact_ids'] if key in evidence]
    return bool(proposed - set(LEADERSHIP.findall(normalize('\n'.join([original, *cited])))))


def patch_fields(doc: dict):
    if 'paragraphs' in doc:
        yield from doc['paragraphs']
    else:
        for section in doc['sections']:
            yield from section['bullets']


def verify_patch(patch: dict, doc: dict, facts: list[Row]) -> str:
    target = next((field for field in patch_fields(doc) if field['id'] == patch['target_bullet_id']), None)
    if target is None:
        return 'rejected'
    available = {fact['id']: fact for fact in facts}
    ids = patch['source_fact_ids']
    if any(key not in available or available[key].get('pii') == 'direct'
           or available[key].get('kind') in ('contact', 'eligibility') for key in ids):
        return 'rejected'
    if patch['op'] == 'delete':
        return 'rejected' if 'paragraphs' in doc and len(doc['paragraphs']) == 1 else 'grounded'
    if not ids or not (patch['new_text'] or '').strip():
        return 'rejected'
    new_text = normalize(patch['new_text'])
    prior_text = normalize(target['text']) if patch['op'] == 'replace' else ''
    for fact in facts:
        if fact.get('kind') == 'skill' and (fact['data_json'] or {}).get('comfort') == 'do_not_list':
            skill = re.escape(normalize(skill_name(fact).strip()))
            pattern = re.compile(r'(?<!\w)' + skill + r'(?![\w+#])')
            if pattern.search(new_text) and not pattern.search(prior_text):
                return 'rejected'
    evidence = '\n'.join(fact_evidence(available[key], include_keys=True) for key in ids)
    metrics, entities = claims(patch['new_text'])
    known_metrics, _ = claims(evidence)
    normal_evidence = normalize(evidence)
    return ('grounded' if metrics <= known_metrics and all(re.search(r'(?<!\w)' + re.escape(entity) +
            r'(?![\w+#])', normal_evidence) for entity in entities) else 'needs_fact')


def patch_from_row(row: Row) -> dict:
    return {'target_bullet_id': row.get('target_paragraph') if 'target_paragraph' in row else row['target_bullet'], 'source_fact_ids': row['fact_ids_json'] or [],
            'op': row['op'], 'new_text': row['final_text'] if row['decision'] == 'edited' else row['new_text']}


def apply_patch(doc: dict, patch: dict, *, inserted_id: str) -> dict:
    doc = deepcopy(doc)
    groups = [doc['paragraphs']] if 'paragraphs' in doc else [section['bullets'] for section in doc['sections']]
    for fields in groups:
        for i, bullet in enumerate(fields):
            if bullet['id'] != patch['target_bullet_id']:
                continue
            if patch['op'] == 'delete':
                fields.pop(i)
            else:
                replacement = bullet | {'id': bullet['id'] if patch['op'] == 'replace' else inserted_id,
                                        'text': patch['new_text'], 'fact_ids': patch['source_fact_ids']}
                if patch['op'] == 'replace':
                    fields[i] = replacement
                else:
                    fields.insert(i + 1, replacement)
            return doc
    raise ValueError('Patch target is not in this document.')
