import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from cvauto.db.store import Store, now
from cvauto.domain.models import Archetype
from cvauto.render.draft import archetype_tailoring, build_draft, resolve_archetypes
from cvauto.render.render import render_cv
from cvauto.review import autofix
from cvauto.review.prompt import VERSION

ARCHETYPES = '/api/profile/archetypes'
QUESTIONS = [{'id': 'Q1', 'question': 'How many records went through the parser?', 'unblocks': ['W1']}]


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def test_custom_archetype_ranks_and_limits_sections_and_pins_eligible_facts():
    facts = [{'id': key, 'kind': kind, 'text': text, 'pii': pii, 'data_json': data, 'tags': []}
             for key, kind, text, pii, data in (
                 ('a-plain', 'bullet', 'Built a parser.', 'none', {}),
                 ('b-relevant', 'bullet', 'Built a streaming service.', 'none', {}),
                 ('c-pin', 'bullet', 'Built a dashboard.', 'none', {'variants': ['swe']}),
                 ('d-pin', 'bullet', 'Built a notebook.', 'none', {}),
                 ('direct', 'bullet', 'Private project.', 'direct', {}),
                 ('forbidden', 'skill', 'Prohibited library', 'none', {'comfort': 'do_not_list'}),
                 ('award', 'award', 'Earned an award.', 'none', {}),
             )]
    arch = {'data_eng': {'label': 'Data Engineering', 'keywords': ['streaming'],
                         'section_limits': {'Projects': 3, 'Awards': 0},
                         'pinned_fact_ids': ['forbidden', 'direct', 'd-pin', 'c-pin']}}
    doc = build_draft(facts, {'title': 'Intern'}, 'data_eng', archetypes=arch)
    assert [section.heading for section in doc.sections] == ['Projects']
    assert [bullet.id for bullet in doc.sections[0].bullets] == ['d-pin', 'c-pin', 'b-relevant']


def test_archetype_profile_crud_drives_drafts_and_level1(api, add_profile):
    defaults = ok(api.get(ARCHETYPES))
    assert set(defaults) == {'general', 'quant', 'swe', 'startup', 'ai-ml', 'ib'}
    custom = {'label': 'Data Engineering', 'keywords': ['parsing'], 'section_limits': {'Experience': 1},
              'pinned_fact_ids': ['work.parser']}
    updated = ok(api.put(ARCHETYPES, json={'data-eng': custom, 'quant': {'label': 'Trading Research'}}))
    assert updated['data-eng'] == Archetype.model_validate(custom | {
        'section_limits': defaults['general']['section_limits'] | {'Experience': 1},
    }).model_dump()
    assert updated['quant'] == defaults['quant'] | {'label': 'Trading Research'}
    assert ok(api.get(ARCHETYPES)) == updated
    role = ok(api.post('/api/roles', json={'company': 'Example', 'title': 'Parsing'}), 201)
    assert role['fit_l1']['recommended_variant'] == 'data-eng'
    url = f"/api/roles/{role['id']}/cv/draft"
    assert api.post(url, json={'variant': 'Data Eng'}).status_code == 422
    assert ok(api.post(url, json={'variant': 'data-eng'}), 201)['variant'] == 'data-eng'
    for body in ({'Bad': custom}, {'x' * 41: custom}, {'custom': custom | {'section_limits': {'Projects': -1}}},
                 {'custom': custom | {'section_limits': {'Projects': True}}}, {'custom': custom | {'label': ' '}},
                 {'custom': custom | {'unexpected': 'value'}}):
        assert api.put(ARCHETYPES, json=body).status_code == 422
    assert ok(api.get(ARCHETYPES)) == updated
    assert ok(api.put(ARCHETYPES, json={})) == defaults
    assert api.post(url, json={'variant': 'data-eng'}).json()['code'] == 'unknown_archetype'


def test_variant_bullets_drive_draft_ranking_and_fall_back_to_default():
    facts = [{'id': key, 'kind': 'bullet', 'text': 'Original project', 'pii': 'none', 'data_json': data, 'tags': []}
             for key, data in [('a', {'bullets': ['General parser'], 'variant_bullets': {'quant': [' ']}}),
                               ('b', {'bullets': ['General service'], 'variant_bullets': {
                                   'quant': ['Compared stochastic models', 'Documented assumptions.'],
                               }})]]
    configs = {slug: {'section_limits': {'Projects': 1}} for slug in ('general', 'quant')}
    role = {'title': 'Stochastic models intern'}
    general = build_draft(facts, role, 'general', archetypes=configs).sections[0].bullets[0]
    quant = build_draft(facts, role, 'quant', archetypes=configs).sections[0].bullets[0]
    assert (general.id, general.text) == ('a', 'General parser')
    assert (quant.id, quant.text, quant.fact_ids) == ('b', 'Compared stochastic models. Documented assumptions.', ['b'])
    assert build_draft(facts[:1], role, 'quant').sections[0].bullets[0].text == 'General parser'


