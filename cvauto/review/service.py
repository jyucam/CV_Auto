from typing import Literal
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from chatproxy_core.errors import ProxyError
from chatproxy_core.jsonmode import extract_json
from chatproxy_core.pii_guard import PIIGuard
from cvauto.db.store import DomainError, Repository, Row, Store, now
from cvauto.domain.models import PII, Archetypes, Stage
from cvauto.domain.profile import load_application_details
from cvauto.render.cover_letter import DRAFT_STAGES, editable_role, render_cover_letter, save_cover_letter
from cvauto.render.draft import resolve_archetypes
from cvauto.render.render import render_cv, save_version

from .client import ReviewClient
from .prompt import SCHEMA, SYSTEM, VERSION, document_prompt, tailoring_context
from .tokenize import ORG, TOKEN, Redaction, UnsafeReviewText
from .verify import apply_patch, patch_fields, patch_from_row, verify_patch


def review_tables(letter: bool) -> tuple[str, str, str, str]:
    return (('cl_reviews', 'cover_letter_id', 'cl_patches', 'target_paragraph') if letter else
            ('cv_reviews', 'cv_version_id', 'cv_patches', 'target_bullet'))


def completed_review(repo: Repository, version_id: int, *, letter: bool = False) -> Row | None:
    table, fk, _, _ = review_tables(letter)
    return repo.one(f"SELECT * FROM {table} WHERE {fk} = ? AND status='done' ORDER BY id DESC LIMIT 1", version_id)


def active_review(repo: Repository, role_id: str, *, letter: bool = False) -> tuple[Row, Row]:
    version = repo.latest_cover_letter(role_id) if letter else repo.latest_cv(role_id)
    review = completed_review(repo, version['id'], letter=letter) if version else None
    if not review:
        raise DomainError('Review the current cover letter first.' if letter else 'Review the current CV first.')
    return version, review


def patch_delta(doc: dict, patch: dict, baseline: float) -> float:
    candidate = apply_patch(doc, patch, inserted_id='preview.' + uuid4().hex)
    render = render_cover_letter if 'paragraphs' in doc else render_cv
    return round(render(candidate).layout.used_lines - baseline, 6)


def prepare_result(text: str, version: Row, facts: list[Row], redaction: Redaction, *,
                   shown_cv: dict | None = None, schema: dict = SCHEMA) -> tuple[dict, list[dict]]:
    result = extract_json(text, schema=schema, object_only=True)
    doc = version['doc_json']
    letter = 'paragraphs' in doc
    _, _, _, target_column = review_tables(letter)
    target_key = target_column + '_id'
    render = render_cover_letter if letter else render_cv
    if shown_cv is None:
        shown_cv = redaction.redact_cover_letter(doc) if letter else redaction.redact_cv(doc)
    shown = {field['id']: field for field in patch_fields(shown_cv)}
    shown_facts = {fact_id for field in shown.values() for fact_id in field['fact_ids']}
    shown_facts.update(fact['id'] for fact in shown_cv.get('evidence', []))
    baseline = None
    rows = []
    for patch in result['patch_proposals']:
        try:
            target = shown.get(patch[target_key])
            if target is None or set(patch['source_fact_ids']) - shown_facts:
                raise UnsafeReviewText('Review cited a document field or fact not shown in the prompt.')
            allowed_tokens = set(TOKEN.findall(target['text']))
            new_text = redaction.rehydrate(patch['new_text'], allowed_tokens=allowed_tokens) if patch['new_text'] else None
            hydrated = patch | {'new_text': new_text, 'target_bullet_id': redaction.rehydrate_id(patch[target_key]),
                                'source_fact_ids': [redaction.rehydrate_id(key) for key in patch['source_fact_ids']]}
        except UnsafeReviewText:
            hydrated = patch | {'new_text': None, 'target_bullet_id': None, 'source_fact_ids': []}
            grounding = 'rejected'
            patch['new_text'] = None
        else:
            grounding = verify_patch(hydrated, doc, facts)
        delta = None
        if grounding != 'rejected':
            if baseline is None:
                baseline = render(doc).layout.used_lines
            delta = patch_delta(doc, hydrated, baseline)
        rows.append({target_column: hydrated['target_bullet_id'], 'op': patch['op'], 'new_text': hydrated['new_text'],
                     'fixes_json': [redaction.redact_text(key) for key in patch['fixes']],
                     'fact_ids_json': hydrated['source_fact_ids'], 'grounding': grounding,
                     'fix_class': patch['fix_class'], 'line_delta': delta})

    def sanitize(value):
        if isinstance(value, str):
            return redaction.redact_text(value)
        if isinstance(value, list):
            return [sanitize(item) for item in value]
        if isinstance(value, dict):
            enums = {'schema_version', 'importance', 'coverage', 'severity', 'op', 'fix_class'}
            return {key: item if key in enums else sanitize(item) for key, item in value.items()}
        return value

    safe = sanitize(result)
    for match in safe.get('match_map', []):
        match['bullet_ids'] = [redaction.ids.get(value, value) for value in match['bullet_ids']]
    point_key = 'paragraph_id' if letter else 'bullet_id'
    for point in (*safe.get('strengths', []), *safe.get('weak_points', [])):
        point[point_key] = redaction.ids.get(point[point_key], point[point_key])
    return safe, rows


