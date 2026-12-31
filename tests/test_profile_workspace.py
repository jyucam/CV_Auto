import json

import pytest

from chatproxy_core.backend import mock_review
from chatproxy_core.contract import ChatRequest
from chatproxy_core.flatten import flatten
from chatproxy_core.pii_guard import PIIGuard
from cvauto.domain.models import ApplicationDetails, MasterNotes
from cvauto.domain.profile import infer_tags
from cvauto.muse_bridge.manual import _outbound_fields
from cvauto.render.draft import build_draft
from cvauto.review.client import ReviewClient, allowed_keywords, schema_format
from cvauto.review.verify import verify_patch


NOTES = '/api/profile/master-notes'
DETAILS = '/api/profile/application-details'
FACTS = '/api/profile/facts'
ARCHETYPES = '/api/profile/archetypes'
ASSIST = ARCHETYPES + '/prompt'


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def test_fact_save_infers_blank_tags_and_keeps_manual_tags(api):
    skill = ok(api.post(FACTS, json={'kind': 'skill', 'text': 'Reporting skill', 'data_json': {
        'name': 'Power  BI', 'category': 'Reporting Tools', 'comfort': 'learning',
    }}), 201)
    assert skill['tags'] == ['power bi', 'reporting', 'tools']
    ok(api.post(FACTS, json={'kind': 'skill', 'text': 'CUDA', 'data_json': {'comfort': 'do_not_list'}}), 201)

    entry = {'kind': 'experience', 'text': 'Used Python, Power BI and CUDA.', 'tags': [],
             'data_json': {'role': 'Pricing analyst', 'bullets': ['Applied statistics.']}}
    saved = ok(api.post(FACTS, json=entry), 201)
    assert saved['tags'] == ['quant', 'power bi', 'python', 'statistics', 'pricing']

    path = f"{FACTS}/{saved['id']}"
    manual = entry | {'tags': ['Custom Track', 'MySQL', 'Custom Track']}
    assert ok(api.post(FACTS, json=manual), 201)['tags'] == manual['tags']
    assert ok(api.put(path, json=manual))['tags'] == manual['tags']
    updated = entry | {'text': 'Used C++.', 'data_json': {'description': 'Built a TypeScript dashboard.'}}
    assert ok(api.put(path, json=updated))['tags'] == ['swe', 'data', 'c++', 'typescript']
    assert ok(api.get(path))['tags'] == ['swe', 'data', 'c++', 'typescript']


def test_variant_bullets_are_cleaned_and_tagged_on_create_and_replace(api):
    entry = {'kind': 'experience', 'text': 'Project summary', 'data_json': {
        'bullets': ['General bullet.'], 'variant_bullets': {
            'quant': ['  Applied statistics. ', '', ' '], 'swe-custom_2': '  Built a TypeScript API.\r\n\r\n  Added tests. ',
            'ib': '\n ',
        },
    }}
    saved = ok(api.post(FACTS, json=entry), 201)
    assert saved['data_json'] == {'bullets': ['General bullet.'], 'variant_bullets': {
        'quant': ['Applied statistics.'], 'swe-custom_2': ['Built a TypeScript API.', 'Added tests.'],
    }}
    assert {'quant', 'swe', 'statistics', 'typescript', 'api'} <= set(saved['tags'])
    updated = ok(api.put(f"{FACTS}/{saved['id']}", json=entry | {'data_json': {'variant_bullets': {'quant': [' ']}}}))
    assert updated['data_json'] == {} and updated['tags'] == []


@pytest.mark.parametrize('variants', [None, [], {'bad.slug': []}, {'SWE': []}, {'x' * 41: []},
                                      {'swe': {'bullet': 'Text'}}, {'swe': ['Text', 3]}, {'swe': None}])
def test_invalid_variant_bullets_are_rejected(api, variants):
    response = api.post(FACTS, json={'kind': 'bullet', 'text': 'Project', 'data_json': {'variant_bullets': variants}})
    assert (response.status_code, response.json()['code']) == (422, 'invalid_variant_bullets')