def test_variant_only_block_does_not_leak_into_default_drafts():
    fact = {'id': 'project', 'kind': 'bullet', 'text': 'Compared stochastic models.', 'pii': 'none', 'tags': [],
            'data_json': {'bullets': [], 'variant_bullets': {'quant': ['Compared stochastic models.']}}}
    role = {'title': 'Research intern'}
    assert build_draft([fact], role, 'general').sections == []
    assert build_draft([fact], role, 'quant').sections[0].bullets[0].text == fact['text']


def test_archetype_positioning_defaults_and_legacy_fallback(api):
    legacy = {'positioning': 'Legacy pitch', 'targetDirection': 'Internships',
              'tailoringAngles': 'Lead with projects', 'guardrails': 'No unsupported claims'}
    ok(api.put('/api/profile/master-notes', json=legacy))
    general = ok(api.get(ARCHETYPES))['general']
    assert (general['positioning'], general['target_direction'], general['tailoring_angles'], general['guardrails']) == (
        'Legacy pitch', 'Internships', 'Lead with projects', 'No unsupported claims',
    )
    overrides = {'general': {'label': 'General', 'positioning': '', 'guardrails': 'No inflated metrics'},
                 'quant': {'label': 'Quant', 'positioning': 'Pricing research', 'guardrails': 'No live trading'},
                 'swe': {'label': 'Software', 'guardrails': 'No inflated metrics'}}
    updated = ok(api.put(ARCHETYPES, json=overrides))
    assert updated == ok(api.get(ARCHETYPES))
    assert updated['general']['positioning'] == '' and updated['general']['target_direction'] == 'Internships'
    assert resolve_archetypes(overrides)['general'].target_direction == ''
    configs = resolve_archetypes(overrides, legacy_notes=legacy)
    assert archetype_tailoring(configs, 'quant') == legacy | {
        'positioning': 'Pricing research', 'guardrails': 'No inflated metrics\nNo live trading',
    }
    for variant in ('general', 'swe', 'unknown', None):
        assert archetype_tailoring(configs, variant) == legacy | {'positioning': '', 'guardrails': 'No inflated metrics'}
    seeded = resolve_archetypes({'quant': overrides['quant']}, legacy_notes=legacy)
    assert archetype_tailoring(seeded) == legacy
    assert archetype_tailoring(seeded, 'quant')['guardrails'] == 'No unsupported claims\nNo live trading'


def test_level1_reads_legacy_archetype_keyword_formats(api):
    with api.app.state.store.transaction(write=True) as repo:
        repo.set_profile_section('archetypes', {'old-string': 'parsing', 'old-list': ['etl'],
                                               'old-config': {'keywords': 'pipelines'}})
    configs = ok(api.get(ARCHETYPES))
    assert configs['old-config']['keywords'] == ['pipelines']
    role = ok(api.post('/api/roles', json={'company': 'Example', 'title': 'Parsing', 'jd_text': 'ETL pipelines'}), 201)
    scores = role['fit_l1']['breakdown_json']['archetype_scores']
    assert [scores[key] for key in ('old-string', 'old-list', 'old-config')] == [3, 1, 1]


@pytest.fixture
def reviewed(api, add_profile, cv_doc):
    role = ok(api.post('/api/roles', json={'company': 'Example', 'title': 'Intern'}), 201)
    base = f"/api/roles/{role['id']}"
    ok(api.post(base + '/cv/draft'), 201)
    cv_doc['sections'][0]['bullets'] = [
        {'id': key, 'text': original, 'fact_ids': ['work.parser']}
        for key, original in [('safe', 'Built a Python parser.'), ('duplicate', 'Built a parser.'),
                              ('leader', 'Built a parser.'), ('documented', 'Led the parser test drive.'),
                              ('evidence', 'Built a parser.'), ('overflow', 'Built a parser.'),
                              ('unanswered', 'Built a parser.'), ('ats', 'Built a parser.')]
    ]
    cv = ok(api.put(base + '/cv/edit', json={'doc_json': cv_doc}), 200)
    store = api.app.state.store
    with store.transaction(write=True) as repo:
        repo.insert('profile_facts', id='extra', kind='experience', text='Parser sprint.',
                    data_json={'bullets': ['Managed parser testing.']}, updated_at=now())
        review = repo.insert('cv_reviews', cv_version_id=cv['id'], provider='mock', model='mock', prompt_ver=VERSION,
                             status='done', result_json={'info_questions': QUESTIONS}, created_at=now())
    return store, base, role['id'], cv, review