def queue_review(repo: Repository, cv_version_id: int, *, strict: bool = False) -> Row:
    client = ReviewClient.from_settings(repo.settings())
    return repo.insert('cv_reviews', cv_version_id=cv_version_id, provider=client.provider, model=client.model,
                       prompt_ver=VERSION, strict=strict, status='queued', created_at=now())


async def request_result(client: ReviewClient, doc: dict, role: Row, facts: list[Row], notes: dict, details: dict, *,
                         schema: dict, system: str, strict: bool, archetypes: Archetypes, variant: str | None,
                         instruction: str | None = None, answers: tuple[Row, ...] = ()) -> tuple[dict, list[dict]]:
    redaction = Redaction.from_cv(doc, facts, strict=strict, application_details=details)
    if instruction is not None:
        # Ask the user to remove contact data instead of silently rewriting their instruction.
        organizations = {value for key, value in redaction.tokens.items() if ORG.fullmatch(key)}
        PIIGuard(redaction.direct - organizations).check(instruction)
        instruction = redaction.redact_text(instruction)
    advisory = redaction.redact_cover_letter(doc) if 'paragraphs' in doc else redaction.redact_cv(doc)
    tailoring = tailoring_context(redaction, notes, facts, archetypes=archetypes, variant=variant)
    jd = redaction.redact_text(role['jd_text'] or role['job_summary'] or role['title'])
    evidence = [{'id': redaction.redact_id(fact['id']), 'text': redaction.redact_text(fact['text'])} for fact in answers]
    messages, shown, shown_jd = document_prompt(advisory, jd, tailoring, schema=schema, system=system,
                                               instruction=instruction, evidence=evidence)
    PIIGuard(redaction.direct).check(messages[1]['content'])
    kwargs = {} if schema is SCHEMA else {'schema': schema}
    text = await client.complete(shown, shown_jd, messages=messages, **kwargs)
    return await run_in_threadpool(prepare_result, text, {'doc_json': doc}, facts, redaction, shown_cv=shown, schema=schema)


