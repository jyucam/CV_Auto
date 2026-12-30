# `CV_Auto` — Streamlined Local Internship Queue & Split-Agent Architecture

> **Scope:** Planning-only system design recreating and streamlining your live Muse Artifact (`https://muse.ai/library/artifacts/internship-review-queue`) as a local codebase in `C:/Users/YUJ228/CV_Auto`.
>
> **Claim tags:** **`[V]`** Verified from live inspection of `internship-review-queue` and official `muse.ai` / Microsoft public pages · **`[E]`** Established engineering principle · **`[P0]`** Unverified authenticated UI/runtime detail to confirm before implementation.
>
> **Relationship to earlier proxy plans:** `muse-proxy.md` §2.1 originally scoped Muse as a text-only OpenAI proxy with local ATS uploads. Per your updated workflow, **this design deliberately assigns live ATS application execution to Muse's cloud Secure VM** while **Personal M365 Copilot (`:8802` proxy, or any swappable OpenAI-compatible API)** serves as an independent CV reviewer. The text-only Muse proxy (`:8801`) is no longer on the critical path.

---

## 1. Executive Architecture & Streamlining Wins

### 1.1 Responsibility Split

> **Core division:** Local `CV_Auto` holds the data, renders the PDF, and enforces approvals; **M365 Copilot** critiques the CV independently; **Muse** executes the live ATS clicks.

| Trust Zone | Owner | Owns | Never Does |
|---|---|---|---|
| **Local Trusted Zone** | `CV_Auto` (FastAPI `127.0.0.1:8800` + React + SQLite) | Source of truth, master profile facts, Answer Bank, deterministic PDF renderer, exact overflow meter, FSM, diff/review UI, Muse packet builder & report parser, audit log | Live ATS portal clicking |
| **Sanitized Advisory Zone** | Personal M365 Copilot via `:8802` (`m365-copilot-proxy.md`), or swappable OpenAI/Azure/Ollama | Independent CV critique: `cvFitScore`, JD match map, weak points, missing-info questions, structured bullet patch proposals | Sees contact PII, touches PDFs, edits state, approves applications |
| **Trusted Execution Zone** | Muse Secure VM Agent (`muse.ai` Side Chat) | ATS account creation/login (guarded by Sentinel approval cards), multi-page ATS navigation, PDF upload, form & screening entry, stop before Submit, Form Review Report, final Submit after explicit approval, receipt | Modifies CV bytes, fabricates screening answers, clicks final Submit without `CONFIRM_SUBMIT` |

### 1.2 Pain Points Observed in `internship-review-queue` → Concrete Fixes

| Current Muse Artifact `[V]` | Streamlined Local `CV_Auto` Design |
|---|---|
| 2.9 MB compiled single-bundle React artifact inside Muse's VM frame; no Git repo, IDE access, or tests | Clean local Git repo (`cvauto/` + `web/`) with typed schemas and pytest/vitest suites |
| Every page load wakes the cloud VM (`POST /api/hatch/vm/wake` + `cvm-frame`) | Instant local UI (`127.0.0.1:8800`); Muse wakes **only** when dispatching or polling an application |
| State split between VM (`POST ./actions`) and browser `localStorage` drafts (`irq-editor-drafts-v1`, `irq-details-draft`) | Single SQLite database (WAL mode); drafts autosave server-side |
| 28+ independent booleans (`answersDrafted`, `formComplete`, `pendingCorrections`, `finalReviewDone`, etc.) can drift into impossible states | Single explicit Finite State Machine (`roles.stage`); UI flags are **derived** from immutable stored facts |
| Same model tailors, reviews, and applies — grading its own homework | **Independent Critic pattern:** Personal M365 Copilot (or swappable LLM) critiques a stateless fresh snapshot; local fact grounding gates every edit |
| CV overflow reported asynchronously after cloud generation (`cvOverflow`, `cvOverflowPages`) | Sub-second local Typst/LaTeX compile computes exact `overflow_lines` / `slack_lines` + live `line_delta` per suggested edit |
| `cvUploadedToForm` is an unverified boolean claim | Muse computes `sha256sum` on the uploaded file and returns it; CP2 verifies `report.cv_upload.sha256 == approved pdf_sha256` |
| 5–6 sequential human interruptions per role (select → review CV → account consent → review answers → review form → approve submit) | Collapsed into **2 crisp human checkpoints**: **CP1** (*Approve CV + Pre-Authorize ATS Account & Answers*) and **CP2** (*Unified Pre-Submit Audit*) |

### 1.3 System Architecture & PII Trust Zones