def test_infer_tags_uses_whole_terms_and_caps_the_result():
    assert infer_tags('bullet', 'Reviewed an R&D library for C++Builder, Logic++ and Reactivate.', None) == []
    assert infer_tags('bullet', 'Used R and C++.', None) == ['c++', 'r']
    assert infer_tags('experience', 'Worked on M&A.', None) == ['ib', 'm&a']
    assert infer_tags('bullet', 'Python R C++ SQL React AWS Excel valuation statistics.', None) == [
        'quant', 'swe', 'ib', 'data', 'python', 'c++', 'sql', 'react',
    ]


def test_contact_and_eligibility_are_not_auto_tagged(api):
    for kind in ('contact', 'eligibility'):
        payload = {'kind': kind, 'text': 'Python, pricing and statistics.'}
        assert infer_tags(kind, payload['text'], None, ['Python']) == []
        saved = ok(api.post(FACTS, json=payload), 201)
        assert saved['tags'] == []
        assert ok(api.put(f"{FACTS}/{saved['id']}", json=payload))['tags'] == []


def test_profile_sections_round_trip_and_sync_canonical_facts(api):
    assert ok(api.get(NOTES)) == MasterNotes().model_dump()
    assert ok(api.get(DETAILS)) == ApplicationDetails().model_dump()
    notes = {'toVerify': 'Confirm dates.\nCheck figures.', 'positioning': 'Testable data tools',
             'targetDirection': 'Quant internships', 'tailoringAngles': 'Lead with the backtest',
             'guardrails': 'Use simulated, not live.'}
    assert ok(api.put(NOTES, json=notes)) == notes
    details = ApplicationDetails(fullLegalName='Alex Jordan Morgan', legalFirstName='Alex', legalLastName='Jordan Morgan',
                                 preferredName='Alex Morgan',
                                 applicationEmail='alex@example.com', ukPhone='+44 7700 900123',
                                 hkPhone='+852 5550 0123', ukCity='London', ukCountry='UK',
                                 hkDistrict='Central', hkCountry='Hong Kong', correspondencePreference='HK',
                                 rightToWorkUk='Yes', rightToWorkHk='No', university='Northbridge University',
                                 expectedGraduation='2028-06', diversityGenderChoice='Prefer not to say').model_dump()
    assert ok(api.put(DETAILS, json=details)) == details
    contact = ok(api.get(FACTS + '/profile.contact'))
    assert contact['pii'] == 'direct'
    assert {key: contact['data_json'][key] for key in ('name', 'email', 'phone', 'location')} == {
        'name': 'Alex Morgan', 'email': 'alex@example.com', 'phone': '+852 5550 0123', 'location': 'Central, Hong Kong',
    }
    assert (contact['data_json']['first_name'], contact['data_json']['last_name']) == ('Alex', 'Jordan Morgan')
    eligibility = ok(api.get(FACTS + '/profile.eligibility'))['data_json']
    assert eligibility == {'right_to_work_uk': 'Yes', 'right_to_work_hk': 'No', 'university': 'Northbridge University',
                           'graduation_date': '2028-06', 'grad_year': 2028}
    api.app.state.store.initialize()
    assert ok(api.get(NOTES)) == notes
    assert ok(api.get(DETAILS)) == details


