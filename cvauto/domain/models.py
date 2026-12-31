import re
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Stage(StrEnum):
    INBOX = 'INBOX'
    SHORTLIST = 'SHORTLIST'
    TAILORING = 'TAILORING'
    CV_REVIEW = 'CV_REVIEW'
    READY_TO_APPLY = 'READY_TO_APPLY'
    APPLYING = 'APPLYING'
    APPLY_BLOCKED = 'APPLY_BLOCKED'
    PRESUBMIT_REVIEW = 'PRESUBMIT_REVIEW'
    SUBMITTING = 'SUBMITTING'
    OUTCOME_UNKNOWN = 'OUTCOME_UNKNOWN'
    SUBMITTED = 'SUBMITTED'
    TRACKING = 'TRACKING'
    CLOSED = 'CLOSED'
    ARCHIVED = 'ARCHIVED'


Region = Literal['UK', 'HK', 'OTHER']
SourceKind = Literal['greenhouse', 'lever', 'ashby', 'smartrecruiters', 'workable', 'hn_hiring', 'rss', 'json_feed']
VARIANT_PATTERN = r'^[a-z0-9][a-z0-9_-]{0,39}$'
Variant = Annotated[str, Field(pattern=VARIANT_PATTERN)]
PII = Literal['none', 'quasi', 'direct']
AccountPolicy = Literal['none', 'existing', 'create_allowed']
AuthStrategy = Literal['none', 'human_password_manager', 'human_passwordless', 'muse_secure_store']
BlockerCode = Literal['account_signup_required', 'account_login_required', 'email_verification_required',
                      'mfa_required', 'captcha_required', 'unsupported_form', 'upload_failed', 'other']

_CREDENTIAL = (r'passwords?|pass[\W_]*codes?|pin|otp|mfa|totp|secrets?|recovery[\W_]*codes?|'
               r'master[\W_]*password|vault[\W_]*key|api[\W_]*key|auth[\W_]*token')
_CREDENTIAL_LABEL = re.compile(rf'(?<![^\W_])(?:{_CREDENTIAL})(?![^\W_])', re.I)
_CREDENTIAL_ASSIGNMENT = re.compile(rf'(?<![^\W_])(?:{_CREDENTIAL})["\']?\s*[:=]\s*\S', re.I)


def credential_label(value: str) -> bool:
    return bool(_CREDENTIAL_LABEL.search(_split_identifier(value)))


def reject_credential_label(*values: str | None):
    if any(credential_label(value) for value in values if value):
        raise ValueError('Credential fields belong in the ATS browser, not CV_Auto.')


def _split_identifier(value: str) -> str:
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])', ' ', value)


def credential_assignment(value: str) -> bool:
    return bool(_CREDENTIAL_ASSIGNMENT.search(_split_identifier(value)))


def reject_credential_assignment(value: str | None):
    if value and credential_assignment(value):
        raise ValueError('Do not include credential values in CV_Auto.')


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, allow_inf_nan=False,
                              hide_input_in_errors=True)


class NewRole(Input):
    id: str | None = Field(default=None, pattern=r'^[\w.-]{1,150}$')
    slug: str | None = Field(default=None, pattern=r'^[\w.-]{1,150}$')
    company: str = Field(min_length=1)
    title: str = Field(min_length=1)
    region: Region = 'OTHER'
    location: str | None = None
    job_url: str | None = None
    ats_url: str | None = None
    ats_vendor: str | None = None
    ats_req_id: str | None = None
    deadline_at: str | None = None
    deadline_kind: Literal['fixed', 'rolling', 'unknown'] = 'unknown'
    jd_text: str | None = None
    job_summary: str | None = None
    eligibility_json: Any = None
    timing: str | None = None
    fit_total: int | None = None
    fit_skills: int | None = None
    fit_eligibility: int | None = None
    fit_evidence: int | None = None
    fit_official: int | None = None
    fit_forum: int | None = None
    fit_note: str | None = None
    why: str | None = None
    caveat: str | None = None
    gaps_json: Any = None
    signals_json: Any = None
    stage: Literal['INBOX', 'SHORTLIST'] = 'INBOX'


class NewSource(Input):
    kind: SourceKind
    name: str = Field(min_length=1, max_length=120)
    config_json: dict[str, Any]
    region_hint: Region | None = None
    enabled: bool = True
    poll_interval_mins: int = Field(default=60, ge=1, le=43_200)


class SourcePatch(Input):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    config_json: dict[str, Any] | None = None
    region_hint: Region | None = None
    enabled: bool | None = None
    poll_interval_mins: int | None = Field(default=None, ge=1, le=43_200)

    @model_validator(mode='after')
    def only_region_can_be_cleared(self):
        if any(getattr(self, key) is None for key in self.model_fields_set - {'region_hint'}):
            raise ValueError('Only the region hint can be set to null.')
        return self


NonEmptyText = Annotated[str, Field(min_length=1)]


class Archetype(Input):
    label: NonEmptyText
    keywords: list[NonEmptyText] = Field(default_factory=list)
    section_limits: dict[NonEmptyText, Annotated[int, Field(ge=0, strict=True)]] = Field(default_factory=dict)
    pinned_fact_ids: list[NonEmptyText] = Field(default_factory=list)
    positioning: str = ''
    target_direction: str = ''
    tailoring_angles: str = ''
    guardrails: str = ''