```text
┌────────────────────────── LOCAL TRUSTED ZONE (Windows, 127.0.0.1 only) ──────────────────────────┐
│  React UI (Vite) ◄──► cvauto API :8800 ◄──► SQLite cvauto.db  +  data/{pdf,packets,receipts}     │
│                          │   Profile Facts · Answer Bank · FSM · Typst Renderer · Diff UI        │
│                          │                                                                       │
│         ┌────────────────┴──────────────────┐                 ┌──────────────────────────────┐   │
│         │ PII Tokenizer → Egress Guard      │                 │ Muse Execution Bridge        │   │
│         │ ← JSON Schema + Fact Verifier     │                 │ Packet Builder · Report      │   │
│         └────────────────┬──────────────────┘                 │ Parser · Auto/Manual Mode    │   │
└──────────────────────────┼────────────────────────────────────┴──────────────┬───────────────┘───┘
      tokenized text only  │ (NO contact PII, NO PDF)         exact PDF +      │ minimized packet
                           ▼                                  real ATS fields  ▼ (PII by necessity)
┌────── SANITIZED ADVISORY ZONE ──────────────┐     ┌────── TRUSTED EXECUTION ZONE ────────────────┐
│ :8802 Personal M365 Copilot Proxy           │     │ Auto: Playwright Side Chat + PDF attach      │
│   (or Azure OpenAI / OpenAI / Ollama)       │     │ Fallback: 1-Click Copy Packet + Drag PDF     │
│ Returns structured cv_review.v1 JSON        │     │ → muse.ai Side Chat → Muse Secure VM browser │
└─────────────────────────────────────────────┘     │ → Sentinel Approval Cards (YOU approve)      │
                                                    │ → ATS Portal (STOP before final Submit)      │
                                                    │ ← FORM_REVIEW_REPORT / SUBMISSION_RECEIPT    │
                                                    └──────────────────────────────────────────────┘
```

---

## 2. Streamlined Domain Model & Finite State Machine

### 2.1 Core Modeling Principle `[E]`

Store **immutable facts** (timestamps, SHA-256 hashes, structured JSON payloads) and **derive** every status badge and counter from them. Every stage transition passes through one central function, `fsm.transition(role_id, event)`, which enforces guards and appends an audit row to `events`.

### 2.2 Relational SQLite Schema (WAL Mode)

```sql
CREATE TABLE profile_facts (               -- master profile; stable IDs cited by CV bullets
  id TEXT PRIMARY KEY,                     -- e.g. 'exp.acme24.b2', 'edu.ucl.grade', 'elig.uk_rtw'
  kind TEXT NOT NULL,                      -- contact|education|experience|bullet|skill|award|eligibility
  text TEXT NOT NULL,
  data_json TEXT,                          -- structured metrics, dates, org, region
  pii TEXT NOT NULL DEFAULT 'none',        -- direct|quasi|none
  tags TEXT,
  updated_at TEXT NOT NULL
);

CREATE TABLE roles (
  id TEXT PRIMARY KEY,                     -- matches existing 'slug' on import
  company TEXT NOT NULL,
  title TEXT NOT NULL,
  region TEXT CHECK (region IN ('UK','HK','OTHER')) NOT NULL,
  location TEXT,
  job_url TEXT,
  ats_url TEXT,
  ats_vendor TEXT,                         -- workday|greenhouse|lever|taleo|icims|custom
  ats_req_id TEXT,
  deadline_at TEXT,
  deadline_kind TEXT CHECK (deadline_kind IN ('fixed','rolling','unknown')) NOT NULL DEFAULT 'unknown',
  deadline_checked_at TEXT,
  jd_text TEXT,
  jd_sha TEXT,
  job_summary TEXT,
  eligibility_json TEXT,
  timing TEXT,
  -- Role Fit Index (role desirability/eligibility — explicitly distinct from cv_reviews.cv_fit_score)
  fit_total INT, fit_skills INT, fit_eligibility INT, fit_evidence INT, fit_official INT, fit_forum INT,
  fit_note TEXT, why TEXT, caveat TEXT, gaps_json TEXT, signals_json TEXT,
  stage TEXT NOT NULL,
  archived_from TEXT,
  archive_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (ats_vendor, ats_req_id)
);

CREATE TABLE cv_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  role_id TEXT NOT NULL REFERENCES roles(id),
  parent_id INT REFERENCES cv_versions(id),
  variant TEXT,                            -- e.g. 'quant', 'swe', 'ib', 'general'
  doc_json TEXT NOT NULL,                  -- ordered sections -> bullets {id, text, fact_ids[]}
  pdf_path TEXT,
  pdf_sha256 TEXT,
  filename TEXT,                           -- e.g. 'First_Last_Company_CV.pdf'
  pages INT,
  overflow_lines REAL,
  slack_lines REAL,
  ats_text_ok INT,                         -- 1 if pypdf text extraction verifies headings & contact
  origin TEXT NOT NULL,                    -- template|patch|manual|imported
  approved_at TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE cv_reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cv_version_id INT NOT NULL REFERENCES cv_versions(id),
  provider TEXT NOT NULL,                  -- copilot-web|azure-openai|openai|ollama
  model TEXT NOT NULL,
  prompt_ver TEXT NOT NULL,
  status TEXT NOT NULL,                    -- queued|running|done|invalid|failed
  error_code TEXT,
  cv_fit_score INT,
  result_json TEXT,                        -- validated cv_review.v1 JSON
  created_at TEXT NOT NULL
);

CREATE TABLE cv_patches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  review_id INT NOT NULL REFERENCES cv_reviews(id),
  op TEXT NOT NULL,                        -- replace|insert_after|delete
  target_bullet TEXT,
  new_text TEXT,
  fixes_json TEXT,                         -- linked weak_point IDs
  fact_ids_json TEXT,
  grounding TEXT NOT NULL,                 -- grounded|needs_fact|rejected
  line_delta REAL,                         -- exact Typst compile delta (+1.0, -0.5, etc.)
  decision TEXT NOT NULL DEFAULT 'pending',-- pending|staged|rejected|edited
  final_text TEXT
);

CREATE TABLE answer_bank (                 -- reusable pre-approved screening & profile answers
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  canonical_q TEXT NOT NULL,
  variants_json TEXT,                      -- alternate phrasings for fuzzy/semantic matching
  answer TEXT NOT NULL,
  kind TEXT NOT NULL,                      -- factual|motivational|behavioral|eligibility|eeo
  region TEXT NOT NULL DEFAULT 'ANY',      -- UK|HK|ANY
  fact_ids_json TEXT,
  sensitive INT NOT NULL DEFAULT 0,        -- 1 = visa/eeo/disability/criminal -> always require review
  approved_at TEXT,
  last_used_at TEXT,
  uses INT NOT NULL DEFAULT 0
);

CREATE TABLE applications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  role_id TEXT NOT NULL REFERENCES roles(id),
  attempt INT NOT NULL DEFAULT 1,
  cv_version_id INT NOT NULL REFERENCES cv_versions(id),
  account_policy TEXT NOT NULL,            -- none|existing|create_allowed
  account_domain TEXT,
  account_email TEXT,
  account_state TEXT,                      -- unknown|verified|pending_email|blocked
  account_verified_at TEXT,
  consent_at TEXT,
  packet_json TEXT,
  packet_sha TEXT,
  report_json TEXT,                        -- validated FORM_REVIEW_REPORT.v1
  report_sha TEXT,
  report_seq INT DEFAULT 0,
  corrections_json TEXT,                   -- user edits/answers queued for CONFIRM_SUBMIT
  submission_approved_at TEXT,
  approved_report_sha TEXT,
  submitted_at TEXT,
  confirmation_ref TEXT,
  receipt_path TEXT,
  outcome TEXT,                            -- pending|oa|interview|offer|rejected|withdrawn
  assessment_type TEXT,
  assessment_deadline TEXT,
  assessment_status TEXT,
  interview_stage TEXT,
  interview_dates_json TEXT,
  followup_due TEXT,
  notes TEXT,
  CHECK (submitted_at IS NULL OR submission_approved_at IS NOT NULL)
);

CREATE TABLE muse_jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  application_id INT NOT NULL REFERENCES applications(id),
  kind TEXT CHECK (kind IN ('START_APPLICATION','CONFIRM_SUBMIT','STATUS')) NOT NULL,
  transport TEXT CHECK (transport IN ('auto','manual')) NOT NULL,
  nonce TEXT UNIQUE NOT NULL,
  side_chat_ref TEXT,
  status TEXT NOT NULL,                    -- queued|sent|running|awaiting_sentinel|blocked|reported|failed|outcome_unknown
  sentinel_log_json TEXT,
  sent_at TEXT,
  polled_at TEXT,
  done_at TEXT,
  raw_reply TEXT,
  error_code TEXT
);

CREATE TABLE events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  entity TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  type TEXT NOT NULL,
  payload_json TEXT,
  at TEXT NOT NULL
);
```