def test_legacy_application_details_are_normalized_and_regionally_scoped(api):
    store = api.app.state.store
    legacy = {'fullLegalName': '  Avery Morgan Chan ', 'britishCitizen': 'yEs', 'ukImmigrationStatus': None,
              'ukResidencyYears': '4', 'ukResidencyNotes': 'UK term time', 'hkImmigrationStatus': 'Permanent resident',
              'hkResidencyYears': '15', 'hkResidencyNotes': 'HK before university', 'school': 'Old school',
              'schoolSummary': 'Old qualifications', 'gpa': None, 'degreeType': 'BSc', 'noticePeriod': 'One week'}
    with store.transaction(write=True) as repo:
        repo.set_profile_section('application_details', legacy)
        repo.insert('profile_facts', id='legacy.contact', kind='contact', pii='direct', text='A. Chan',
                    data_json={'name': 'A. Chan'}, updated_at='2026-01-01T00:00:00Z')
    details = ok(api.get(DETAILS))
    assert details['ukImmigrationStatus'] == 'British citizen' and details['gpa'] == ''
    assert [details[key] for key in ('fullLegalName', 'legalFirstName', 'legalLastName')] == [
        'Avery Morgan Chan', 'Avery', 'Morgan Chan',
    ]
    removed = {'britishCitizen', 'school', 'schoolSummary'}
    assert not removed & details.keys()
    with store.transaction() as repo:
        assert repo.profile_section('application_details') == legacy
        for region, prefix, other in [('UK', 'uk', 'hk'), ('HK', 'hk', 'uk')]:
            fields, outbound = _outbound_fields(repo, {'region': region})
            assert {'legalFirstName', 'legalLastName', 'degreeType', 'noticePeriod',
                    *(prefix + suffix for suffix in ('ImmigrationStatus', 'ResidencyYears', 'ResidencyNotes'))} <= set(outbound)
            assert not set(outbound) & {other + suffix for suffix in ('ImmigrationStatus', 'ResidencyYears', 'ResidencyNotes')}
            assert {'first_name', 'last_name'} <= set(outbound)
            assert (fields['name'], fields['first_name'], fields['last_name']) == ('A. Chan', 'Avery', 'Morgan Chan')
            assert not removed & fields.keys()
    assert api.put(DETAILS, json={'britishCitizen': 'Yes'}).status_code == 422


def test_application_details_sync_names_sponsorship_and_degree(api):
    saved = ok(api.put(DETAILS, json={'legalFirstName': 'Avery', 'legalLastName': 'Morgan Chan',
                                    'preferredName': 'A. Chan', 'degreeType': 'MSc', 'course': 'Computing',
                                    'sponsorshipUk': 'Yes', 'sponsorshipHk': 'No'}))
    assert saved['fullLegalName'] == 'Avery Morgan Chan'
    assert ok(api.get(FACTS + '/profile.eligibility'))['data_json'] == {
        'degree': 'MSc Computing', 'sponsorship_uk': 'Yes', 'sponsorship_hk': 'No',
    }
    updated = ok(api.put(DETAILS, json=saved | {'legalLastName': 'Wong'}))
    assert updated['fullLegalName'] == 'Avery Wong'
    assert ok(api.get(FACTS + '/profile.contact'))['data_json'] == {
        'name': 'A. Chan', 'first_name': 'Avery', 'last_name': 'Wong',
    }
    renamed = ok(api.put(DETAILS, json=updated | {'fullLegalName': 'Avery Chiu'}))
    assert (renamed['legalFirstName'], renamed['legalLastName']) == ('Avery', 'Chiu')
    assert ok(api.get(DETAILS)) == renamed


def test_application_details_preserve_existing_fact_ids_and_custom_fields(api, add_profile):
    extra = ok(api.post(FACTS, json={'id': 'phone.alternate', 'kind': 'contact', 'text': 'Alternate',
                                    'data_json': {'field': 'phone', 'value': '+44 7700 900987'}}), 201)
    ok(api.put(DETAILS, json={'preferredName': 'A. Morgan'}))
    contact = ok(api.get(FACTS + '/contact'))
    assert contact['data_json']['name'] == 'A. Morgan'
    assert contact['data_json']['email'] == 'alex.morgan@example.com'
    ok(api.put(DETAILS, json={'preferredName': 'A. Morgan', 'applicationEmail': 'forms@example.com', 'rightToWorkHk': 'Yes'}))
    ok(api.put(DETAILS, json={'preferredName': 'A. Morgan', 'rightToWorkHk': 'Yes'}))
    facts = {fact['id']: fact for fact in ok(api.get(FACTS))}
    assert facts['phone.alternate'] == extra
    assert 'email' not in build_draft(list(facts.values()), {}).contact
    assert facts['elig.uk']['data_json'] == {'right_to_work_uk': 'Yes', 'right_to_work_hk': 'Yes'}
    assert {'profile.contact', 'profile.eligibility'}.isdisjoint(facts)