Archetypes = dict[Variant, Archetype]


class ProfileFact(Input):
    id: str | None = Field(default=None, min_length=1)
    kind: Literal['contact', 'education', 'experience', 'bullet', 'skill', 'award', 'eligibility']
    text: str = Field(min_length=1)
    data_json: dict[str, Any] | None = None
    pii: PII = 'none'
    tags: list[str] = Field(default_factory=list)


class MasterNotes(Input):
    toVerify: str = ''
    positioning: str = ''
    targetDirection: str = ''
    tailoringAngles: str = ''
    guardrails: str = ''


class ApplicationDetails(Input):
    fullLegalName: str = ''
    legalFirstName: str = ''
    legalLastName: str = ''
    preferredName: str = ''
    chineseFamilyName: str = ''
    chineseGivenName: str = ''
    applicationEmail: str = ''
    personalEmail: str = ''
    ukPhone: str = ''
    hkPhone: str = ''
    linkedinUrl: str = ''
    githubUrl: str = ''
    portfolioUrl: str = ''

    ukAddressLine1: str = ''
    ukAddressLine2: str = ''
    ukCity: str = ''
    ukPostcode: str = ''
    ukCountry: str = ''
    hkAddressLine1: str = ''
    hkAddressLine2: str = ''
    hkDistrict: str = ''
    hkRegion: str = ''
    hkCountry: str = ''
    correspondencePreference: str = ''
    addressNotes: str = ''

    citizenships: str = ''
    rightToWorkUk: str = ''
    sponsorshipUk: str = ''
    ukImmigrationStatus: str = ''
    ukResidencyYears: str = ''
    ukResidencyNotes: str = ''
    rightToWorkHk: str = ''
    sponsorshipHk: str = ''
    hkImmigrationStatus: str = ''
    hkResidencyYears: str = ''
    hkResidencyNotes: str = ''
    securityClearanceNotes: str = ''

    university: str = ''
    college: str = ''
    degreeType: str = ''
    course: str = ''
    currentYear: str = ''
    courseStart: str = ''
    expectedGraduation: str = ''
    predictedClassification: str = ''
    gpa: str = ''

    englishSpoken: str = ''
    englishWritten: str = ''
    cantoneseSpoken: str = ''
    cantoneseWritten: str = ''
    mandarinSpoken: str = ''
    chineseWritten: str = ''
    languageNotes: str = ''

    earliestStart: str = ''
    latestEnd: str = ''
    noticePeriod: str = ''
    examConstraints: str = ''
    relocationUk: str = ''
    relocationHk: str = ''
    relocationOther: str = ''
    salaryExpectations: str = ''
    dealBreakers: str = ''
    dreamCompanies: str = ''
    avoidCompanies: str = ''
    industriesAvoid: str = ''

    diversityGenderChoice: str = ''
    diversityGenderValue: str = ''
    diversityEthnicityChoice: str = ''
    diversityEthnicityValue: str = ''
    diversityDisabilityChoice: str = ''
    diversityDisabilityValue: str = ''
    diversitySexualOrientationChoice: str = ''
    diversitySexualOrientationValue: str = ''
    diversityReligionChoice: str = ''
    diversityReligionValue: str = ''
    diversitySocioeconomicChoice: str = ''
    diversitySocioeconomicValue: str = ''

    referencesNote: str = ''
    anythingElse: str = ''


class Answer(Input):
    canonical_q: str = Field(min_length=1)
    variants_json: list[str] = Field(default_factory=list)
    answer: str = Field(min_length=1)
    kind: Literal['factual', 'motivational', 'behavioral', 'eligibility', 'eeo']
    region: Literal['UK', 'HK', 'ANY'] = 'ANY'
    fact_ids_json: list[str] = Field(default_factory=list)
    sensitive: bool = False
    approved: bool = False

    @model_validator(mode='after')
    def non_credential_answer(self):
        reject_credential_label(self.canonical_q, *self.variants_json)
        reject_credential_assignment(self.answer)
        return self


class Bullet(Input):
    id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    fact_ids: list[str] = Field(default_factory=list)


class Section(Input):
    heading: str = Field(min_length=1)
    bullets: list[Bullet]


class CVDocument(Input):
    contact: dict[str, str]
    sections: list[Section]

    @model_validator(mode='after')
    def unique_bullets(self):
        ids = [bullet.id for section in self.sections for bullet in section.bullets]
        if len(set(ids)) != len(ids):
            raise ValueError('CV bullet IDs must be unique.')
        return self


class CLParagraph(Bullet):
    role: Literal['opener', 'body', 'closer']


class CoverLetterDocument(Input):
    contact: dict[str, str]
    recipient: dict[str, str]
    salutation: NonEmptyText
    paragraphs: list[CLParagraph] = Field(min_length=1)
    signoff: NonEmptyText

    @model_validator(mode='after')
    def unique_paragraphs(self):
        ids = {paragraph.id for paragraph in self.paragraphs}
        if len(ids) != len(self.paragraphs):
            raise ValueError('Cover letter paragraph IDs must be unique.')
        return self


class CLBlock(CLParagraph):
    variant: Variant = 'general'