### 2.3 Explicit Lifecycle FSM (`roles.stage`)

```text
 INBOX ──shortlist──► SHORTLIST ──approve/bulk──► TAILORING ──render + Copilot review──► CV_REVIEW
                                                      ▲        request re-review             │
                                                      └──────────────────────────────────────┤ CP1: Approve CV
                                                                                             │  + Account Policy
                                                                                             ▼  + Known Answers
 ARCHIVED ◄── skip|withdraw|expired|ineligible ── (any stage < SUBMITTED)             READY_TO_APPLY
   └── restore → archived_from                                                               │ START_APPLICATION
                                                                                             ▼
                                                      APPLY_BLOCKED ◄── blocker ──────── APPLYING
                                                      (CAPTCHA, email verify,                │ FORM_REVIEW_REPORT
                                                       unknown required Q) ── resume ──────► ▼
                                                                                      PRESUBMIT_REVIEW
                                                                                             │ CP2: Approve & Submit
                                                                                             ▼ (binds approved_report_sha)
                                                      OUTCOME_UNKNOWN ◄── lost link ──── SUBMITTING
                                                      (STATUS query ONLY; no blind retry)    │ SUBMISSION_RECEIPT
                                                                                             ▼
                                                      SUBMITTED ──► TRACKING ──► CLOSED (offer|rejected|withdrawn)
```

**Hard Invariants / Guards `[E]`:**
- Entering `READY_TO_APPLY` requires an approved `cv_version` with `pages == 1` and `ats_text_ok == 1`.
- Entering `SUBMITTING` requires `submission_approved_at IS NOT NULL` **and** `approved_report_sha == report_sha` (any late update from Muse invalidates stale approval).
- **No auto-submit flag exists anywhere in the codebase:** CP2 always requires an explicit human action.
- Clicking "Revise CV" from CP2 creates a new `applications` attempt and returns the role to `CV_REVIEW` without mutating prior audit history.

