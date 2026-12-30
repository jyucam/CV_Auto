from collections import Counter

from cvauto.db.store import DomainError, Repository, Row, Store, now
from cvauto.domain.models import Stage
from cvauto.render.render import render_cv, save_version

from .service import active_review, review_questions
from .verify import apply_patch, patch_from_row, verb_inflation, verify_patch


def autofix_review(repo: Repository, store: Store, role_id: str) -> dict:
    role = repo.get('roles', role_id)
    if role['stage'] != Stage.CV_REVIEW:
        raise DomainError('Auto-fix is only available during CV review.')
    cv, review = active_review(repo, role_id)
    if review['prompt_ver'] == 'prompt_edit.v1':
        raise DomainError('Stage and apply directed edits manually.', code='manual_patch_required')
    if cv['approved_at'] is not None:
        raise DomainError('An approved CV cannot be auto-fixed.', code='cv_approved')
    if review['autofix_applied']:
        raise DomainError('Auto-fix has already run for this review.', code='autofix_already_applied')

    questions = review_questions(review)
    blocked = {point for question in questions for point in question.get('unblocks', [])}
    rows = repo.all('SELECT * FROM cv_patches WHERE review_id = ? ORDER BY id', review['id'])
    doc, facts = cv['doc_json'], repo.facts()
    evidence = {fact['id']: fact for fact in facts if fact['pii'] != 'direct' and fact['kind'] not in ('contact', 'eligibility')}
    originals = {bullet['id']: bullet['text'] for section in doc['sections'] for bullet in section['bullets']}
    answered = {data['question_id'] for fact in facts if (data := fact['data_json']) and data.get('review_answer')
                and data.get('review_id') == review['id']}
    reasons, candidates = {}, []
    for row in rows:
        patch_id = row['id']
        patch = patch_from_row(row)
        if row['op'] != 'replace':
            reasons[patch_id] = 'unsupported_op'
        elif row['decision'] != 'pending':
            reasons[patch_id] = 'not_pending'
        elif row['fix_class'] != 'auto_fixable':
            reasons[patch_id] = row['fix_class']
        elif row['grounding'] == 'rejected' or set(patch['source_fact_ids']) - evidence.keys():
            reasons[patch_id] = 'rejected'
        elif blocked.intersection(row['fixes_json'] or []):
            reasons[patch_id] = 'question_blocked'
        elif (grounding := verify_patch(patch, doc, facts)) != 'grounded':
            reasons[patch_id] = ('verb_inflation' if grounding == 'needs_fact' and
                                 verb_inflation(patch, originals[row['target_bullet']], evidence) else grounding)
        else:
            candidates.append((patch_id, patch))

    counts = Counter(patch['target_bullet_id'] for _, patch in candidates)
    applied, rendered = [], None
    for patch_id, patch in candidates:
        target = patch['target_bullet_id']
        if counts[target] > 1:
            reasons[patch_id] = 'bullet_conflict'
            continue
        if verb_inflation(patch, originals[target], evidence):
            reasons[patch_id] = 'verb_inflation'
            continue
        updated = apply_patch(doc, patch, inserted_id=f'patch.{patch_id}')
        trial = render_cv(updated)
        if trial.layout.pages != 1 or trial.ats_text_ok != 1:
            reasons[patch_id] = 'overflow_or_ats'
            continue
        doc, rendered = updated, trial
        applied.append(repo.update('cv_patches', patch_id, decision='autofixed'))

    # Keep the review attached to the current version if the pass made no changes.
    updated_cv = (save_version(repo, store, role, doc, variant=cv['variant'], origin='autofix', parent_id=cv['id'],
                               rendered=rendered) if applied else cv)
    held = [{'patch_id': row['id'], 'reason': reasons[row['id']]} for row in rows if row['id'] in reasons]
    repo.update('cv_reviews', review['id'], autofix_applied=1)
    repo.event('role', role_id, 'cv_autofixed', review_id=review['id'], cv_version_id=updated_cv['id'],
               patch_ids=[patch['id'] for patch in applied], held=held)
    return {'cv_version': updated_cv, 'applied': applied, 'held': held,
            'open_questions': [question for question in questions if question.get('id') not in answered]}


def revert_cv(repo: Repository, store: Store, role_id: str) -> Row:
    repo.get('roles', role_id)
    cv = repo.latest_cv(role_id)
    if cv and cv['approved_at'] is not None:
        raise DomainError('An approved CV cannot be reverted.', code='cv_approved')
    if not cv or cv['parent_id'] is None:
        raise DomainError('The current CV has no parent version to restore.', code='cv_no_parent')
    parent = repo.get('cv_versions', cv['parent_id'])
    # The document and its PDF are immutable; reuse the exact snapshot without copying approval.
    values = {key: value for key, value in parent.items() if key not in ('id', 'approved_at')}
    restored = repo.insert('cv_versions', **(values | {'parent_id': cv['id'], 'origin': 'revert', 'created_at': now()}))
    repo.event('role', role_id, 'cv_reverted', cv_version_id=restored['id'], restored_from=parent['id'])
    return restored
