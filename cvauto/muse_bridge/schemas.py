import re
from datetime import datetime
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator, model_validator

from cvauto.domain.models import (AccountPolicy, AuthStrategy, BlockerCode, Input,
                                  reject_credential_assignment, reject_credential_label)

SHA256 = Annotated[str, Field(pattern=r'^[a-fA-F0-9]{64}$')]
PacketId = Annotated[str, Field(pattern=r'^A-\d{4,}$')]
Nonce = Annotated[str, Field(min_length=8, max_length=128)]
DocumentType = Literal['cv', 'cover_letter']
HTTP_URL = re.compile(r'https?://[^\s<>"\'`]+', re.I)


def _non_secret_values(value: Any):
    if isinstance(value, dict):
        reject_credential_label(*value)
        for key, item in value.items():
            if key.casefold() in ('id', 'key', 'label', 'target', 'target_id', 'type') and isinstance(item, str):
                reject_credential_label(item)
            _non_secret_values(item)
    elif isinstance(value, list):
        for item in value:
            _non_secret_values(item)
    elif isinstance(value, str):
        reject_credential_assignment(value)


def _origin(value: str) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or len(parsed.hostname) > 253
            or parsed.username is not None or not re.fullmatch(r'(?:[a-z0-9.-]+|\[[a-f0-9:]+\])(?::[0-9]{1,5})?', parsed.netloc, re.I)):
        raise ValueError('Use an HTTP(S) ATS origin without credentials.')
    port = parsed.port  # Reject invalid ports rather than keeping untrusted netloc text.
    host = f'[{parsed.hostname}]' if ':' in parsed.hostname else parsed.hostname
    return f'{parsed.scheme}://{host}' + (f':{port}' if port is not None else '')


class Packet(Input):
    application_id: PacketId
    nonce: Nonce


class RoleRef(Input):
    company: str
    title: str
    ats_url: str
    deadline: str | None = None


class PDFRef(Input):
    filename: str
    sha256: SHA256

    @field_validator('sha256')
    @classmethod
    def lower_sha(cls, value: str):
        return value.lower()


class DocumentRef(PDFRef):
    doc_type: DocumentType
    version_id: int
    required: bool = True


class Account(Input):
    policy: AccountPolicy
    domain: str
    auth_strategy: AuthStrategy
    email: str | None = None
    password_rule: Literal['generate_and_store_in_muse_secure_credentials_store'] | None = None

    @model_validator(mode='after')
    def secure_store_only(self) -> Self:
        if 'password_rule' in self.model_fields_set and (self.auth_strategy != 'muse_secure_store' or self.policy != 'create_allowed'):
            raise ValueError('A password rule requires Muse secure storage and permission to create an account.')
        reject_credential_assignment(self.email)
        return self


class BankAnswer(Input):
    bank_id: int
    q: str
    a: str

    @model_validator(mode='after')
    def non_credential_answer(self) -> Self:
        reject_credential_label(self.q)
        reject_credential_assignment(self.a)
        return self


class StartApplication(Packet):
    cvauto: Literal['START_APPLICATION.v1'] = 'START_APPLICATION.v1'
    attempt: int = Field(ge=1)
    role: RoleRef
    cv: PDFRef
    documents: list[DocumentRef] = Field(default_factory=list)
    account: Account
    allowed_domains: list[str] = Field(min_length=1)
    fields: dict[str, Any]
    answers: list[BankAnswer]
    rules: list[str]

    @field_validator('fields')
    @classmethod
    def non_secret_fields(cls, value: dict[str, Any]):
        _non_secret_values(value)
        if any(key.casefold().startswith('diversity') for key in value):
            raise ValueError('Demographic answers are not allowed in START packets.')
        return value


class ResumeAuth(Packet):
    cvauto: Literal['RESUME_AUTH.v1'] = 'RESUME_AUTH.v1'
    approved_account_domain: str
    rules: list[str]


class ReportAccount(Input):
    domain: str
    state: Literal['unknown', 'verified', 'pending_email', 'blocked']
    created: bool = False


class Upload(Input):
    filename: str | None = None
    sha256: SHA256 | None = None
    uploaded_ok: bool

    @field_validator('sha256')
    @classmethod
    def lower_sha(cls, value: str | None):
        return value.lower() if value else value


class DocumentUpload(Upload):
    doc_type: DocumentType


class ReportField(Input):
    id: str | None = None
    label: str
    value: str | int | float | bool | list[str] | None
    source: str
    kind: str | None = None
    overwrote_autofill: bool = False
    sensitive: bool = False
    confidence: Literal['high', 'medium', 'low']

    @model_validator(mode='after')
    def non_credential_field(self) -> Self:
        reject_credential_label(self.id, self.label, self.kind)
        _non_secret_values(self.value)
        reject_credential_assignment(self.source)
        return self


