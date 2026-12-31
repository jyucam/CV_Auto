from datetime import UTC, date, datetime, timedelta

from chatproxy_core.backend import mock_review
from cvauto.db.store import DomainError, Store, canonical_json, now
from cvauto.domain.derive import counts
from cvauto.domain.fsm import Event, transition_role
from cvauto.domain.models import ApplicationDetails, MasterNotes, NewRole
from cvauto.domain.profile import save_application_details
from cvauto.domain.roles import create_role, draft_role
from cvauto.muse_bridge import manual
from cvauto.muse_bridge.schemas import CP1, CP2
from cvauto.review.prompt import VERSION
from cvauto.review.service import prepare_result
from cvauto.review.tokenize import Redaction


DEMO_NOTES = MasterNotes(
    toVerify='Confirm summer exam dates.\nCheck whether the replay benchmark is reproducible on a fresh run.',
    positioning='Mathematics and computing student who builds small, testable data tools.',
    targetDirection='Prioritise quant research, data engineering and software internships in the UK and Hong Kong.',
    tailoringAngles='For quant roles, lead with the pricing tool and backtest. For software roles, lead with the data dashboard.',
    guardrails='Call the replay benchmark simulated. Do not present coursework as professional experience.',
)
DEMO_ARCHETYPES = {
    'general': {
        'positioning': 'Mathematics and computing student who builds small, testable data tools.',
        'target_direction': 'Seek UK and Hong Kong internships where technical work supports a concrete decision.',
        'tailoring_angles': 'Lead with one project, the problem it addressed, and how the result was checked.',
        'guardrails': 'Describe the replay benchmark as simulated. Distinguish student projects from professional work.',
    },
    'quant': {
        'positioning': 'Mathematics student who tests pricing and portfolio ideas on public or simulated data.',
        'target_direction': 'Target quant research and markets risk internships that value Python and probability.',
        'tailoring_angles': 'Lead with the pricing replay; use the portfolio comparison to show how baselines inform conclusions.',
        'guardrails': 'Do not imply live trading, alpha generation, or production model responsibility.',
    },
    'swe': {
        'positioning': 'Computing student who builds practical tools across TypeScript, Python, and SQL.',
        'target_direction': 'Target backend and full-stack software engineering internships on data-heavy teams.',
        'tailoring_angles': 'Lead with the dashboard and how its API and SQL queries support repeatable reporting.',
        'guardrails': 'Do not claim production scale or team ownership for the personal dashboard.',
    },
    'ib': {
        'positioning': 'Mathematics student with hands-on Excel scenario modelling for a student investment fund.',
        'target_direction': 'Explore investment banking summer analyst programmes with exposure to sector research and valuation.',
        'tailoring_angles': 'Lead with cash-flow scenarios and how documented assumptions made comparisons easier.',
        'guardrails': 'Do not imply deal execution, client advisory work, or ownership of investment decisions.',
    },
}
DEMO_DETAILS = ApplicationDetails(
    fullLegalName='Alex Jordan Morgan', legalFirstName='Alex', legalLastName='Jordan Morgan',
    preferredName='Alex Morgan', chineseFamilyName='陳', chineseGivenName='曉明',
    applicationEmail='alex.morgan@example.com', personalEmail='alex.personal@example.net',
    ukPhone='+44 7700 900123', hkPhone='+852 5550 0123', portfolioUrl='https://alex-morgan.example.org',
    ukAddressLine1='12 Sample Lane', ukCity='London', ukCountry='UK', ukPostcode='ZZ1 1ZZ',
    hkAddressLine1='Flat 8, 18 Example Road', hkDistrict='Central and Western', hkRegion='Hong Kong Island',
    hkCountry='Hong Kong', correspondencePreference='UK',
    citizenships='British', ukImmigrationStatus='British citizen', ukResidencyYears='4',
    ukResidencyNotes='Living in the UK during term time.',
    hkImmigrationStatus='Hong Kong Permanent Resident (HKPR)', hkResidencyYears='15',
    hkResidencyNotes='Lived in Hong Kong before starting university in the UK.',
    rightToWorkUk='Yes', rightToWorkHk='Yes', sponsorshipUk='No', sponsorshipHk='No',
    university='Northbridge University', degreeType='BSc', course='Mathematics and Computing',
    currentYear='Year 2', courseStart='2025-09', expectedGraduation='2028-06',
    predictedClassification='First-class honours (1st)', gpa='3.8 / 4.0',
    englishSpoken='Native or bilingual', englishWritten='Native or bilingual',
    cantoneseSpoken='Fluent', cantoneseWritten='Professional', mandarinSpoken='Conversational', chineseWritten='Professional',
    earliestStart='2027-06-21', latestEnd='2027-09-17', noticePeriod='2 weeks', relocationUk='Yes', relocationHk='Yes',
    examConstraints='Available after summer exams in June.',
)
DEMO_ENTRIES = (
    ('alex.edu', 'education', 'Modules include probability and algorithms.',
     {'org': 'Northbridge University', 'degree': 'BSc Mathematics and Computing', 'dates': '2025–2028',
      'grade': 'Predicted First'}, ['statistics']),
    ('alex.exp.pricing', 'experience', 'Built a Python pricing tool and reduced simulated replay time by 18%; documented edge cases.',
     {'role': 'Research contributor', 'org': 'Northbridge Analytics Society', 'dates': '2026', 'location': 'London',
      'variant_bullets': {
          'quant': ['Built a Python pricing tool and documented edge cases in its simulated replay'],
          'swe': ['Built a Python pricing tool that cut simulated replay time by 18% and documented edge cases'],
      }}, ['python', 'quant', 'statistics']),
    ('alex.exp.reporting', 'experience', 'Modelled cash-flow scenarios in Excel for a student investment fund.',
     {'role': 'Student analyst', 'org': 'Northbridge Investment Fund', 'dates': '2025–2026'}, ['excel', 'ib', 'markets']),
    ('alex.projects.pipeline', 'bullet', 'Developed a TypeScript dashboard with a Python API and SQL-backed activity reports.',
     {'title': 'Activity dashboard', 'context': 'Personal project', 'dates': '2026', 'variant_bullets': {
         'quant': ['Used SQL-backed activity reports to compare aggregate activity across reporting periods'],
         'swe': ['Built a TypeScript dashboard backed by a Python API', 'Used SQL queries to generate activity reports'],
     }}, ['typescript', 'python', 'swe', 'sql']),
    ('alex.projects.backtest', 'bullet', 'Compared baseline and risk-adjusted portfolio strategies on public market data.',
     {'title': 'Portfolio backtest', 'context': 'Independent study', 'dates': '2026'}, ['quant', 'markets']),
    ('alex.volunteer', 'experience', 'Ran weekly maths problem-solving sessions for first-year students.',
     {'role': 'Peer tutor', 'org': 'Northbridge Maths Society', 'dates': '2025–2026', 'section': 'Additional Experience'}, ['mentoring']),
    ('alex.award', 'award', 'Recognised for a team presentation on noisy time series.',
     {'title': 'Best student presentation', 'issuer': 'Northbridge Data Showcase', 'date': '2026'}, ['statistics']),
)
DEMO_SKILLS = (
    ('python', 'Python', 'Programming', 'comfortable', 'Pricing tools and data pipelines.'),
    ('typescript', 'TypeScript', 'Programming', 'comfortable', 'Built a reporting dashboard.'),
    ('cpp', 'C++', 'Programming', 'do_not_list', 'Introductory coursework only.'),
    ('sql', 'SQL', 'Quant & Data', 'comfortable', 'Joins and reporting queries.'),
    ('statistics', 'Statistical modelling', 'Quant & Data', 'learning', 'Practising model validation on public datasets.'),
    ('excel', 'Excel', 'Tools', 'comfortable', 'Cash-flow and scenario models.'),
    ('git', 'Git', 'Tools', 'comfortable', ''),
    ('docker', 'Docker', 'Tools', 'learning', 'Used for local development.'),
)
DEMO_ROLES = (
    ('demo-thames-data', 'Thames Data Lab', 'Data Engineering Internship', 'UK', 'London',
     'Build data pipelines using Python and SQL. Write focused tests for ingestion services.', 80),
    ('demo-harbour-risk', 'Harbour Meridian', 'Markets Risk Summer Internship', 'HK', 'Central',
     'Support markets research and prepare scenario analysis with Excel and Python.', 83),
    ('demo-london-quant', 'Limehouse Capital', 'Quant Research Summer Intern', 'UK', 'London',
     'Build Python research tools and use statistics to evaluate trading strategies.', 91),
    ('demo-hk-swe', 'Peakline Systems', 'Software Engineering Intern', 'HK', 'Kowloon',
     'Develop TypeScript dashboards, build APIs and write SQL for analytics.', 86),
    ('demo-ib-review', 'Clerkenwell Partners', 'Investment Banking Summer Analyst', 'UK', 'London',
     'Help prepare valuations in Excel, compare comparable companies and research M&A sectors.', 78),
    ('demo-ops-submitted', 'Victoria Harbour Research', 'Portfolio Operations Intern', 'HK', 'Central',
     'Reconcile trading data, support portfolio reporting and write Python scripts.', 77),
    ('demo-archived', 'West Quay Consulting', 'Business Analyst Summer Internship', 'UK', 'Bristol',
     'Prepare market research and summarise findings for a client team.', 59),
)