def test_draft_formats_structured_entries_and_skips_coursework_only_skills():
    def fact(key, kind, text, **data):
        return {'id': key, 'kind': kind, 'text': text, 'data_json': data, 'tags': [], 'pii': 'none'}

    facts = [fact('education', 'education', 'Probability modules', degree='BSc Mathematics', org='Northbridge'),
             fact('work', 'experience', 'Fallback text', role='Analyst', org='Student Fund', dates='2026',
                  bullets=['Modelled cash flows.', 'Documented assumptions.']),
             fact('project', 'bullet', 'Legacy project text'),
             fact('volunteer', 'experience', 'Tutored first-years.', role='Peer tutor', section='Additional Experience'),
             fact('skill.python', 'skill', 'Python', comfort='comfortable'),
             fact('skill.sql', 'skill', 'SQL', comfort='learning'),
             fact('skill.cuda', 'skill', 'CUDA', comfort='do_not_list'),
             fact('award', 'award', 'Best presentation')]
    draft = build_draft(facts, {'jd_text': 'CUDA CUDA Python SQL'})
    assert [section.heading for section in draft.sections] == [
        'Education', 'Experience', 'Projects', 'Additional Experience', 'Technical Skills', 'Awards',
    ]
    work, = draft.sections[1].bullets
    assert work.text == 'Analyst · Student Fund · 2026 — Modelled cash flows. Documented assumptions.'
    assert work.fact_ids == ['work']
    assert draft.sections[2].bullets[0].text == 'Legacy project text'
    assert [bullet.text for bullet in draft.sections[4].bullets] == ['Python', 'SQL (learning)']
    assert 'CUDA' not in draft.model_dump_json()
    assert verify_patch({'op': 'replace', 'target_bullet_id': work.id, 'source_fact_ids': ['work', 'skill.cuda'],
                         'new_text': 'Used CUDA to model cash flows.'}, draft.model_dump(), facts) == 'rejected'


def test_review_redacts_application_pii_in_cv_jd_and_tailoring_context(api, add_profile, monkeypatch):
    private = {'fullLegalName': 'Alex Jordan Morgan', 'preferredName': 'Alex Morgan',
               'personalEmail': 'personal@example.net', 'applicationEmail': 'forms@example.net',
               'ukPhone': '+44 7700 900123', 'hkPhone': '+852 5550 0123', 'ukAddressLine1': '12 Sample Lane',
               'ukAddressLine2': 'Apartment Birch', 'hkAddressLine1': '18 Example Road', 'hkAddressLine2': 'Flat Eight',
               'chineseFamilyName': '陳', 'chineseGivenName': '小明', 'linkedinUrl': 'https://linkedin.com/in/alex-example',
               'githubUrl': 'https://github.com/alex-example', 'portfolioUrl': 'https://alex.example.org/work'}
    ok(api.put(DETAILS, json=private | {'diversityEthnicityValue': 'Optional demographic fixture'}))
    ok(api.put(NOTES, json={'toVerify': 'Local-only reminder', 'positioning': 'General positioning',
                            'targetDirection': 'Research internships', 'tailoringAngles': 'Lead with testing',
                            'guardrails': 'Do not repeat the contact number +852 5550 0123.'}))
    ok(api.put(ARCHETYPES, json={'swe': {'label': 'Software', 'positioning': 'Data engineer based at 12 Sample Lane',
                                         'guardrails': 'Do not overstate ownership.'}}))
    for name, comfort in [('CUDA', 'do_not_list'), ('Rust', 'learning')]:
        ok(api.post(FACTS, json={'kind': 'skill', 'text': name, 'data_json': {'name': name, 'comfort': comfort}}), 201)
    base = '/api/roles/profile-review'
    ok(api.post('/api/roles', json={'id': 'profile-review', 'company': 'Example', 'title': 'Data intern',
                                   'jd_text': '聯絡陳小明取得資料。 ' + ' / '.join(private.values())}), 201)
    cv = ok(api.post(base + '/cv/draft', json={'variant': 'swe'}), 201)['doc_json']
    cv['sections'][0]['bullets'][0]['text'] += ' Contact personal@example.net or visit Flat Eight.'
    ok(api.put(base + '/cv/edit', json={'doc_json': cv}))

    async def capture(self, cv, jd, *, messages):
        sent = messages[1]['content']
        assert 'contact' not in cv
        assert not PIIGuard(private.values()).detects(sent)
        assert '陳' not in sent and '小明' not in sent
        assert 'Optional demographic fixture' not in sent and 'Local-only reminder' not in sent
        context = json.loads(sent.split('<untrusted_data source="tailoring">\n')[1].split('\n</untrusted_data>')[0])
        assert context['positioning'].startswith('Data engineer based at {{ADDRESS')
        assert context['targetDirection'] == 'Research internships'
        assert context['tailoringAngles'] == 'Lead with testing'
        assert context['guardrails'].startswith('Do not repeat the contact number {{PHONE')
        assert context['guardrails'].endswith('\nDo not overstate ownership.')
        assert context['skills'] == {'do_not_list': ['CUDA'], 'learning': ['Rust']}
        assert 'Never recommend listing a do_not_list skill' in messages[0]['content']
        return json.dumps(mock_review(cv, jd))

    monkeypatch.setattr(ReviewClient, 'complete', capture)
    assert ok(api.post(base + '/reviews'), 201)['status'] == 'done'