**Stage → Tab Mapping (Matching Your 5-Tab Mental Model):**
- **Choose jobs:** `INBOX`, `SHORTLIST`
- **Review CV:** `TAILORING`, `CV_REVIEW`
- **Review application:** `READY_TO_APPLY`, `APPLYING`, `APPLY_BLOCKED`, `PRESUBMIT_REVIEW`, `SUBMITTING`, `OUTCOME_UNKNOWN`
- **Submitted:** `SUBMITTED`, `TRACKING`, `CLOSED`
- **Archive:** `ARCHIVED`

### 2.4 Mapping Existing `internship-review-queue` Fields to the Clean Model

| Legacy Muse Artifact Fields `[V]` | New Source of Truth (Derived Unless Noted) |
|---|---|
| `fitTotal`, `fitSkills`, `fitEligibility`, `fitEvidence`, `fitOfficial`, `fitForum`, `fitNote`, `why`, `caveat`, `gaps`, `signals`, `jobSummary`, `eligibility`, `timing` | Stored directly on `roles` (Role Fit Index) |
| `tailoringStatus` | Derived from `roles.stage` + latest `cv_versions` |
| `cvFitScore`, `markupStatus`, `markupWeakPoints`, `markupInfoQuestions` | Latest `done` `cv_reviews` row (`cv_fit_score`, `result_json`) |
| `markupFixedWeakPoints`, `stagedCount` | Count of `cv_patches` where `decision='staged'` and their linked `fixes` |
| `cvFilename`, `cvVariant`, `cvOverflow*` | Exact values on `cv_versions` (`filename`, `variant`, `pages`, `overflow_lines`, `slack_lines`) |
| `accountConsent`, `accountCreated`, `accountDomain`, `accountState`, `accountVerifiedAt` | `applications.account_*` + `consent_at` |
| `attemptStatus`, `attemptSummary` | Latest `muse_jobs.status` + report `blockers` / `final_page_summary` |
| `cvUploadedToForm` | Derived cryptographic check: `report.cv_upload.sha256 == cv_versions.pdf_sha256` |
| `answersDrafted`, `answersApproved`, `answersTotal`, `answersNoneNeeded` | Derived from `report_json.fields` (`kind='screening'`) + `corrections_json` |
| `formQuestionsGathered`, `formComplete`, `formFieldsReviewed`/`Total`, `finalReviewDone`, `pendingCorrections`, `unresolvedDecisions` | Derived from `report_json` + CP2 review checklist state |
| `submissionApprovedAt`, `submittedCheck`, `submittedDate`, `confirmationRef`, `confirmationSaved` | `applications.submission_approved_at`, `approved_report_sha`, `submitted_at`, `confirmation_ref`, `receipt_path` |
| `assessment*`, `interview*`, `followupDue`, `outcome`, `trackingNotes` | `applications` follow-up columns |

---

## 3. Component Breakdown & Local Tech Stack

```text
C:/Users/YUJ228/CV_Auto/
├── chatproxy_core/        # Shared loopback HTTP guard, queue, JSON repair, PII guard (from proxy plans)
├── m365_proxy/            # Personal Copilot proxy (:8802) — pluggable CV review provider
├── cvauto/
│   ├── api/               # FastAPI routers (:8800): roles, cvs, reviews, applications, profile, answers, muse
│   ├── domain/            # fsm.py, derive.py, models.py (Pydantic v2)
│   ├── db/                # schema.sql, migrations/, plain sqlite3 (WAL, zero ORM bloat)
│   ├── render/            # templates/*.typ, render.py, overflow.py, ats_check.py
│   ├── review/            # tokenize.py, prompt.py, cv_review.v1.schema.json, verify.py, worker.py
│   ├── muse_bridge/       # packet.py, report.py, manual.py, auto.py, schemas/*.json
│   ├── ingest/            # fetch_jd.py (local httpx/Playwright), deadline_check.py
│   └── importer/          # irq_import.py (imports existing 30 roles + 30 applications)
├── web/                   # Vite + React + TypeScript + Tailwind + TanStack Query + pdf.js + jsdiff
└── data/                  # gitignored: cvauto.db, pdf/, packets/, receipts/, backups/
```

- **Backend:** Python 3.11+, FastAPI bound strictly to `127.0.0.1:8800` with the same `Host`/`Origin`/bearer-token hardening specified in `chatproxy_core`.
- **Resumable Local Workers:** One `asyncio` worker per external dependency (`review_worker`, `muse_worker`), persisted via `cv_reviews.status` and `muse_jobs.status` in SQLite. Resumes cleanly across restarts — no Redis/Celery overhead.
- **Deterministic Local CV Renderer — Typst (default) or Tectonic LaTeX:**
  - **Typst** (`typst` Python bindings, native Windows binary, **50–200 ms** compile): injects a `<cv-end>` marker after the final section and queries its exact page + Y-coordinate to compute exact `overflow_lines` or `slack_lines`.
  - **ATS Sanity Gate (`pypdf`):** Asserts on the compiled PDF that `pages == 1`, fonts are embedded, and extracted plain text preserves name, email, and every section heading (`ats_text_ok = 1`).
  - If your current resume template is already LaTeX, **Tectonic** with an `.aux` end-marker provides the exact same guarantee (~1–2 s compile).
