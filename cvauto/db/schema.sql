PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS profile_facts (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  text TEXT NOT NULL,
  data_json TEXT,
  pii TEXT NOT NULL DEFAULT 'none' CHECK (pii IN ('direct','quasi','none')),
  tags TEXT,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS profile_sections (
  key TEXT PRIMARY KEY,
  data_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_sources (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL CHECK (kind IN ('greenhouse','lever','ashby','smartrecruiters','workable','hn_hiring','rss','json_feed')),
  name TEXT NOT NULL,
  config_json TEXT NOT NULL,
  region_hint TEXT CHECK (region_hint IN ('UK','HK','OTHER')),
  enabled INT NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
  poll_interval_mins INT NOT NULL DEFAULT 60 CHECK (poll_interval_mins > 0),
  last_run_at TEXT,
  last_status TEXT,
  last_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scrape_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id INT NOT NULL REFERENCES job_sources(id) ON DELETE CASCADE,
  started_at TEXT NOT NULL,
  finished_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('ok','error')),
  fetched_count INT NOT NULL DEFAULT 0,
  added_count INT NOT NULL DEFAULT 0,
  updated_count INT NOT NULL DEFAULT 0,
  skipped_count INT NOT NULL DEFAULT 0,
  error_code TEXT,
  error_detail TEXT
);
CREATE TABLE IF NOT EXISTS roles (
  id TEXT PRIMARY KEY,
  company TEXT NOT NULL,
  title TEXT NOT NULL,
  region TEXT NOT NULL CHECK (region IN ('UK','HK','OTHER')),
  location TEXT,
  job_url TEXT,
  ats_url TEXT,
  ats_vendor TEXT,
  ats_tenant TEXT NOT NULL DEFAULT '',
  ats_req_id TEXT,
  url_hash TEXT,
  dedup_key TEXT,
  source_id INT REFERENCES job_sources(id) ON DELETE SET NULL,
  deadline_at TEXT,
  deadline_kind TEXT NOT NULL DEFAULT 'unknown' CHECK (deadline_kind IN ('fixed','rolling','unknown')),
  deadline_checked_at TEXT,
  jd_text TEXT,
  jd_sha TEXT,
  job_summary TEXT,
  eligibility_json TEXT,
  timing TEXT,
  fit_total INT, fit_skills INT, fit_eligibility INT, fit_evidence INT, fit_official INT, fit_forum INT,
  fit_note TEXT, why TEXT, caveat TEXT, gaps_json TEXT, signals_json TEXT,
  stage TEXT NOT NULL CHECK (stage IN ('INBOX','SHORTLIST','TAILORING','CV_REVIEW','READY_TO_APPLY',
    'APPLYING','APPLY_BLOCKED','PRESUBMIT_REVIEW','SUBMITTING','OUTCOME_UNKNOWN','SUBMITTED','TRACKING','CLOSED','ARCHIVED')),
  archived_from TEXT,
  archive_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (ats_vendor, ats_tenant, ats_req_id)
);
CREATE TABLE IF NOT EXISTS role_fit_scores (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  role_id TEXT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
  level TEXT NOT NULL CHECK (level IN ('l1','l2')),
  score INT CHECK (score BETWEEN 0 AND 100),
  breakdown_json TEXT,
  recommended_variant TEXT,
  jd_sha TEXT,
  profile_rev TEXT NOT NULL,
  scorer_version TEXT NOT NULL,
  provider TEXT,
  model TEXT,
  status TEXT NOT NULL CHECK (status IN ('queued','running','done','failed','invalid')),
  error_code TEXT,
  priority INT NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  started_at TEXT
);
CREATE INDEX IF NOT EXISTS role_fit_scores_role ON role_fit_scores(role_id, level, id);
CREATE INDEX IF NOT EXISTS role_fit_scores_queue ON role_fit_scores(priority DESC, id) WHERE level='l2' AND status='queued';
CREATE TABLE IF NOT EXISTS cv_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  role_id TEXT NOT NULL REFERENCES roles(id),
  parent_id INT REFERENCES cv_versions(id),
  variant TEXT,
  doc_json TEXT NOT NULL,
  pdf_path TEXT,
  pdf_sha256 TEXT,
  filename TEXT,
  pages INT,
  overflow_lines REAL,
  slack_lines REAL,
  ats_text_ok INT,
  origin TEXT NOT NULL,
  approved_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cv_reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cv_version_id INT NOT NULL REFERENCES cv_versions(id),
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_ver TEXT NOT NULL,
  strict INT NOT NULL DEFAULT 0,
  autofix_applied INT NOT NULL DEFAULT 0,
  round INT NOT NULL DEFAULT 1,
  status TEXT NOT NULL,
  error_code TEXT,
  cv_fit_score INT,
  result_json TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cv_patches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  review_id INT NOT NULL REFERENCES cv_reviews(id),
  op TEXT NOT NULL,
  target_bullet TEXT,
  new_text TEXT,
  fixes_json TEXT,
  fact_ids_json TEXT,
  grounding TEXT NOT NULL,
  fix_class TEXT NOT NULL DEFAULT 'needs_user_input',
  line_delta REAL,
  decision TEXT NOT NULL DEFAULT 'pending',
  final_text TEXT
);
CREATE TABLE IF NOT EXISTS cover_letters (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  role_id TEXT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
  parent_id INT REFERENCES cover_letters(id),
  variant TEXT,
  doc_json TEXT NOT NULL,
  pdf_path TEXT,
  pdf_sha256 TEXT,
  filename TEXT,
  pages INT,
  overflow_lines REAL,
  slack_lines REAL,
  ats_text_ok INT,
  origin TEXT NOT NULL,
  approved_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cl_reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cover_letter_id INT NOT NULL REFERENCES cover_letters(id) ON DELETE CASCADE,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_ver TEXT NOT NULL,
  strict INT NOT NULL DEFAULT 0,
  round INT NOT NULL DEFAULT 1,
  status TEXT NOT NULL,
  error_code TEXT,
  cl_fit_score INT,
  result_json TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cl_patches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  review_id INT NOT NULL REFERENCES cl_reviews(id) ON DELETE CASCADE,
  op TEXT NOT NULL,
  target_paragraph TEXT,
  new_text TEXT,
  fixes_json TEXT,
  fact_ids_json TEXT,
  grounding TEXT NOT NULL,
  fix_class TEXT NOT NULL DEFAULT 'needs_user_input',
  line_delta REAL,
  decision TEXT NOT NULL DEFAULT 'pending',
  final_text TEXT
);
CREATE TABLE IF NOT EXISTS answer_bank (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  canonical_q TEXT NOT NULL,
  variants_json TEXT,
  answer TEXT NOT NULL,
  kind TEXT NOT NULL,
  region TEXT NOT NULL DEFAULT 'ANY',
  fact_ids_json TEXT,
  sensitive INT NOT NULL DEFAULT 0,
  approved_at TEXT,
  last_used_at TEXT,
  uses INT NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS applications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  role_id TEXT NOT NULL REFERENCES roles(id),
  attempt INT NOT NULL DEFAULT 1,
  cv_version_id INT NOT NULL REFERENCES cv_versions(id),
  account_policy TEXT NOT NULL CHECK (account_policy IN ('none','existing','create_allowed')),
  auth_strategy TEXT NOT NULL DEFAULT 'none' CHECK (auth_strategy IN
    ('none','human_password_manager','human_passwordless','muse_secure_store')),
  documents_json TEXT,
  outbound_fields_json TEXT,
  account_domain TEXT,
  account_email TEXT,
  account_state TEXT,
  account_verified_at TEXT,
  consent_at TEXT,
  packet_json TEXT,
  packet_sha TEXT,
  report_json TEXT,
  report_sha TEXT,
  report_seq INT DEFAULT 0,
  corrections_json TEXT,
  submission_approved_at TEXT,
  approved_report_sha TEXT,
  submitted_at TEXT,
  confirmation_ref TEXT,
  receipt_path TEXT,
  outcome TEXT,
  assessment_type TEXT,
  assessment_deadline TEXT,
  assessment_status TEXT,
  interview_stage TEXT,
  interview_dates_json TEXT,
  followup_due TEXT,
  notes TEXT,
  CHECK (submitted_at IS NULL OR submission_approved_at IS NOT NULL),
  UNIQUE (role_id, attempt)
);
CREATE TABLE IF NOT EXISTS ats_accounts (
  id INTEGER PRIMARY KEY,
  domain TEXT NOT NULL,
  tenant TEXT NOT NULL,
  email_alias TEXT NOT NULL,
  auth_strategy TEXT NOT NULL CHECK (auth_strategy IN
    ('none','human_password_manager','human_passwordless','muse_secure_store')),
  vault_item_hint TEXT,
  state TEXT NOT NULL DEFAULT 'unknown' CHECK (state IN ('unknown','verified','pending_email','blocked')),
  last_verified_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (domain, tenant, email_alias)
);
CREATE TABLE IF NOT EXISTS muse_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  application_id INT NOT NULL REFERENCES applications(id),
  kind TEXT NOT NULL CHECK (kind IN ('START_APPLICATION','RESUME_AUTH','CONFIRM_SUBMIT','STATUS')),
  transport TEXT NOT NULL CHECK (transport IN ('auto','manual')),
  nonce TEXT UNIQUE NOT NULL,
  side_chat_ref TEXT,
  status TEXT NOT NULL,
  sentinel_log_json TEXT,
  sent_at TEXT,
  polled_at TEXT,
  done_at TEXT,
  raw_reply TEXT,
  error_code TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entity TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  type TEXT NOT NULL,
  payload_json TEXT,
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS scrape_runs_source ON scrape_runs(source_id, id DESC);
CREATE INDEX IF NOT EXISTS cv_versions_role ON cv_versions(role_id, id);
CREATE INDEX IF NOT EXISTS cv_reviews_version ON cv_reviews(cv_version_id, id);
CREATE INDEX IF NOT EXISTS cv_reviews_queue ON cv_reviews(id) WHERE status = 'queued';
CREATE INDEX IF NOT EXISTS cv_patches_review ON cv_patches(review_id, id);
CREATE INDEX IF NOT EXISTS cover_letters_role ON cover_letters(role_id, id);
CREATE INDEX IF NOT EXISTS cl_reviews_version ON cl_reviews(cover_letter_id, id);
CREATE INDEX IF NOT EXISTS cl_patches_review ON cl_patches(review_id, id);
CREATE INDEX IF NOT EXISTS muse_jobs_application ON muse_jobs(application_id, kind, id);
CREATE INDEX IF NOT EXISTS events_entity ON events(entity, entity_id, id);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;

-- Role identity indexes
CREATE UNIQUE INDEX IF NOT EXISTS roles_url_hash ON roles(url_hash) WHERE url_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS roles_dedup_key ON roles(dedup_key);