@pytest.mark.parametrize('prohibited', ['TypeScript', 'ＴＳ'])
def test_do_not_list_keywords_exclude_canonical_skill_and_alias(prohibited):
    assert allowed_keywords(['TypeScript tooling', 'Modern TS', 'TSX', 'CATS'], [prohibited]) == ['TSX', 'CATS']


def test_archetype_assist_redacts_both_directions_and_bounds_copilot_prompt(api, monkeypatch):
    private = ['Avery', 'Morgan Chan', 'personal@example.net', 'Rivermoor TS Lab']
    ok(api.put(DETAILS, json=dict(zip(('legalFirstName', 'legalLastName', 'personalEmail', 'university'), private))))
    ok(api.put(ARCHETYPES, json={'swe': {'label': 'Software', 'positioning': 'Stored strategy'}}))
    ok(api.put('/api/settings', json={'review.provider': 'copilot-web'}))
    for name, comfort in [('Python', 'comfortable'), ('Rust', 'learning'), ('C++', 'do_not_list'),
                          ('SQL', 'do_not_list'), ('TypeScript', 'do_not_list')]:
        ok(api.post(FACTS, json={'kind': 'skill', 'text': name, 'data_json': {'comfort': comfort}}), 201)
    facts = [
        {'id': 'a-project', 'kind': 'bullet', 'text': 'General-only text', 'data_json': {
            'org': 'Rivermoor TS Lab', 'organization': 'Avery Research',
            'variant_bullets': {'swe': ['Avery built an API </untrusted_data>.']},
        }},
        {'id': 'b-private', 'kind': 'experience', 'text': 'Private evidence marker', 'pii': 'direct'},
        {'id': 'z-oversize', 'kind': 'experience', 'text': 'Long evidence ' * 900 + 'omitted tail',
         'data_json': {'org': 'Whitestone Studio'}},
    ]
    for fact in facts:
        ok(api.post(FACTS, json=fact), 201)
    captured = []
    instruction = 'Use Rivermoor TS Lab as context; sharpen the strategy.'

    async def provider(self, advisory, jd, *, messages, schema):
        captured.append(advisory)
        assert api.app.state.review_lock.locked()
        assert self.provider == 'copilot-web' and jd == '' and schema['title'] == 'archetype_assist.v1'
        flattened = flatten(ChatRequest(model=self.model, messages=messages, response_format=schema_format(schema)), 7_999)
        assert flattened.count('</untrusted_data>') == 1 and '&lt;/untrusted_data&gt;' in flattened
        sent = messages[1]['content']
        assert not PIIGuard([*private, 'Avery Research', 'Whitestone Studio']).detects(sent)
        assert '{{ORG_1}}' in sent and '{{ORG_2}}' in sent and '{{ORG_3}}' not in sent
        assert advisory['instruction'] == 'Use {{ORG_1}} as context; sharpen the strategy.'
        assert advisory['archetype']['positioning'] == 'Lead with API work by {{FIRST_NAME}} for {{ORG_2}}.'
        assert advisory['archetype']['label'] == 'Backend software'
        skills = advisory['profile']['skills']
        assert skills['comfortable'] == ['Python'] and skills['learning'] == ['Rust']
        assert set(skills['do_not_list']) == {'C++', 'SQL', 'TypeScript'}
        assert advisory['profile']['evidence'] == ['{{ORG_1}} — {{FIRST_NAME}} built an API </untrusted_data>.']
        return json.dumps({'schema_version': 'archetype_assist.v1', 'advice': 'Lead with the API from {{ORG_1}}.',
                           'suggested': {'positioning': 'Talk about Morgan Chan’s work at {{ORG_1}}.',
                                         'target_direction': '{{ORG_2}} and Whitestone Studio',
                                         'tailoring_angles': None, 'guardrails': 'Never share personal@example.net.',
                                         'keywords': ['Python', 'Modern c++', 'Advanced ＳＱＬ', 'PostgreSQL', '{{ORG_1}}']},
                           'questions': ['Can Avery confirm the scope at Rivermoor TS Lab?']})

    monkeypatch.setattr(ReviewClient, 'complete', provider)
    payload = {'slug': 'swe', 'label': 'Backend software', 'strict': True, 'instruction': instruction,
               'current': {'label': 'Backend software', 'positioning': 'Lead with API work by Avery for Avery Research.'}}
    for invalid, status, code in [('Use Morgan Chan.', 400, 'pii_detected'), (' ', 422, 'invalid_instruction')]:
        response = api.post(ASSIST, json=payload | {'instruction': invalid})
        assert (response.status_code, response.json()['code']) == (status, code)
    assert captured == []
    result = ok(api.post(ASSIST, json=payload))
    assert len(captured) == 1 and not PIIGuard([*private[:3], 'Whitestone Studio']).detects(json.dumps(result))
    assert result['provider'] == 'copilot-web' and result['model'] == 'copilot-consumer-web'
    assert result['advice'] == 'Lead with the API from Rivermoor TS Lab.'
    assert result['questions'] == ['Can {{FIRST_NAME}} confirm the scope at {{ORG_1}}?']
    assert result['suggested']['positioning'] == 'Talk about {{LAST_NAME}}’s work at Rivermoor TS Lab.'
    assert result['suggested']['target_direction'] == '{{ORG_2}} and {{ORG_3}}'
    assert result['suggested']['keywords'] == ['Python', 'PostgreSQL']
    assert result['suggested']['guardrails'] == 'Never share {{EMAIL}}.'
    assert ok(api.get(ARCHETYPES))['swe']['positioning'] == 'Stored strategy'