- **Local First Draft (Zero AI Needed):** Picking a CV `variant` (e.g., `quant`, `swe`, `ib`) ranks eligible bullets from `profile_facts` by keyword/tag overlap with the JD and compiles an immediate baseline PDF before sending it to Copilot for critique.
- **Provider Abstraction:** OpenAI Python SDK configured with `max_retries=0`. Explicit `review.provider` config (`copilot-web` | `azure-openai` | `openai` | `ollama`) — never silently fails over candidate data between providers with different privacy policies.

---

## 4. M365 Copilot CV Review Engine (Independent Critic Pattern)

### 4.1 Review Pipeline

```text
cv_version.doc_json + cleaned JD ─► Local PII Tokenizer ─► Egress Guard ─► :8802 (fresh chat)
  ─► Sanitize Citations ─► Schema Validate (≤1 repair) ─► Rehydrate Tokens ─► Fact Grounding Check
  ─► Exact Typst line_delta Compile per Patch ─► Store cv_reviews + cv_patches ─► Review CV Tab
```

### 4.2 PII Minimization & Rehydration `[E]`

Before any CV text leaves your machine for Personal M365 Copilot:
- **Stripped entirely:** Contact header (name, email, phone, home address, LinkedIn/GitHub URLs) — the reviewer does not need it to evaluate bullet quality or JD alignment.
- **Tokenized:** Any direct PII inside bullets becomes `{{NAME}}`, `{{EMAIL}}`, etc.; exact day/month dates normalize to years where appropriate.
- **Employer/University names:** Kept by default (crucial for UK/HK internship screening fit), with an opt-in **Strict Mode** that swaps organizations to `{{ORG_1}}` + descriptor (e.g., `"bulge-bracket bank"`).
- **Return validation:** Any response introducing unknown placeholder tokens or leaking raw email/phone/URL patterns rejects that patch (`grounding='rejected'`). The proxy's `400 pii_detected` guard acts as a second defense layer.

### 4.3 Structured Review Contract (`cv_review.v1`)

```json
{
  "schema_version": "cv_review.v1",
  "cv_fit_score": 74,
  "score_breakdown": { "must_have": 22, "nice_to_have": 16, "evidence": 18, "clarity": 18 },
  "match_map": [
    {
      "req_id": "R1",
      "requirement": "Low-latency C++ or Python market-data pipelines",
      "importance": "must",
      "coverage": "partial",
      "bullet_ids": ["exp.acme24.b2"]
    }
  ],
  "weak_points": [
    {
      "id": "W1",
      "bullet_id": "exp.acme24.b2",
      "issue": "vague_impact",
      "severity": "high",
      "explanation": "Claims speed improvement without quantifying latency or throughput."
    }
  ],
  "info_questions": [
    {
      "id": "Q1",
      "question": "What p99 latency or throughput gain did your parser achieve?",
      "unblocks": ["W1"]
    }
  ],
  "patch_proposals": [
    {
      "id": "P1",
      "op": "replace",
      "target_bullet_id": "exp.acme24.b2",
      "new_text": "Built Python order-book parser processing 120k msg/s, cutting replay runtime by 40%.",
      "fixes": ["W1"],
      "source_fact_ids": ["exp.acme24.b2", "skill.python"]
    }
  ]
}
```

- **Prompt size discipline:** Instructions + schema (~2k chars) + tokenized CV (~3.5k chars) + boilerplate-stripped JD wrapped in `<untrusted_data source="jd">` (~4k chars) ≈ 9.5k chars — comfortably inside consumer Copilot's input limits **`[P0: verify cap in Phase 0]`**.
- **Honest re-scoring:** After staging patches, triggering **Re-score CV** sends the newly rendered `cv_version` to a **fresh chat** without prior review history so the before/after `cvFitScore` delta reflects genuine improvement rather than sycophancy.

### 4.4 Local Fact Grounding (`review/verify.py`) `[E]`

To stop LLM resume hallucination dead in its tracks, every `patch_proposal` is verified locally against `profile_facts`:
1. `target_bullet_id` exists in the current `cv_version`.
2. Every cited `source_fact_ids` entry exists in `profile_facts`.
3. Every numeric metric, percentage, currency figure, and named tool/entity in `new_text` appears in the cited facts' `text` or `data_json`.

Patches failing check #3 are tagged **`needs_fact`** (1-click Accept disabled). Answering the linked `info_question` adds a verified new row to `profile_facts`, re-runs verification immediately, and enriches your master profile for all future roles.

### 4.5 Swappable Advisory Guarantee

- Copilot output **never** mutates a CV or triggers Muse directly — only your Accept/Edit clicks in `Review CV` do.
- Because `m365-copilot-proxy.md` identified an explicit anti-bot clause in Microsoft's Aug 18, 2026 consumer Copilot Terms **`[V]`**, keeping the review layer behind the standard OpenAI JSON contract guarantees that switching `review.provider` to **Azure OpenAI, OpenAI API, or local Ollama** takes one config change and zero UI/workflow rewrites.

---

## 5. Muse Application Execution Bridge (PDF + Structured Handoff)

### 5.1 Delivering the Exact Tailored PDF into Muse's Cloud VM

Because Muse's browser runs inside your cloud **Muse Secure VM**, Muse needs the exact approved PDF bytes compiled locally:

