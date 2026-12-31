export type Json = null | boolean | number | string | Json[] | JsonObject;
export type JsonObject = { [key: string]: Json };

export type Region = 'UK' | 'HK' | 'OTHER';
export type Variant = string;
export interface Archetype {
  label: string;
  keywords: string[];
  section_limits: Record<string, number>;
  pinned_fact_ids: string[];
  positioning: string;
  target_direction: string;
  tailoring_angles: string;
  guardrails: string;
}
export type Archetypes = Record<Variant, Archetype>;
export interface ArchetypePromptInput {
  slug: Variant;
  label: string;
  instruction: string;
  strict?: boolean;
  current?: Archetype | null;
}
export interface ArchetypeAssistSuggested {
  positioning: string | null;
  target_direction: string | null;
  tailoring_angles: string | null;
  guardrails: string | null;
  keywords: string[] | null;
}
export interface ArchetypeAssistResult {
  schema_version: 'archetype_assist.v1';
  advice: string;
  suggested: ArchetypeAssistSuggested;
  questions: string[];
  provider: ReviewProvider;
  model: string;
}
export type PII = 'none' | 'quasi' | 'direct';
export type AccountPolicy = 'none' | 'existing' | 'create_allowed';
export type AuthStrategy = 'none' | 'human_password_manager' | 'human_passwordless' | 'muse_secure_store';
export type BlockerCode = 'account_signup_required' | 'account_login_required' | 'email_verification_required' |
  'mfa_required' | 'captcha_required' | 'unsupported_form' | 'upload_failed' | 'other';
export type AccountState = 'unknown' | 'verified' | 'pending_email' | 'blocked';
export type DeadlineKind = 'fixed' | 'rolling' | 'unknown';
export type Stage = 'INBOX' | 'SHORTLIST' | 'TAILORING' | 'CV_REVIEW' | 'READY_TO_APPLY' | 'APPLYING' |
  'APPLY_BLOCKED' | 'PRESUBMIT_REVIEW' | 'SUBMITTING' | 'OUTCOME_UNKNOWN' | 'SUBMITTED' | 'TRACKING' | 'CLOSED' | 'ARCHIVED';