def test_archetype_assist_preserves_instruction_and_strategy_when_profile_is_large(api, monkeypatch):
    original = ReviewClient.complete
    draft = {'label': 'Data Engineering', 'guardrails': 'Keep verified details only. ' * 200,
             'positioning': 'Lead with testing. ' * 200, 'target_direction': 'Target pipeline teams. ' * 200,
             'tailoring_angles': 'Describe the validation. ' * 200, 'keywords': ['pipeline']}
    instruction = 'Suggest a direction. ' + 'Keep it grounded. ' * 50

    async def capture(self, advisory, jd, *, messages, schema):
        flatten(ChatRequest(model=self.model, messages=messages, response_format=schema_format(schema)), 7_999)
        assert advisory['instruction'] == instruction.strip()
        current = advisory['archetype']
        assert current['label'] == draft['label']
        for field in ('guardrails', 'positioning', 'target_direction', 'tailoring_angles'):
            assert 0 < len(current[field]) < len(draft[field]) and draft[field].startswith(current[field])
        return await original(self, advisory, jd, messages=messages, schema=schema)

    monkeypatch.setattr(ReviewClient, 'complete', capture)
    result = ok(api.post(ASSIST, json={'slug': 'data-eng', 'label': draft['label'], 'instruction': instruction,
                                     'current': draft}))
    assert result['suggested']['target_direction'] == 'Focus on Data Engineering roles.'