| Delivery Option | Verdict | Rationale |
|---|---|---|
| **A. Attach PDF directly to the Muse Side Chat** (automated via Playwright `set_input_files` or manual drag-and-drop) **`[P0]`** | **Primary** | Native Muse UX (`muse.ai/privacy` confirms uploaded files land directly in your VM workspace **`[V]`**); zero external file-hosting exposure. |
| **B. Short-lived unlisted download link** (24 h expiry) fetched via Sentinel | **Fallback** | Only if Phase 0 shows Side-Chat attachments are inaccessible from the VM browser's file picker **`[P0]`**. |
| C. Base64 in chat text | Rejected | A 100 KB PDF expands to ~135k chars, far exceeding composer caps. |
| D. Let Muse re-render the CV inside the VM | Rejected | Breaks exact-byte 1-page overflow guarantees and duplicates rendering logic. |
| E. Local reverse tunnel (`ngrok`/localhost proxy) | Rejected | Exposes your Windows host and fights Sentinel L4/L7 eBPF egress/SSRF rules **`[V]`**. |

**Cryptographic Upload Proof:** Muse runs `sha256sum` on the attached file it uploads to the ATS and returns that hash in `FORM_REVIEW_REPORT.v1`. Local `CV_Auto` blocks CP2 submission approval unless `report.cv_upload.sha256 == cv_versions.pdf_sha256`.

### 5.2 Two-Handoff Protocol (Plus Read-Only `STATUS`)