export type RoleTab = 'choose_jobs' | 'review_cv' | 'review_application' | 'submitted' | 'archive';
export type Tab = RoleTab | 'profile';
export type ReviewProvider = 'mock' | 'copilot-web' | 'openai' | 'azure-openai' | 'ollama';
export type MuseMode = 'manual' | 'auto';
export type SourceKind = 'greenhouse' | 'lever' | 'ashby' | 'smartrecruiters' | 'workable' | 'hn_hiring' | 'rss' | 'json_feed';
export type FeedField = 'title' | 'company' | 'location' | 'url' | 'description' | 'deadline_at';
export interface SourceConfig {
  slug?: string;
  url?: string;
  story_id?: number;
  items_path?: string;
  fields?: Partial<Record<FeedField, string>>;
  include_keywords?: string[];
  exclude_keywords?: string[];
  locations?: string[];
  max_items?: number;
}
export interface NewSource {
  kind: SourceKind;
  name: string;
  config_json: SourceConfig;
  region_hint?: Region | null;
  enabled?: boolean;
  poll_interval_mins?: number;
}
export type SourcePatch = Partial<Omit<NewSource, 'kind'>>;
export interface ScrapeRun {
  id: number;
  source_id: number;
  started_at: string;
  finished_at: string;
  status: 'ok' | 'error';
  fetched_count: number;
  added_count: number;
  updated_count: number;
  skipped_count: number;
  error_code: string | null;
  error_detail: string | null;
}
export interface JobSource extends Omit<Required<NewSource>, 'enabled'> {
  id: number;
  enabled: 0 | 1;
  last_run_at: string | null;
  last_status: ScrapeRun['status'] | null;
  last_error: string | null;
  latest_run: ScrapeRun | null;
  created_at: string;
  updated_at: string;
}
export interface Settings {
  'review.provider': ReviewProvider;
  'review.base_url': string;
  'review.model': string;
  'muse.mode': MuseMode;
  'fit.l2_auto_enabled': 'true' | 'false';
  'fit.l2_auto_threshold': string;
  'fit.l2_daily_cap': string;
}
export interface Counts {
  tab_counts: Record<RoleTab, number>;
  needs_user_counts: Record<RoleTab, number>;
  needs_user: number;
}
export interface Health extends Counts {
  ok: true;
  review: { provider: ReviewProvider; model: string; status: string };
  muse: { mode: MuseMode; status: 'manual' | 'ready' | 'setup_required' };
}
export interface RoleQuery {
  tab?: RoleTab;
  region?: Region;
  search?: string;
  sort?: 'deadline' | 'fit';
}
export interface NewRole {
  id?: string | null;
  slug?: string | null;
  company: string;
  title: string;
  region?: Region;
  location?: string | null;
  job_url?: string | null;
  ats_url?: string | null;
  ats_vendor?: string | null;
  ats_req_id?: string | null;
  deadline_at?: string | null;
  deadline_kind?: DeadlineKind;
  jd_text?: string | null;
  job_summary?: string | null;
  eligibility_json?: Json;
  timing?: string | null;
  fit_total?: number | null;
  fit_skills?: number | null;
  fit_eligibility?: number | null;
  fit_evidence?: number | null;
  fit_official?: number | null;
  fit_forum?: number | null;
  fit_note?: string | null;
  why?: string | null;
  caveat?: string | null;
  gaps_json?: Json;
  signals_json?: Json;
  stage?: 'INBOX' | 'SHORTLIST';
}
export interface ByLink {
  url: string;
  company?: string | null;
  title?: string | null;
  region?: Region;
  location?: string | null;
}
export interface RoleRow extends Omit<Required<NewRole>, 'id' | 'slug' | 'stage'> {
  id: string;
  stage: Stage;
  deadline_checked_at: string | null;
  ats_tenant: string;
  url_hash: string | null;
  dedup_key: string | null;
  source_id: number | null;
  jd_sha: string | null;
  archived_from: Stage | null;
  archive_reason: string | null;
  created_at: string;
  updated_at: string;
}
export type DeadlineResult = { role_id: string; deadline_checked_at: string } & (
  { error: string } | { deadline_at: string | null; deadline_kind: DeadlineKind; expired: boolean }
);
export interface BulkResult { role_ids: string[]; review_ids: number[]; review_status: 'queued' }

export interface Bullet { id: string; text: string; fact_ids: string[] }
export interface CVDocument { contact: Record<string, string>; sections: { heading: string; bullets: Bullet[] }[] }
export interface CVMeta {
  id: number;
  role_id: string;
  parent_id: number | null;
  variant: Variant | null;
  pdf_sha256: string | null;
  filename: string | null;
  pages: number | null;
  overflow_lines: number | null;
  slack_lines: number | null;
  ats_text_ok: 0 | 1 | null;
  origin: 'template' | 'manual' | 'patch' | 'imported' | 'autofix' | 'revert';
  approved_at: string | null;
  created_at: string;
}
export interface CVVersion extends CVMeta { doc_json: CVDocument; pdf_path: string | null }
export interface CVEdit { doc_json: CVDocument; variant?: Variant | null; parent_id?: number | null }

export interface CLParagraph extends Bullet { role: 'opener' | 'body' | 'closer' }
export interface CoverLetterDocument {
  contact: Record<string, string>;
  recipient: Record<string, string>;
  salutation: string;
  paragraphs: CLParagraph[];
  signoff: string;
}
export interface CLBlock extends CLParagraph { variant: Variant }
interface CoverLetterMeta extends Omit<CVMeta, 'origin'> { origin: 'draft' | 'llm_draft' | 'manual' | 'patch' | 'revert' }
export interface CoverLetterVersion extends CoverLetterMeta { doc_json: CoverLetterDocument; pdf_path: string | null }