async def review_role(store: Store, role_id: str, *, strict: bool = False, queued_id: int | None = None,
                      schema: dict = SCHEMA, system: str = SYSTEM, instruction: str | None = None,
                      letter: bool = False) -> Row:
    table, fk, patch_table, _ = review_tables(letter)
    versions, prefix = ('cover_letters', 'cl_review.%') if letter else ('cv_versions', 'cv_review.%')
    latest = Repository.latest_cover_letter if letter else Repository.latest_cv
    stages = DRAFT_STAGES if letter else {Stage.CV_REVIEW}
    stale = 'stale_cover_letter' if letter else 'stale_cv'
    with store.transaction(write=True) as repo:
        role, version = repo.get('roles', role_id), latest(repo, role_id)
        review = repo.get(table, queued_id) if queued_id is not None else None
        if (not version or role['stage'] not in stages or (letter and version['approved_at'])
                or (review and review[fk] != version['id'])):
            if review:
                return repo.update(table, review['id'], status='failed', error_code=stale)
            raise DomainError('Draft an unapproved cover letter first.' if letter else 'Draft a CV before requesting a review.')
        facts = repo.facts()
        notes = repo.profile_section('master_notes')
        details = load_application_details(repo)
        archetypes = resolve_archetypes(repo.profile_section('archetypes'), legacy_notes=notes)
        answers = review_answers(repo, role_id, facts)
        client = ReviewClient.from_settings(repo.settings())
        if review:
            if review['status'] != 'queued':
                return review
            if (review['provider'], review['model']) != (client.provider, client.model):
                return repo.update(table, review['id'], status='failed', error_code='provider_config_changed')
        elif repo.one(f"SELECT id FROM {table} WHERE {fk} = ? AND status IN ('queued','running')", version['id']):
            raise DomainError('A review for this document is already queued or running.')
        completed = repo.one(f"SELECT max(r.round) AS last_round FROM {table} r JOIN {versions} v ON v.id=r.{fk} "
                             "WHERE v.role_id=? AND r.status='done' AND r.prompt_ver LIKE ?", role_id, prefix)['last_round'] or 0
        number = max(1, completed + (instruction is None))
        fields = {'round': number, 'status': 'running', 'prompt_ver': schema['title']}
        review = (repo.update(table, review['id'], **fields) if review else
                  repo.insert(table, **{fk: version['id']}, provider=client.provider, model=client.model,
                              strict=strict, created_at=now(), **fields))
    try:
        result, patches = await request_result(client, version['doc_json'], role, facts, notes, details, schema=schema,
                                               system=system, strict=bool(review['strict']), archetypes=archetypes,
                                               variant=version['variant'], instruction=instruction, answers=answers)
        with store.transaction(write=True) as repo:
            current = latest(repo, role_id)
            if (not current or current['id'] != version['id'] or (letter and current['approved_at'])
                    or repo.get('roles', role_id)['stage'] not in stages):
                raise DomainError('The document changed while the review was running.', code=stale)
            score = 'cl_fit_score' if letter else 'cv_fit_score'
            review = repo.update(table, review['id'], status='done', result_json=result, **{score: result.get(score)})
            saved = [repo.insert(patch_table, review_id=review['id'], **patch) for patch in patches]
            return review | {'patches': saved}
    except (ProxyError, DomainError) as error:
        with store.transaction(write=True) as repo:
            repo.update(table, review['id'], status='invalid' if error.code == 'invalid_json_output' else 'failed',
                        error_code=error.code)
        if isinstance(error, ProxyError):
            raise DomainError(str(error), error.status, error.code) from error
        raise
    except BaseException:
        with store.transaction(write=True) as repo:
            repo.update(table, review['id'], status='failed', error_code='review_interrupted')
        raise


def decide_patch(repo: Repository, patch_id: int, decision: Literal['pending', 'staged', 'rejected', 'edited'],
                 final_text: str | None = None, *, letter: bool = False) -> Row:
    table, fk, patches, _ = review_tables(letter)
    row = repo.get(patches, patch_id)
    review = repo.get(table, row['review_id'])
    version = repo.get('cover_letters' if letter else 'cv_versions', review[fk])
    role = editable_role(repo, version['role_id']) if letter else repo.get('roles', version['role_id'])
    if ((version['approved_at'] if letter else role['stage'] != Stage.CV_REVIEW)
            or active_review(repo, role['id'], letter=letter)[1]['id'] != review['id']):
        raise DomainError('Only patches from the current review can be changed.')
    if decision in ('staged', 'edited'):
        if row['grounding'] == 'rejected':
            raise DomainError('This patch was rejected by local validation.')
        if decision == 'edited' and (row['op'] == 'delete' or not (final_text or '').strip()):
            raise DomainError('An edited patch needs replacement text.', 422)
        patch = patch_from_row(row | {'decision': decision, 'final_text': final_text})
        doc = version['doc_json']
        grounding = verify_patch(patch, doc, repo.facts())
        if grounding != 'grounded':
            raise DomainError('Supply the missing facts before staging this patch.', code='patch_not_grounded')
        render = render_cover_letter if letter else render_cv
        delta = patch_delta(doc, patch, render(doc).layout.used_lines)
        return repo.update(patches, patch_id, decision=decision, final_text=final_text if decision == 'edited' else None,
                           grounding=grounding, line_delta=delta)
    return repo.update(patches, patch_id, decision=decision, final_text=None)