def add_patch(repo, review, **fields):
    return repo.insert('cv_patches', **({'review_id': review['id'], 'op': 'replace', 'target_bullet': 'safe',
                                        'new_text': 'Built and documented a Python parser.', 'fix_class': 'auto_fixable',
                                        'fixes_json': [], 'fact_ids_json': ['work.parser'], 'grounding': 'grounded'} | fields))


def test_autofix_applies_only_safe_replacements_and_reverts_exact_snapshot(api, reviewed, monkeypatch):
    store, base, role_id, cv, review = reviewed
    overflow = 'Built a parser. ' * 550
    assert render_cv(cv['doc_json']).layout.pages == cv['pages'] == 1
    render_log = []

    def render(document):
        rendered = render_cv(document)
        texts = {bullet['id']: bullet['text'] for section in document['sections'] for bullet in section['bullets']}
        if texts['overflow'] == overflow:
            assert rendered.layout.pages == 2
            render_log.append('overflow')
        if texts['ats'] == 'Built an ATS fixture.':
            assert rendered.layout.pages == 1
            render_log.append('ats')
            return replace(rendered, ats_text_ok=0)
        return rendered

    monkeypatch.setattr(autofix, 'render_cv', render)
    with store.transaction(write=True) as repo:
        safe = add_patch(repo, review)
        held = {
            add_patch(repo, review, op='delete', new_text=None)['id']: 'unsupported_op',
            add_patch(repo, review, op='insert_after')['id']: 'unsupported_op',
            add_patch(repo, review, new_text='Built a Python parser 80% faster.')['id']: 'needs_fact',
            add_patch(repo, review, fix_class='needs_user_input')['id']: 'needs_user_input',
            add_patch(repo, review, fix_class='structural')['id']: 'structural',
            add_patch(repo, review, decision='staged')['id']: 'not_pending',
            add_patch(repo, review, target_bullet='unanswered', fixes_json=['W1'])['id']: 'question_blocked',
            add_patch(repo, review, target_bullet='duplicate')['id']: 'bullet_conflict',
            add_patch(repo, review, target_bullet='duplicate', new_text='Built a Python parser.')['id']: 'bullet_conflict',
            add_patch(repo, review, target_bullet='leader', new_text='Led parser testing.')['id']: 'verb_inflation',
            add_patch(repo, review, target_bullet='overflow', new_text=overflow)['id']: 'overflow_or_ats',
            add_patch(repo, review, target_bullet='ats', new_text='Built an ATS fixture.',
                      fact_ids_json=['ats-fixture'])['id']: 'overflow_or_ats',
        }
        repo.insert('profile_facts', id='ats-fixture', kind='bullet', text='Built an ATS fixture.', updated_at=now())
        retained = add_patch(repo, review, target_bullet='documented', new_text='Led parser documentation.')
        evidenced = add_patch(repo, review, target_bullet='evidence', new_text='Managed parser testing.',
                              fact_ids_json=['extra'])
    result = ok(api.post(base + '/cv/autofix'), 201)
    updated = result['cv_version']
    assert (updated['origin'], updated['parent_id'], updated['pages'], updated['ats_text_ok']) == ('autofix', cv['id'], 1, 1)
    assert render_log == ['overflow', 'ats']
    assert result['open_questions'] == QUESTIONS
    assert [patch['id'] for patch in result['applied']] == [safe['id'], retained['id'], evidenced['id']]
    assert {item['patch_id']: item['reason'] for item in result['held']} == held
    expected = {bullet['id']: bullet['text'] for bullet in cv['doc_json']['sections'][0]['bullets']}
    expected.update(safe=safe['new_text'], documented=retained['new_text'], evidence=evidenced['new_text'])
    assert {bullet['id']: bullet['text'] for bullet in updated['doc_json']['sections'][0]['bullets']} == expected
    assert updated['doc_json']['contact'] == cv['doc_json']['contact']
    assert api.post(base + '/cv/autofix').status_code == 409
    answer = ok(api.post(base + '/info-answers', json={'question_id': 'Q1', 'answer': 'Processed 50 records.'}), 201)
    assert answer['fact']['data_json']['review_id'] == review['id']
    next_review = ok(api.post(base + '/reviews'), 201)
    assert next_review['cv_version_id'] == updated['id'] and next_review['autofix_applied'] == 0
    reverted = ok(api.post(base + '/cv/revert'), 201)
    assert (reverted['origin'], reverted['parent_id'], reverted['doc_json'], reverted['pdf_sha256']) == (
        'revert', updated['id'], cv['doc_json'], cv['pdf_sha256'])
    with store.transaction() as repo:
        assert repo.get('cv_reviews', review['id'])['autofix_applied'] == 1
        assert repo.get('cv_versions', cv['id']) == cv
        assert repo.get('cv_versions', updated['id']) == updated
        assert repo.get('cv_patches', safe['id'])['decision'] == 'autofixed'
        events = repo.all("SELECT * FROM events WHERE entity_id=? AND type IN ('cv_autofixed','cv_reverted') ORDER BY id", role_id)
        assert [event['payload_json']['cv_version_id'] for event in events] == [updated['id'], reverted['id']]
    approved = ok(api.post(base + '/approve-cp1', json={'cv_version_id': reverted['id']}), 201)
    assert api.post(base + '/cv/revert').json()['code'] == 'cv_approved'
    assert api.post(base + '/cv/autofix').status_code == 409
    with store.transaction() as repo:
        assert repo.get('applications', approved['id'])['cv_version_id'] == reverted['id']
        assert repo.latest_cv(role_id)['approved_at'] is not None
        assert repo.latest_cv(role_id)['id'] == reverted['id']