export type PatchOp = 'replace' | 'insert_after' | 'delete';
export type PatchDecision = 'pending' | 'staged' | 'rejected' | 'edited';
export interface Patch {
  id: number;
  review_id: number;
  op: PatchOp;
  target_bullet: string | null;
  new_text: string | null;
  fixes_json: string[];
  fact_ids_json: string[];
  grounding: 'grounded' | 'needs_fact' | 'rejected';
  fix_class: FixClass;
  line_delta: number | null;
  decision: PatchDecision | 'autofixed';
  final_text: string | null;
}
export interface CLPatch extends Omit<Patch, 'target_bullet' | 'decision'> {
  target_paragraph: string | null;
  decision: PatchDecision;
}
export type FixClass = 'auto_fixable' | 'needs_user_input' | 'structural';
export interface Strength { id: string; bullet_id: string | null; point: string; explanation: string }
export interface WeakPoint {
  id: string;
  bullet_id: string | null;
  issue: string;
  severity: 'blocker' | 'high' | 'medium' | 'low';
  explanation: string;
  fix_class: FixClass;
}
export interface InfoQuestion { id: string; question: string; unblocks: string[] }
interface PatchProposal {
  id: string;
  op: PatchOp;
  target_bullet_id: string;
  new_text: string | null;
  fixes: string[];
  source_fact_ids: string[];
  fix_class: FixClass;
}
export type ReviewResult = {
  cv_fit_score: number;
  score_breakdown: { must_have: number; nice_to_have: number; evidence: number; clarity: number };
  match_map: { req_id: string; requirement: string; importance: 'must' | 'nice'; coverage: 'full' | 'partial' | 'missing'; bullet_ids: string[] }[];
  info_questions: InfoQuestion[];
} & ({ schema_version: 'cv_review.v2'; strengths: Strength[]; weak_points: WeakPoint[]; patch_proposals: PatchProposal[] }
  | { schema_version: 'cv_review.v1'; weak_points: Omit<WeakPoint, 'fix_class'>[]; patch_proposals: Omit<PatchProposal, 'fix_class'>[] });
interface EditResult<P> { summary: string; patch_proposals: P[]; info_questions: InfoQuestion[] }
interface CVPromptResult extends EditResult<PatchProposal> { schema_version: 'prompt_edit.v1' }
interface CLPatchProposal extends Omit<PatchProposal, 'target_bullet_id'> { target_paragraph_id: string }
export type CLReviewResult = EditResult<CLPatchProposal> & ({ schema_version: 'cl_prompt_edit.v1' } | {
  schema_version: 'cl_review.v1';
  cl_fit_score: number;
  strengths: (Omit<Strength, 'bullet_id'> & { paragraph_id: string | null })[];
  weak_points: (Omit<WeakPoint, 'bullet_id'> & { paragraph_id: string | null })[];
});
export type ReviewStatus = 'queued' | 'running' | 'done' | 'invalid' | 'failed';
interface ReviewState { id: number; status: ReviewStatus; error_code: string | null; round: number }
interface ReviewRecord extends ReviewState {
  provider: ReviewProvider;
  model: string;
  prompt_ver: string;
  strict: 0 | 1;
  created_at: string;
}
export interface CVReview extends Omit<ReviewRecord, 'provider'> {
  cv_version_id: number;
  provider: ReviewProvider | 'irq-import';
  autofix_applied: 0 | 1;
  cv_fit_score: number | null;
  result_json: ReviewResult | CVPromptResult | { schema_version: 'irq_import.v1'; cv_fit_score: number; weak_points: Json; info_questions: Json } | null;
}
export interface CLReview extends ReviewRecord {
  cover_letter_id: number;
  cl_fit_score: number | null;
  result_json: CLReviewResult | null;
}
export interface AutofixResult {
  cv_version: CVVersion;
  applied: Patch[];
  held: { patch_id: number; reason: Exclude<FixClass, 'auto_fixable'> | 'unsupported_op' | 'not_pending' | 'rejected' |
    'question_blocked' | 'needs_fact' | 'verb_inflation' | 'bullet_conflict' | 'overflow_or_ats' }[];
  open_questions: InfoQuestion[];
}