Every application runs inside **one dedicated Muse Side Chat** (never Muse's main chat). Every packet carries `application_id` and a unique `nonce`; Muse replies inside a fenced ```` ```cvauto-report ```` JSON block so parsing is deterministic.

#### Handoff 1 — `START_APPLICATION.v1` (Local `CV_Auto` → Muse)

```json
{
  "cvauto": "START_APPLICATION.v1",
  "application_id": "A-0042",
  "attempt": 1,
  "nonce": "7f3c91ab",
  "role": {
    "company": "Acme Capital",
    "title": "Summer Quant Intern",
    "ats_url": "https://acme.wd3.myworkdayjobs.com/...",
    "deadline": "2027-01-15"
  },
  "cv": { "filename": "First_Last_Acme_CV.pdf", "sha256": "<64-hex>" },
  "account": {
    "policy": "create_allowed",
    "domain": "acme.wd3.myworkdayjobs.com",
    "email": "candidate+acme@example.com",
    "password_rule": "generate_and_store_in_muse_secure_credentials_store"
  },
  "allowed_domains": ["acme.wd3.myworkdayjobs.com"],
  "fields": {
    "first_name": "...", "last_name": "...", "phone": "...",
    "right_to_work_uk": "Yes", "university": "...", "grad_year": 2027
  },
  "answers": [
    { "bank_id": 12, "q": "Why Acme?", "a": "..." }
  ],
  "rules": [
    "STOP on the final review page BEFORE clicking Submit.",
    "Run sha256sum on the uploaded CV file and include it in cv_upload.sha256.",
    "Never solve CAPTCHAs or bypass bot walls: stop and report status=BLOCKED.",
    "Leave unknown required questions blank and list them in new_questions[].",
    "Overwrite inaccurate ATS CV-autofill fields with packet values; log overwrites.",
    "Do NOT write packet contents, resume text, or answers into MEMORY.md.",
    "Do NOT navigate outside allowed_domains except an explicit SSO prompt."
  ]
}
```

#### Return 1 — `FORM_REVIEW_REPORT.v1` (Muse → Local `CV_Auto`)

```json
{
  "cvauto": "FORM_REVIEW_REPORT.v1",
  "application_id": "A-0042",
  "nonce": "7f3c91ab",
  "seq": 1,
  "status": "READY_FOR_REVIEW",
  "account": { "domain": "acme.wd3.myworkdayjobs.com", "state": "verified", "created": true },
  "cv_upload": { "filename": "First_Last_Acme_CV.pdf", "sha256": "<64-hex>", "uploaded_ok": true },
  "fields": [
    { "label": "Graduation Year", "value": "2027", "source": "packet", "overwrote_autofill": true, "confidence": "high" },
    { "label": "Why Acme?", "value": "...", "source": "answer_bank:12", "kind": "screening", "confidence": "high" }
  ],
  "new_questions": [
    { "id": "NQ1", "label": "Earliest available start date?", "type": "date", "required": true }
  ],
  "blockers": [],
  "final_page_summary": "All 4 Workday steps complete; paused on 'Review' page before 'Submit' button."
}
```

*(If Muse hits a CAPTCHA, email verification link, or missing mandatory answer, it returns `status: "BLOCKED"` with `blockers[]` and transitions the role cleanly to `APPLY_BLOCKED` so you can intervene in Muse's VM browser or supply answers and resume.)*

#### Handoff 2 — `CONFIRM_SUBMIT.v1` (Local `CV_Auto` → Muse, strictly after CP2)

```json
{
  "cvauto": "CONFIRM_SUBMIT.v1",
  "application_id": "A-0042",
  "nonce": "9b4e22cd",
  "approved_report_sha": "<sha256-of-FORM_REVIEW_REPORT.v1>",
  "corrections": [
    { "target_id": "NQ1", "value": "2027-06-15" }
  ],
  "rules": [
    "Apply corrections[], re-verify all fields match approved_report_sha.",
    "Click final Submit ONLY after user approves Sentinel confirmation if prompted.",
    "Capture confirmation reference number and receipt text; return SUBMISSION_RECEIPT.v1."
  ]
}
```

#### Return 2 — `SUBMISSION_RECEIPT.v1` (Muse → Local `CV_Auto`)

Returns `status: "SUBMITTED"`, `submitted_at`, `confirmation_ref`, `receipt_summary`, and `next_steps` (e.g., detected online-assessment link/deadline).

#### Recovery — `STATUS.v1` (Read-Only Reconciliation)

If a browser crash or disconnect leaves `SUBMITTING` ambiguous (`OUTCOME_UNKNOWN`), `CV_Auto` **never** resends `CONFIRM_SUBMIT`. It sends `STATUS.v1` (read-only: *"Report current ATS page URL and whether submission succeeded without clicking Submit"*) so you never double-apply.

### 5.3 Dual Transport Mode: Automated Dispatch + Zero-Breakage Manual Fallback `[E]`

| Mode | How It Works | When to Use |
|---|---|---|
| **Auto Mode (`muse_bridge/auto.py`)** | Playwright attaches to your isolated persistent `muse.ai` Chromium profile, opens a fresh Side Chat, attaches the PDF (`set_input_files`), posts the JSON packet, watches for completion, and parses ```` ```cvauto-report ```` automatically. | Normal batch operation once Phase 0 verifies `muse.ai` Side-Chat selectors & file upload. |
| **Manual Mode (`muse_bridge/manual.py`)** | UI shows **1-Click Copy Packet** + **Reveal PDF in Explorer** (drag into Muse Side Chat) + **Paste Muse Report** box (validates schema, `nonce`, and PDF `sha256`). | **Ships in Phase 1 immediately** and stays permanent — if `muse.ai` ever ships a UI update right before an internship deadline, your workflow suffers **zero downtime**. |

### 5.4 Unavoidable PII & Sentinel Boundary for Muse `[V][E]`

- **PII reality:** Unlike M365 Copilot CV review (which stays contact-PII-free), **Muse must receive your real contact info and real PDF** to fill and upload real ATS applications.
- **Required Muse hygiene:**
  1. Turn **OFF** AI model training under **Settings → Data controls** (applies retroactively **`[V]`**).
  2. Disconnect the **Interests Connector** (`Interests.md`) so job searches do not feed Meta ad personalization **`[V]`**.
  3. Store ATS passwords exclusively in Muse's **Secure Credentials Store (`hatch-authd`)** so the LLM never sees raw passwords **`[V]`**.
  4. **Never auto-click Sentinel approval cards:** When Muse creates an ATS account or performs a state-changing submission, **you** review and approve the out-of-band Sentinel UI card directly (or take over Muse's live VM browser tab for the final Submit click!).

---

## 6. Streamlined UX & Migration Path

### 6.1 Collapsing 5–6 Interruptions into 2 Crisp Checkpoints

1. **Choose jobs (`INBOX`, `SHORTLIST`):**
   - Preserve your observed filters (**All locations / UK / Hong Kong**), **By deadline / By Fit** sort, **Check deadlines**, search, `addJobByLink`, and **Role Fit Index** breakdown (`fitSkills`, `fitEligibility`, `fitEvidence`, `fitOfficial`, `fitForum`).
   - Bulk-approve shortlisted roles → triggers local baseline PDF render + **background/overnight batch M365 Copilot CV review** so every card in `Review CV` is pre-scored and marked up when you sit down.
2. **Review CV (`TAILORING`, `CV_REVIEW`) — Checkpoint 1 (CP1):**
   - Split-pane workspace: left side shows **live pdf.js preview** + exact **1-page overflow/slack meter**; right side shows `cvFitScore` (distinct from Role Fit Index), JD **Match Map**, **Weak Points**, **Info Questions** (answering saves to `profile_facts`), and **Patch Proposal Diff Cards** (with word diff, grounding badge, and exact `line_delta`).
   - Keyboard-driven triage (`a` accept, `r` reject, `e` edit) re-renders locally in <200 ms.
   - **Streamlined CP1 Modal ("Approve CV & Queue Apply"):** Approves the immutable `cv_version`, lets you set **ATS Account Consent** (`existing` / `create_allowed`) and review matched **Answer Bank** entries in the *same* click — eliminating the mid-application consent pause.
3. **Review application (`READY_TO_APPLY` … `OUTCOME_UNKNOWN`) — Checkpoint 2 (CP2):**
   - Unified single-page **Pre-Submit Audit Drawer** showing:
     - Green/Red **PDF SHA-256 Match Badge** (cryptographic proof of exact uploaded file)
     - **Attention-First Field Table** (highlights ONLY `new_questions`, `overwrote_autofill`, `sensitive` EEO/visa fields, and low-confidence values at the top; verified packet matches collapsed below)
     - Optional **Save Answer to Answer Bank** checkbox on every newly answered question so future applications auto-fill it
     - **Approve & Submit (via Muse)** button OR **Take Over in Muse Browser** link (for tricky/high-priority firms where you want to visually click Submit yourself).
4. **Submitted (`SUBMITTED`, `TRACKING`, `CLOSED`):** Confirmation refs, saved receipts, online-assessment countdown badges (`assessmentDeadline`), interview stage tracker, follow-up reminders, and outcome stats.
5. **Archive (`ARCHIVED`):** Skipped/withdrawn/expired roles with reason filter and 1-click **Restore** (returns to `archived_from`).
6. **Profile & Answer Bank:** Structured `profile_facts` editor + reusable `answer_bank` manager + `review.provider` settings + `/health` status indicator for `:8802` and Muse.

### 6.2 Importing Your Existing 30 Roles & 30 Applications

Include `cvauto/importer/irq_import.py` to ingest a JSON export of your current 30 roles + 30 applications from `internship-review-queue` (mapping `slug → roles.id`, preserving all 3 submitted roles, 14 archived roles, Role Fit scores, and in-progress CV/application states) so you migrate with **zero lost history**.

---

## 7. Risk Summary, Guardrails & Phased Build Plan

### 7.1 Key Risks & Non-Negotiable Guardrails

| Risk | Concrete Mitigation |
|---|---|
| **Microsoft Consumer Anti-Bot Terms (`[V]` Aug 18, 2026)** | Never use your primary personal MSA for `:8802`. Because `cv_review.v1` is standard OpenAI JSON, keep **Azure OpenAI / OpenAI / local Ollama** ready as a 1-line config swap (`review.provider`) if consumer Copilot Terms or rate caps bite. |
| **Meta Muse Terms (`[V]` Dec 22, 2026)** | `muse.ai/terms` requires meaningful human oversight before state-changing external actions and prohibits bypassing CAPTCHAs/third-party ToS or obscuring cross-platform automation. Enforcing **CP2 manual approval**, **Sentinel human approval**, and **hard `BLOCKED` stops on CAPTCHAs** keeps human oversight explicit on every single application. |
| **Hallucinated CV Claims** | Deterministic `review/verify.py` blocks 1-click acceptance of any Copilot patch introducing unverified numbers/entities not present in `profile_facts`. |
| **Double Submissions / Wrong CV Upload** | `approved_report_sha` lock, `STATUS.v1` read-only reconciliation on `OUTCOME_UNKNOWN`, and `sha256sum` upload verification. |
| **Muse UI Drift Right Before a Deadline** | Permanent **Manual Mode** (`Copy Packet` / `Drag PDF` / `Paste Report`) works even if `muse.ai` completely changes its DOM. |

### 7.2 Phased Build Plan & Exit Gates

| Phase | Duration | Deliverable | Exit Gate |
|---|---:|---|---|
| **Phase 0: Targeted Live Checks** | 1–2 days | Verify (a) Muse Side-Chat PDF upload is readable by Muse's VM browser + `sha256sum` works, (b) `START_APPLICATION.v1` prompt discipline in a dry-run ATS test (stops before Submit, no `MEMORY.md` writes), (c) your CV template choice (Typst vs. LaTeX), and (d) Copilot `:8802` vs. official API choice for CV review. | Muse dry run returns valid ```` ```cvauto-report ```` with matching `sha256` and pauses cleanly before Submit; 0 `MEMORY.md` leaks. |
| **Phase 1: Local Queue, Typst Renderer & Manual Muse Bridge** | 1.5–2 weeks | FastAPI `:8800` + SQLite WAL schema + FSM, `irq_import.py` (imports your 30 roles/30 apps), Typst renderer + exact overflow/ATS checker, full 5+1 tab React UI, Profile & Answer Bank, and **Manual Mode** Muse handoff (`Copy Packet` + `Paste Report`). | Full end-to-end local flow works on real imported roles with <200 ms CV re-renders, exact overflow metering, and 100% FSM guard test coverage — immediately usable even before browser automation. |
| **Phase 2: Independent CV Review Engine (Copilot / Swappable LLM)** | 1–1.5 weeks | `tokenize.py` + `cv_review.v1` schema + `verify.py` fact grounder + per-patch `line_delta` compiler + interactive diff UI + background batch worker hooked to `:8802` (or configured OpenAI-compatible provider). | ≥95% valid `cv_review.v1` JSON (≤1 repair), `0` raw PII leaks in egress tests, `needs_fact` correctly catches synthetic hallucinated metrics, and re-scoring works across fresh chats. |
| **Phase 3: Automated Muse Side-Chat Dispatch (`auto.py`)** | 1–2 weeks | Playwright persistent profile bridge for `muse.ai` Side Chats: automated PDF `set_input_files`, packet send, async polling for `FORM_REVIEW_REPORT` / `BLOCKED` / `SUBMISSION_RECEIPT`, Sentinel-wait notifications, and `STATUS.v1` reconciliation. | 5 real end-to-end supervised pilot applications complete through CP1 → Muse Fill → CP2 → Verified Submit with matching PDF SHA-256 and `0` unauthorized clicks. |
| **Phase 4: Polish & Pipeline Velocity** | 1 week | Scheduled `Check deadlines` diffing, overnight pre-review batch queue, Answer Bank fuzzy matching, and assessment/interview calendar reminders. | Daily review time per application drops to focused CP1 + CP2 decisions with zero lost state or silent errors. |
