from pathlib import Path

from starlette.concurrency import run_in_threadpool

from cvauto.db.store import DomainError, Repository, Row, Store, now
from cvauto.domain.models import CLBlock, CLParagraph, CoverLetterDocument, Stage
from cvauto.domain.profile import load_application_details

from .draft import _entry_text, keywords, profile_fields, resolve_archetypes
from .render import RenderedCV, render_document, save_rendered

TEMPLATE = Path(__file__).parent / 'templates' / 'cover_letter.typ'
DRAFT_STAGES = {Stage.INBOX, Stage.SHORTLIST, Stage.TAILORING, Stage.CV_REVIEW}


def render_cover_letter(document: dict | CoverLetterDocument) -> RenderedCV:
    model = CoverLetterDocument.model_validate(document)
    expected = [model.salutation, model.signoff, *(p.text for p in model.paragraphs)]
    expected.extend(model.contact[key] for key in ('name', 'email') if model.contact.get(key))
    return render_document(model.model_dump(), TEMPLATE, 'cl', expected=expected)


def save_cover_letter(repo: Repository, store: Store, role: Row, document: dict | CoverLetterDocument, *,
                      variant: str, origin: str, parent_id: int | None, rendered: RenderedCV | None = None) -> Row:
    model = CoverLetterDocument.model_validate(document)
    return save_rendered(repo, store, role, model.model_dump(), rendered or render_cover_letter(model),
                         table='cover_letters', suffix='Cover_Letter', variant=variant, origin=origin, parent_id=parent_id)


def editable_role(repo: Repository, role_id: str) -> Row:
    role = repo.get('roles', role_id)
    if role['stage'] not in DRAFT_STAGES:
        raise DomainError('Edit the cover letter before CP1 approval.')
    return role


def build_cover_letter(role: Row, facts: list[Row], blocks: list[dict], variant: str) -> CoverLetterDocument:
    evidence = {f['id']: f for f in facts if f['pii'] != 'direct' and f['kind'] not in ('contact', 'eligibility')
                and (f['data_json'] or {}).get('comfort') not in ('do_not_list', 'learning')}
    bank = [CLBlock.model_validate(block) for block in blocks]

    def select(kind, limit):
        eligible = [b for b in bank if b.role == kind and set(b.fact_ids) <= evidence.keys()]
        matches = [b for b in eligible if b.variant == variant] or [b for b in eligible if b.variant == 'general']
        return [CLParagraph.model_validate(b.model_dump(exclude={'variant'})) for b in matches[:limit]]

    used = {b.id for b in bank}

    def fallback(key, kind, text, fact_ids=()):
        while key in used:
            key += '.'
        used.add(key)
        return CLParagraph(id=key, role=kind, text=text, fact_ids=list(fact_ids))

    opener = select('opener', 1) or [fallback('opener', 'opener',
        f"I am applying for the {role['title']} position at {role['company']}.")]
    body = select('body', 2)
    if not body:
        terms = keywords(' '.join(role[key] or '' for key in ('title', 'jd_text', 'job_summary')))
        entries = [(f, text) for f in evidence.values()
                   if f['kind'] != 'skill' and not (f['data_json'] or {}).get('review_answer')
                   if (text := _entry_text(f, f['data_json'] or {}, variant=variant).rstrip())]
        ranked = sorted(entries, key=lambda entry: -len(terms & keywords(entry[1] + ' ' + ' '.join(entry[0]['tags'] or []))))
        for f, text in ranked[:2]:
            body.append(fallback('body.' + f['id'], 'body', text if text.endswith(('.', '!', '?')) else text + '.', [f['id']]))
    closer = select('closer', 1) or [fallback('closer', 'closer',
        'Thank you for considering my application. I would welcome the opportunity to discuss how I could contribute.')]
    return CoverLetterDocument(contact={key: str(value) for key, value in profile_fields(facts).items() if value},
                               recipient={'company': role['company']}, salutation='Dear Hiring Team,',
                               paragraphs=[*opener, *body, *closer], signoff='Sincerely,')


async def draft_cover_letter(store: Store, role_id: str, *, variant: str | None = None,
                             use_llm: bool = False, strict: bool = False) -> Row:
    with store.transaction() as repo:
        role = editable_role(repo, role_id)
        prior = repo.latest_cover_letter(role_id)
        cv = repo.latest_cv(role_id)
        parent_id = prior and prior['id']
        variant = variant or (prior and prior['variant']) or (cv and cv['variant']) or 'general'
        facts = repo.facts()
        doc = build_cover_letter(role, facts, repo.profile_section('cl_blocks').get('blocks', []), variant)
        if use_llm:
            settings = repo.settings()
            notes = repo.profile_section('master_notes')
            details = load_application_details(repo)
            archetypes = resolve_archetypes(repo.profile_section('archetypes'), legacy_notes=notes)
    if use_llm:
        from cvauto.review.prompt_edit import tailor_cover_letter

        doc = await tailor_cover_letter(doc, role, facts, settings, notes, details,
                                        strict=strict, archetypes=archetypes, variant=variant)
    rendered = await run_in_threadpool(render_cover_letter, doc)
    with store.transaction(write=True) as repo:
        role = editable_role(repo, role_id)
        current = repo.latest_cover_letter(role_id)
        if (current and current['id']) != parent_id:
            raise DomainError('The cover letter changed. Reload before drafting.', code='stale_cover_letter')
        saved = save_cover_letter(repo, store, role, doc, variant=variant, origin='llm_draft' if use_llm else 'draft',
                                  parent_id=parent_id, rendered=rendered)
        repo.event('role', role_id, 'cl_drafted', cover_letter_id=saved['id'], use_llm=use_llm)
        return saved


def edit_cover_letter(repo: Repository, store: Store, role_id: str, document: CoverLetterDocument,
                      variant: str | None = None, parent_id: int | None = None) -> Row:
    role = editable_role(repo, role_id)
    prior = repo.latest_cover_letter(role_id)
    if parent_id is not None and (not prior or prior['id'] != parent_id):
        raise DomainError('The cover letter changed. Reload before editing.', code='stale_cover_letter')
    saved = save_cover_letter(repo, store, role, document, variant=variant or (prior and prior['variant']) or 'general',
                              origin='manual', parent_id=prior and prior['id'])
    repo.event('role', role_id, 'cl_edited', cover_letter_id=saved['id'])
    return saved


def revert_cover_letter(repo: Repository, role_id: str) -> Row:
    repo.get('roles', role_id)
    letter = repo.latest_cover_letter(role_id)
    if letter and letter['approved_at']:
        raise DomainError('An approved cover letter cannot be reverted.', code='cl_approved')
    editable_role(repo, role_id)
    if not letter or letter['parent_id'] is None:
        raise DomainError('The current cover letter has no parent version to restore.', code='cl_no_parent')
    parent = repo.get('cover_letters', letter['parent_id'])
    values = {key: value for key, value in parent.items() if key not in ('id', 'approved_at')}
    restored = repo.insert('cover_letters', **(values | {'parent_id': letter['id'], 'origin': 'revert', 'created_at': now()}))
    repo.event('role', role_id, 'cl_reverted', cover_letter_id=restored['id'], restored_from=parent['id'])
    return restored