def test_autofix_empty_pass_is_once_per_done_review_and_requires_current_draft(api, reviewed):
    store, base, role_id, cv, review = reviewed
    ok(api.post(base + '/info-answers', json={'question_id': 'Q1', 'answer': 'Processed 50 records.'}), 201)
    with store.transaction(write=True) as repo:
        patch = add_patch(repo, review, fixes_json=['W1'])
        repo.update('cv_reviews', review['id'], status='running')
    assert api.post(base + '/cv/autofix').status_code == 409
    with store.transaction(write=True) as repo:
        repo.update('cv_reviews', review['id'], status='done')
        repo.update('cv_versions', cv['id'], approved_at=now())
    assert api.post(base + '/cv/autofix').json()['code'] == 'cv_approved'
    with store.transaction(write=True) as repo:
        repo.update('cv_versions', cv['id'], approved_at=None)
    result = ok(api.post(base + '/cv/autofix'), 201)
    assert result == {'cv_version': cv, 'applied': [], 'held': [{'patch_id': patch['id'], 'reason': 'question_blocked'}],
                      'open_questions': []}
    assert api.post(base + '/cv/autofix').json()['code'] == 'autofix_already_applied'
    with store.transaction(write=True) as repo:
        next_review = repo.insert('cv_reviews', cv_version_id=cv['id'], provider='mock', model='mock', prompt_ver=VERSION,
                                  status='done', result_json={'info_questions': []}, created_at=now())
        add_patch(repo, next_review)
    assert ok(api.post(base + '/cv/autofix'), 201)['cv_version']['parent_id'] == cv['id']
    with store.transaction() as repo:
        assert repo.get('cv_reviews', next_review['id'])['autofix_applied'] == 1


def test_revert_without_a_parent_is_refused(api, add_profile):
    role = ok(api.post('/api/roles', json={'company': 'Example', 'title': 'Intern'}), 201)
    base = f"/api/roles/{role['id']}/cv"
    ok(api.post(base + '/draft'), 201)
    assert api.post(base + '/revert').json()['code'] == 'cv_no_parent'


def test_review_migration_on_isolated_demo_copy(tmp_path):
    original = Path(__file__).resolve().parents[1] / 'data' / 'demo' / 'cvauto.db'
    store = Store(tmp_path / 'demo.db')
    with closing(sqlite3.connect(original.as_uri() + '?mode=ro', uri=True)) as source, \
            closing(sqlite3.connect(store.path)) as copy:
        source.backup(copy)
        # Exercise the old schema even if the checked-in demo is upgraded later.
        for table, added in {'cv_reviews': ('strict', 'autofix_applied'), 'cv_patches': ('fix_class',)}.items():
            columns = {row[1] for row in copy.execute(f'PRAGMA table_info({table})')}
            for name in columns.intersection(added):
                copy.execute(f'ALTER TABLE {table} DROP COLUMN {name}')
        old_reviews = copy.execute('SELECT id, prompt_ver, result_json FROM cv_reviews ORDER BY id').fetchall()
        old_patches = copy.execute('SELECT id, decision FROM cv_patches ORDER BY id').fetchall()
        assert old_reviews and old_patches
        copy.commit()
    store.initialize()
    with store.transaction(write=True) as repo:
        assert [(row['id'], row['prompt_ver'], row['result_json'], row['strict'], row['autofix_applied']) for row in
                repo.all('SELECT * FROM cv_reviews ORDER BY id')] == [
                    (row_id, version, json.loads(result), 0, 0) for row_id, version, result in old_reviews]
        assert [(row['id'], row['decision'], row['fix_class']) for row in repo.all('SELECT * FROM cv_patches ORDER BY id')] == [
            (*row, 'needs_user_input') for row in old_patches]
        repo.update('cv_reviews', old_reviews[0][0], strict=1, autofix_applied=1)
    store.initialize()
    with store.transaction() as repo:
        row = repo.get('cv_reviews', old_reviews[0][0])
        assert row['strict'] == row['autofix_applied'] == 1
        assert repo.connection.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert repo.connection.execute('PRAGMA foreign_key_check').fetchall() == []
        assert repo.connection.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