export type DocumentType = 'cv' | 'cover_letter';
interface PDFRef { filename: string; sha256: string }
export interface DocumentRef extends PDFRef { doc_type: DocumentType; version_id: number; required: boolean }
interface Upload { filename?: string; sha256?: string; uploaded_ok: boolean }
interface DocumentUpload extends Upload { doc_type: DocumentType }
export interface ATSAccount {
  id: number;
  domain: string;
  tenant: string;
  email_alias: string;
  auth_strategy: AuthStrategy;
  vault_item_hint: string | null;
  state: AccountState;
  last_verified_at: string | null;
  created_at: string;
  updated_at: string;
}
interface Packet { application_id: string; nonce: string }
export interface StartPacket extends Packet {
  cvauto: 'START_APPLICATION.v1';
  attempt: number;
  role: { company: string; title: string; ats_url: string; deadline?: string };
  cv: PDFRef;
  documents: DocumentRef[];
  account: { policy: AccountPolicy; domain: string; auth_strategy: AuthStrategy; email?: string;
    password_rule?: 'generate_and_store_in_muse_secure_credentials_store' };
  allowed_domains: string[];
  fields: JsonObject;
  answers: { bank_id: number; q: string; a: string }[];
  rules: string[];
}
export interface ReportField {
  id?: string;
  label: string;
  value?: string | number | boolean | string[];
  source: string;
  kind?: string;
  overwrote_autofill: boolean;
  sensitive: boolean;
  confidence: 'high' | 'medium' | 'low';
}
export interface FormReport extends Packet {
  cvauto: 'FORM_REVIEW_REPORT.v1';
  seq: number;
  status: 'READY_FOR_REVIEW' | 'BLOCKED';
  account?: { domain: string; state: AccountState; created: boolean };
  cv_upload?: Upload;
  document_uploads: DocumentUpload[];
  fields: ReportField[];
  new_questions: { id: string; label: string; type: string; required: boolean }[];
  blockers: (string | JsonObject)[];
  blocker_codes: BlockerCode[];
  final_page_summary: string;
}
export interface Correction { target_id: string; value: string }
export interface ConfirmPacket extends Packet {
  cvauto: 'CONFIRM_SUBMIT.v1'; approved_report_sha: string; corrections: Correction[]; rules: string[];
}
export interface ResumeAuth extends Packet { cvauto: 'RESUME_AUTH.v1'; approved_account_domain: string; rules: string[] }
export interface StatusPacket extends Packet { cvauto: 'STATUS.v1'; rules: string[] }
export interface StatusReport extends Packet {
  cvauto: 'STATUS_REPORT.v1'; submitted: boolean; ats_origin?: string; summary: string;
}
export type MuseInput = string | JsonObject;
export interface CP1 {
  cv_version_id?: number | null;
  account_policy?: AccountPolicy;
  account_domain?: string | null;
  account_email?: string | null;
  auth_strategy?: AuthStrategy | null;
  vault_item_hint?: string | null;
  outbound_fields?: string[] | null;
  cover_letter_id?: number | null;
  preview_sha?: string;
}
export interface CP1Preview {
  preview_sha: string;
  ats_domain: string | null;
  outbound_fields: Record<string, string | number | boolean>;
  default_outbound_fields: string[];
  documents: DocumentRef[];
  latest_cover_letter: CoverLetterMeta | null;
  ats_accounts: ATSAccount[];
}
export type CP2 = ({ report_sha: string } | { approved_report_sha: string }) & { corrections?: Correction[] };
export interface ReportResult {
  role_id: string; stage: Stage; report_sha: string; cv_upload_verified: boolean; documents_upload_verified: boolean; report: FormReport;
}
export type StartResult = StartPacket | (ReportResult & { packet: StartPacket });
export type ResumeAuthResult = ResumeAuth | (ReportResult & { packet: ResumeAuth });
export type ConfirmResult = ConfirmPacket | { packet: ConfirmPacket; stage: 'SUBMITTED'; application: Application };
export type StatusResult = StatusPacket | { packet: StatusPacket; stage: 'SUBMITTED'; application: Application }
  | { packet: StatusPacket; stage: 'OUTCOME_UNKNOWN'; status_report: StatusReport };