def apply_staged(repo: Repository, store: Store, role_id: str, *, letter: bool = False) -> Row:
    role = editable_role(repo, role_id) if letter else repo.get('roles', role_id)
    if not letter and role['stage'] != Stage.CV_REVIEW:
        raise DomainError('Patches can only be applied during CV review.')
    version, review = active_review(repo, role_id, letter=letter)
    if letter and version['approved_at']:
        raise DomainError('An approved cover letter cannot be patched.', code='cl_approved')
    _, fk, patches, target = review_tables(letter)
    staged = repo.all(f"SELECT * FROM {patches} WHERE review_id = ? AND decision IN ('staged', 'edited') ORDER BY id",
                      review['id'])
    if not staged:
        raise DomainError('Stage at least one patch first.')
    doc, facts = version['doc_json'], repo.facts()
    targets = set()
    for row in staged:
        patch = patch_from_row(row)
        if row[target] in targets:
            raise DomainError('Choose only one staged change per paragraph.' if letter else 'Choose only one staged change per bullet.')
        targets.add(row[target])
        if verify_patch(patch, doc, facts) != 'grounded':
            raise DomainError('A staged patch is no longer grounded.', code='patch_not_grounded')
        key = f"patch.{row['id']}"
        used = {field['id'] for field in patch_fields(doc)}
        while key in used:
            key += '.'
        doc = apply_patch(doc, patch, inserted_id=key)
    save = save_cover_letter if letter else save_version
    updated = save(repo, store, role, doc, variant=version['variant'], origin='patch', parent_id=version['id'])
    repo.event('role', role_id, 'cl_patches_applied' if letter else 'patches_applied',
               **{fk: updated['id']}, patch_ids=[p['id'] for p in staged])
    return updated


def review_questions(review: Row) -> list[dict]:
    return (review['result_json'] or {}).get('info_questions', [])


def question_review(repo: Repository, cv: Row | None) -> Row | None:
    review = completed_review(repo, cv['id']) if cv else None
    if not review and cv and cv['origin'] == 'autofix':
        return repo.one("SELECT * FROM cv_reviews WHERE cv_version_id = ? AND status='done' AND autofix_applied=1 "
                        'ORDER BY id DESC LIMIT 1', cv['parent_id'])
    return review


def open_questions(repo: Repository, cv: Row | None) -> list[dict]:
    review = question_review(repo, cv)
    if not review:
        return []
    answered = {data['question_id'] for fact in repo.facts() if (data := fact['data_json']) and data.get('review_answer')
                and data.get('review_id') == review['id']}
    return [question for question in review_questions(review) if question['id'] not in answered]


def review_answers(repo: Repository, role_id: str, facts: list[Row]) -> tuple[Row, ...]:
    review_ids = {row['id'] for row in repo.all('SELECT r.id FROM cv_reviews r JOIN cv_versions c ON c.id=r.cv_version_id '
                                               'WHERE c.role_id=?', role_id)}
    return tuple(f for f in facts if f['pii'] != 'direct' and (data := f['data_json']) and data.get('review_answer')
                 and data.get('review_id') in review_ids)


def answer_question(repo: Repository, role_id: str, question_id: str, answer: str,
                    fact_id: str | None = None, *, pii: PII = 'none') -> dict:
    role = repo.get('roles', role_id)
    if role['stage'] != Stage.CV_REVIEW:
        raise DomainError('Answer questions during CV review.')
    cv = repo.latest_cv(role_id)
    review = question_review(repo, cv)
    if not review:
        raise DomainError('Review the current CV first.')
    question = next((q for q in review_questions(review) if q['id'] == question_id), None)
    if not question:
        raise DomainError('Info question not found in the current review.', 404, 'not_found')
    facts = repo.facts()
    redaction = Redaction.from_cv(cv['doc_json'], facts, application_details=load_application_details(repo))
    contains_pii = PIIGuard(redaction.direct).detects(answer)
    if pii == 'none' and contains_pii:
        raise DomainError('Classify or remove contact information before saving this answer.', 422, 'answer_contains_pii')
    fact = repo.insert('profile_facts', id=fact_id or 'review.answer.' + uuid4().hex, kind='bullet', text=answer,
                       data_json={'review_answer': True, 'review_id': review['id'], 'question_id': question_id},
                       pii=pii, tags=[], updated_at=now())
    affected = []
    if pii != 'direct' and not contains_pii:
        doc = cv['doc_json'] if review['cv_version_id'] == cv['id'] else repo.get('cv_versions', review['cv_version_id'])['doc_json']
        facts.append(fact)
        for row in repo.all("SELECT * FROM cv_patches WHERE review_id = ? AND decision != 'autofixed'", review['id']):
            if row['grounding'] == 'rejected' or not set(row['fixes_json'] or []).intersection(question['unblocks']):
                continue
            patch = patch_from_row(row)
            patch['source_fact_ids'] = [*patch['source_fact_ids'], fact['id']]
            grounding = verify_patch(patch, doc, facts)
            affected.append(repo.update('cv_patches', row['id'], grounding=grounding, fact_ids_json=patch['source_fact_ids']))
    repo.event('role', role_id, 'info_question_answered', fact_id=fact['id'], review_id=review['id'], question_id=question_id)
    return {'fact': fact, 'patches': affected}