class Question(Input):
    id: str
    label: str
    type: str
    required: bool

    @model_validator(mode='after')
    def non_credential_question(self) -> Self:
        reject_credential_label(self.id, self.label, self.type)
        return self


class FormReviewReport(Packet):
    cvauto: Literal['FORM_REVIEW_REPORT.v1']
    seq: int = Field(ge=1)
    status: Literal['READY_FOR_REVIEW', 'BLOCKED']
    account: ReportAccount | None = None
    cv_upload: Upload | None = None
    document_uploads: list[DocumentUpload] = Field(default_factory=list)
    fields: list[ReportField] = Field(default_factory=list)
    new_questions: list[Question] = Field(default_factory=list)
    blockers: list[str | dict[str, Any]] = Field(default_factory=list)
    blocker_codes: list[BlockerCode] = Field(default_factory=list)
    final_page_summary: str = ''

    @model_validator(mode='after')
    def check_report(self) -> Self:
        ids = [q.id for q in self.new_questions]
        if len(ids) != len(set(ids)):
            raise ValueError('New question IDs must be distinct.')
        doc_types = {upload.doc_type for upload in self.document_uploads}
        if len(doc_types) != len(self.document_uploads):
            raise ValueError('Report only one upload per document type.')
        if self.status == 'READY_FOR_REVIEW' and self.cv_upload is None and 'cv' not in doc_types:
            raise ValueError('A ready report must include a CV upload result.')
        _non_secret_values(self.blockers)
        reject_credential_assignment(self.final_page_summary)
        return self


class Correction(Input):
    target_id: str = Field(min_length=1)
    value: str = Field(min_length=1)

    @model_validator(mode='after')
    def non_credential_correction(self) -> Self:
        reject_credential_label(self.target_id)
        reject_credential_assignment(self.value)
        return self


class ConfirmSubmit(Packet):
    cvauto: Literal['CONFIRM_SUBMIT.v1'] = 'CONFIRM_SUBMIT.v1'
    approved_report_sha: SHA256
    corrections: list[Correction]
    rules: list[str]


class SubmissionReceipt(Packet):
    cvauto: Literal['SUBMISSION_RECEIPT.v1']
    status: Literal['SUBMITTED']
    submitted_at: datetime
    confirmation_ref: str = Field(min_length=1)
    receipt_summary: str = Field(min_length=1)
    next_steps: list[str | dict[str, Any]] = Field(default_factory=list)

    @field_validator('submitted_at')
    @classmethod
    def timezone_required(cls, value: datetime):
        if value.utcoffset() is None:
            raise ValueError('Submission timestamp must include a time zone.')
        return value


class Status(Packet):
    cvauto: Literal['STATUS.v1'] = 'STATUS.v1'
    rules: list[str]


class StatusReport(Packet):
    cvauto: Literal['STATUS_REPORT.v1'] = 'STATUS_REPORT.v1'
    submitted: bool = Field(strict=True)
    ats_origin: str | None = None
    summary: str = Field(min_length=1, max_length=500)

    @field_validator('ats_origin')
    @classmethod
    def origin_only(cls, value: str | None):
        return _origin(value) if value is not None else None

    @field_validator('summary')
    @classmethod
    def non_secret_summary(cls, value: str):
        value = HTTP_URL.sub(lambda match: _origin(match[0].rstrip('.,);')), value)
        reject_credential_assignment(value)
        if re.search(r'\S[?#]\S|[?#][^\s]*=', value):
            raise ValueError('Do not include URL parameters in a status summary.')
        return value


class CP1(Input):
    cv_version_id: int | None = None
    account_policy: AccountPolicy = 'none'
    account_domain: str | None = None
    account_email: str | None = None
    auth_strategy: AuthStrategy | None = None
    vault_item_hint: str | None = Field(default=None, max_length=200)
    outbound_fields: list[str] | None = None
    cover_letter_id: int | None = None
    preview_sha: SHA256 | None = None

    @model_validator(mode='after')
    def defaults_and_non_secret_metadata(self) -> Self:
        if self.auth_strategy is None:
            self.auth_strategy = 'none' if self.account_policy == 'none' else 'human_password_manager'
        reject_credential_label(*(self.outbound_fields or []))
        reject_credential_assignment(self.account_email)
        reject_credential_assignment(self.vault_item_hint)
        return self


class CP2(Input):
    report_sha: SHA256 = Field(validation_alias=AliasChoices('report_sha', 'approved_report_sha'))
    corrections: list[Correction] = Field(default_factory=list)