export type Outcome = 'pending' | 'oa' | 'interview' | 'offer' | 'rejected' | 'withdrawn';
export interface Tracking {
  outcome?: Outcome | null;
  assessment_type?: string | null;
  assessment_deadline?: string | null;
  assessment_status?: string | null;
  interview_stage?: string | null;
  interview_dates_json?: string[] | null;
  followup_due?: string | null;
  notes?: string | null;
  close?: boolean;
}
export interface Application extends Required<Omit<Tracking, 'close'>> {
  id: number;
  role_id: string;
  attempt: number;
  cv_version_id: number;
  account_policy: AccountPolicy;
  auth_strategy: AuthStrategy;
  documents_json: DocumentRef[] | null;
  outbound_fields_json: JsonObject | null;
  account_domain: string | null;
  account_email: string | null;
  account_state: string | null;
  account_verified_at: string | null;
  consent_at: string | null;
  packet_json: StartPacket | null;
  packet_sha: string | null;
  report_json: FormReport | null;
  report_sha: string | null;
  report_seq: number | null;
  corrections_json: Correction[] | null;
  submission_approved_at: string | null;
  approved_report_sha: string | null;
  submitted_at: string | null;
  confirmation_ref: string | null;
  receipt_path: string | null;
}
export type FitGate = 'expired_deadline' | 'avoided_company' | 'avoided_industry' | 'right_to_work' | 'no_sponsorship' | 'seniority_mismatch';
export type FitGateStatus = 'pass' | 'warn' | 'fail';
export interface L1FitBreakdown {
  eligibility: Record<FitGate, FitGateStatus>;
  hard_blockers: FitGate[];
  lexical_score: number;
  skill_score: number | null;
  matched_skills: string[];
  learning_skills: string[];
  missing_skills: string[];
  required_do_not_list: string[];
  archetype_scores: Record<string, number>;
}
export interface L2FitBreakdown {
  schema_version: 'role_fit.v1';
  l2_score: number;
  apply_priority: 'strong_yes' | 'maybe' | 'skip';
  seniority_check: 'match' | 'stretch' | 'mismatch' | 'unclear';
  top_strengths: string[];
  key_gaps: string[];
  red_flags: string[];
  recommended_variant: string;
  cover_letter_recommended: boolean;
  summary: string;
}
type FitBreakdowns = { l1: L1FitBreakdown; l2: L2FitBreakdown };
export type FitStatus = 'queued' | 'running' | 'done' | 'failed' | 'invalid';
interface FitScore<Level extends keyof FitBreakdowns> {
  score: number | null;
  status: FitStatus;
  recommended_variant: string | null;
  breakdown_json: FitBreakdowns[Level] | null;
  error_code: string | null;
  created_at: string;
}
export interface FitSummary<Level extends keyof FitBreakdowns> extends FitScore<Level> {
  stale: boolean;
}
export interface FitRow<Level extends keyof FitBreakdowns> extends FitScore<Level> {
  id: number;
  role_id: string;
  level: Level;
  jd_sha: string | null;
  profile_rev: string;
  scorer_version: string;
  provider: ReviewProvider | null;
  model: string | null;
  priority: number;
  started_at: string | null;
}
export interface RoleSummary extends RoleRow {
  slug: string;
  tab: RoleTab;
  needs_user: boolean;
  deadline_expired: boolean;
  cv_upload_verified: boolean;
  documents_upload_verified: boolean;
  fit_l1: FitSummary<'l1'> | null;
  fit_l2: FitSummary<'l2'> | null;
  cv_fit_score: number | null;
  staged_count: number;
  review_status: ReviewStatus | null;
  fixed_weak_points: string[];
  form_questions_gathered: boolean;
  form_complete: boolean;
  form_fields_total: number;
  form_fields_reviewed: number;
  answers_total: number;
  answers_drafted: number;
  answers_approved: number;
  answers_none_needed: boolean;
  pending_corrections: number;
  unresolved_decisions: number;
  final_review_done: boolean;
  submitted_check: boolean;
  confirmation_saved: boolean;
  confirmation_ref: string | null;
  submitted_at: string | null;
  outcome: Outcome | null;
  assessment_deadline: string | null;
  followup_due: string | null;
  attempt_status: string | null;
  attempt_summary: string | null;
  application_id: number | null;
  cv: CVMeta | null;
}
export interface RoleDetail extends RoleSummary {
  cv: CVVersion | null;
  application: Application | null;
  review: CVReview | null;
  latest_review: ReviewState | null;
  muse_job: { kind: 'START_APPLICATION' | 'RESUME_AUTH' | 'CONFIRM_SUBMIT' | 'STATUS'; status: string; transport: MuseMode } | null;
  ats_account?: ATSAccount | null;
  resume_packet?: ResumeAuth | null;
  confirm_issued: boolean;
  patches: Patch[];
  open_questions: InfoQuestion[];
  cover_letter: CoverLetterVersion | null;
  cover_letters: CoverLetterVersion[];
  cl_reviews: CLReview[];
  cl_patches: CLPatch[];
  events: { id: number; entity: string; entity_id: string; type: string; payload_json: JsonObject | null; at: string }[];
}
export interface MasterNotes {
  toVerify: string;
  positioning: string;
  targetDirection: string;
  tailoringAngles: string;
  guardrails: string;
}
export type SkillComfort = 'comfortable' | 'learning' | 'do_not_list';
export type Demographic = 'Gender' | 'Ethnicity' | 'Disability' | 'SexualOrientation' | 'Religion' | 'Socioeconomic';
export type ApplicationDetails = Record<
  | 'fullLegalName' | 'legalFirstName' | 'legalLastName' | 'preferredName' | 'chineseFamilyName' | 'chineseGivenName' | 'applicationEmail' | 'personalEmail'
  | 'ukPhone' | 'hkPhone' | 'linkedinUrl' | 'githubUrl' | 'portfolioUrl'
  | 'ukAddressLine1' | 'ukAddressLine2' | 'ukCity' | 'ukPostcode' | 'ukCountry'
  | 'hkAddressLine1' | 'hkAddressLine2' | 'hkDistrict' | 'hkRegion' | 'hkCountry' | 'correspondencePreference' | 'addressNotes'
  | 'citizenships' | 'ukImmigrationStatus' | 'ukResidencyYears' | 'ukResidencyNotes' | 'rightToWorkUk' | 'sponsorshipUk'
  | 'hkImmigrationStatus' | 'hkResidencyYears' | 'hkResidencyNotes' | 'rightToWorkHk' | 'sponsorshipHk' | 'securityClearanceNotes'
  | 'university' | 'college' | 'degreeType' | 'course' | 'currentYear' | 'courseStart' | 'expectedGraduation' | 'predictedClassification' | 'gpa'
  | 'englishSpoken' | 'englishWritten' | 'cantoneseSpoken' | 'cantoneseWritten' | 'mandarinSpoken' | 'chineseWritten' | 'languageNotes'
  | 'earliestStart' | 'latestEnd' | 'noticePeriod' | 'examConstraints' | 'relocationUk' | 'relocationHk' | 'relocationOther'
  | 'salaryExpectations' | 'dealBreakers' | 'dreamCompanies' | 'avoidCompanies' | 'industriesAvoid'
  | `diversity${Demographic}${'Choice' | 'Value'}` | 'referencesNote' | 'anythingElse', string>;
export type FactKind = 'contact' | 'education' | 'experience' | 'bullet' | 'skill' | 'award' | 'eligibility';
export interface ProfileFactInput {
  id?: string | null;
  kind: FactKind;
  text: string;
  data_json?: JsonObject | null;
  pii?: PII;
  tags?: string[];
}
export interface ProfileFact extends Required<ProfileFactInput> { id: string; updated_at: string }
export type AnswerKind = 'factual' | 'motivational' | 'behavioral' | 'eligibility' | 'eeo';
export interface AnswerInput {
  canonical_q: string;
  variants_json?: string[];
  answer: string;
  kind: AnswerKind;
  region?: 'UK' | 'HK' | 'ANY';
  fact_ids_json?: string[];
  sensitive?: boolean;
  approved?: boolean;
}
export interface Answer extends Required<Omit<AnswerInput, 'sensitive' | 'approved' | 'variants_json' | 'fact_ids_json'>> {
  id: number;
  variants_json: string[] | null;
  fact_ids_json: string[] | null;
  sensitive: 0 | 1;
  approved_at: string | null;
  last_used_at: string | null;
  uses: number;
}
export interface ImportResult { roles: number; applications: number; cv_versions: number }