def seed_demo(store: Store) -> dict:
    with store.transaction(write=True) as repo:
        if repo.one("SELECT id FROM events WHERE entity = 'seed' AND type = 'demo_created'"):
            return {'seeded': False, **counts(repo)}
        if any(repo.one(f'SELECT 1 FROM {table} LIMIT 1') for table in ('profile_facts', 'profile_sections', 'roles', 'answer_bank')):
            raise DomainError('Seed the fictional demo into an empty database to keep it separate from real data.')
        save_application_details(repo, DEMO_DETAILS.model_dump())
        repo.set_profile_section('master_notes', DEMO_NOTES.model_dump())
        repo.set_profile_section('archetypes', DEMO_ARCHETYPES)
        for key, kind, text, data, tags in DEMO_ENTRIES:
            repo.insert('profile_facts', id=key, kind=kind, text=text, data_json=data | {'bullets': [text]},
                        tags=tags, updated_at=now())
        for key, name, category, comfort, note in DEMO_SKILLS:
            repo.insert('profile_facts', id=f'alex.skill.{key}', kind='skill', text=name, updated_at=now(), tags=[key],
                        data_json={'name': name, 'category': category, 'comfort': comfort, 'note': note})
        repo.insert('answer_bank', canonical_q='What is your expected graduation year?', answer='2028',
                    kind='factual', region='ANY', fact_ids_json=['alex.edu'], approved_at=now())
        repo.insert('answer_bank', canonical_q='Do you have the right to work in Hong Kong?', answer='Yes',
                    kind='eligibility', region='HK', fact_ids_json=['profile.eligibility'], sensitive=1, approved_at=now())
        for index, (key, company, title, region, location, jd, fit) in enumerate(DEMO_ROLES):
            create_role(repo, NewRole(id=key, company=company, title=title, region=region, location=location,
                                     ats_url=f'https://jobs.example.com/{key}', jd_text=jd, fit_total=fit,
                                     deadline_at=(date.today() + timedelta(days=21 + index * 9)).isoformat(),
                                     stage='SHORTLIST' if index == 1 else 'INBOX'))
            if index in (2, 3, 4, 5):
                variant = {2: 'quant', 3: 'swe', 4: 'ib', 5: 'general'}[index]
                cv = draft_role(repo, store, key, variant)
            if index in (2, 3):
                facts = repo.facts()
                redaction = Redaction.from_cv(cv['doc_json'], facts, application_details=DEMO_DETAILS.model_dump())
                output = mock_review(redaction.redact_cv(cv['doc_json']), jd)
                if index == 3:
                    output['patch_proposals'][0].update(new_text='Cut reporting time by 42%.', fixes=['W2'],
                                                        fix_class='needs_user_input')
                result, patches = prepare_result(canonical_json(output), cv, facts, redaction)
                review = repo.insert('cv_reviews', cv_version_id=cv['id'], provider='mock', model='cvauto-review-mock',
                                     prompt_ver=VERSION, status='done', cv_fit_score=result['cv_fit_score'],
                                     result_json=result, created_at=now())
                for patch in patches:
                    repo.insert('cv_patches', review_id=review['id'], **patch)
            if index in (4, 5):
                app = manual.approve_cp1(repo, store, key, CP1())
                packet = manual.start_packet(repo, store, app['id'])
                report = manual.import_report(repo, app['id'], {
                    'cvauto': 'FORM_REVIEW_REPORT.v1', 'application_id': packet['application_id'], 'nonce': packet['nonce'],
                    'seq': 1, 'status': 'READY_FOR_REVIEW', 'cv_upload': packet['cv'] | {'uploaded_ok': True},
                    'fields': [{'label': 'Graduation Year', 'value': '2028', 'source': 'packet', 'confidence': 'high'}],
                    'final_page_summary': 'Demo only: paused on the final review page before Submit.',
                })
                if index == 5:
                    manual.approve_cp2(repo, app['id'], CP2(report_sha=report['report_sha']))
                    confirm = manual.confirm_packet(repo, app['id'])
                    manual.import_receipt(repo, store, app['id'], {
                        'cvauto': 'SUBMISSION_RECEIPT.v1', 'application_id': confirm['application_id'],
                        'nonce': confirm['nonce'], 'status': 'SUBMITTED', 'confirmation_ref': 'DEMO-2028-0001',
                        'submitted_at': datetime.now(UTC).isoformat(), 'receipt_summary': 'Fictional demo confirmation.',
                    })
            if index == 6:
                transition_role(repo, key, Event.ARCHIVE, reason='Location not suitable')
        repo.event('seed', 'demo', 'demo_created', candidate='Alex Morgan', fictional=True)
        return {'seeded': True, **counts(repo)}
