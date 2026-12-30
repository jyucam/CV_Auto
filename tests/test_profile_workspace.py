import json

from chatproxy_core.backend import mock_review
from chatproxy_core.pii_guard import PIIGuard
from cvauto.domain.models import ApplicationDetails, MasterNotes
from cvauto.domain.profile import infer_tags
from cvauto.render.draft import build_draft
from cvauto.review.client import ReviewClient
from cvauto.review.verify import verify_patch


NOTES = '/api/profile/master-notes'
DETAILS = '/api/profile/application-details'
FACTS = '/api/profile/facts'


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
    details = ApplicationDetails(fullLegalName='Alex Jordan Morgan', preferredName='Alex Morgan',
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
    eligibility = ok(api.get(FACTS + '/profile.eligibility'))['data_json']
    assert eligibility == {'right_to_work_uk': 'Yes', 'right_to_work_hk': 'No', 'university': 'Northbridge University',
                           'graduation_date': '2028-06', 'grad_year': 2028}
    api.app.state.store.initialize()
    assert ok(api.get(NOTES)) == notes
    assert ok(api.get(DETAILS)) == details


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
    ok(api.put(NOTES, json={'toVerify': 'Local-only reminder', 'positioning': 'Data engineer based at 12 Sample Lane',
                            'targetDirection': 'Research internships', 'tailoringAngles': 'Lead with testing',
                            'guardrails': 'Do not repeat the contact number +852 5550 0123.'}))
    for name, comfort in [('CUDA', 'do_not_list'), ('Rust', 'learning')]:
        ok(api.post(FACTS, json={'kind': 'skill', 'text': name, 'data_json': {'name': name, 'comfort': comfort}}), 201)
    base = '/api/roles/profile-review'
    ok(api.post('/api/roles', json={'id': 'profile-review', 'company': 'Example', 'title': 'Data intern',
                                   'jd_text': '聯絡陳小明取得資料。 ' + ' / '.join(private.values())}), 201)
    cv = ok(api.post(base + '/cv/draft'), 201)['doc_json']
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
        assert context['skills'] == {'do_not_list': ['CUDA'], 'learning': ['Rust']}
        assert 'Never recommend listing a do_not_list skill' in messages[0]['content']
        return json.dumps(mock_review(cv, jd))

    monkeypatch.setattr(ReviewClient, 'complete', capture)
    assert ok(api.post(base + '/reviews'), 201)['status'] == 'done'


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