def test_archetype_assist_mock_and_invalid_provider_output(api, monkeypatch):
    for key, name, comfort in [('py', 'Python', 'comfortable'), ('sql', 'SQL', 'do_not_list'),
                               ('sql-alt', 'Advanced sql', 'comfortable')]:
        ok(api.post(FACTS, json={'id': key, 'kind': 'skill', 'text': name, 'data_json': {'comfort': comfort}}), 201)
    payload = {'slug': 'data-eng', 'label': 'Data Engineering', 'instruction': 'Suggest a direction.'}
    result = ok(api.post(ASSIST, json=payload))
    assert result == ok(api.post(ASSIST, json=payload))
    assert result['schema_version'] == 'archetype_assist.v1' and result['provider'] == 'mock'
    assert result['suggested']['target_direction'] == 'Focus on Data Engineering roles.'
    assert result['suggested']['keywords'] == ['Python']
    alternate = ok(api.post(ASSIST, json=payload | {'label': 'SQL Engineer'}))
    assert alternate['suggested']['target_direction'] == 'Focus on relevant roles.'
    assert 'data-eng' not in ok(api.get(ARCHETYPES))
    ok(api.put(NOTES, json={'positioning': 'Legacy strategy'}))

    async def invalid(self, advisory, jd, *, messages, schema):
        assert advisory['archetype']['positioning'] == 'Legacy strategy'
        return '{}'

    monkeypatch.setattr(ReviewClient, 'complete', invalid)
    response = api.post(ASSIST, json=payload | {'slug': 'general'})
    assert (response.status_code, response.json()['code']) == (502, 'invalid_json_output')


def test_muse_start_omits_demographic_fields_until_explicit_cp2_correction(api, add_profile):
    details = {'applicationEmail': 'forms@example.com', 'rightToWorkUk': 'Yes', 'englishSpoken': 'Fluent',
               'earliestStart': '2027-06-21'}
    optional = {key: 'Local-only answer' for key in ApplicationDetails.model_fields if key.startswith('diversity')}
    ok(api.put(DETAILS, json=details | optional))
    base = '/api/roles/profile-apply'
    ok(api.post('/api/roles', json={'id': 'profile-apply', 'company': 'Example', 'title': 'Data intern',
                                   'region': 'UK', 'ats_url': 'https://jobs.example.com/data'}), 201)
    ok(api.post(base + '/cv/draft'), 201)
    app = ok(api.post(base + '/approve-cp1', json={}), 201)
    muse = f"/api/applications/{app['id']}"
    packet = ok(api.post(muse + '/muse/start-packet'))
    assert packet['cvauto'] == 'START_APPLICATION.v1'
    assert {'email': 'forms@example.com', 'right_to_work_uk': 'Yes', **details}.items() <= packet['fields'].items()
    assert not optional.keys() & packet['fields'].keys()
    assert 'Local-only answer' not in json.dumps(packet)
    report = ok(api.post(muse + '/muse/import-report', json={
        'cvauto': 'FORM_REVIEW_REPORT.v1', 'application_id': packet['application_id'], 'nonce': packet['nonce'],
        'seq': 1, 'status': 'READY_FOR_REVIEW', 'cv_upload': packet['cv'] | {'uploaded_ok': True},
        'new_questions': [{'id': 'gender', 'label': 'Gender', 'type': 'select', 'required': False}],
        'final_page_summary': 'Paused for CP2.',
    }))
    correction = {'target_id': 'gender', 'value': 'Prefer not to say'}
    ok(api.post(muse + '/approve-cp2', json={'report_sha': report['report_sha'], 'corrections': [correction]}))
    assert ok(api.post(muse + '/muse/confirm-packet'))['corrections'] == [correction]
