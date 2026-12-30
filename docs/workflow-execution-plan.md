# CV_Auto — 4-Workflow Execution Plan

Concrete engineering blueprint for expanding `CV_Auto` (`cvauto/`, `m365_proxy/`, `muse_proxy/`, `web/`) into an end-to-end job search and application pipeline: **Token-Free Job Scraper → 2-Level Job Fit Analysis → CV & Cover Letter Tailoring → Muse Automated Apply**.

---

## 1. Locked System Defaults & Baseline Gap

### System Defaults
| Parameter | Decision |
| --- | --- |
| **LLM Provider** | `m365_proxy` (`copilot-consumer-web`, `127.0.0.1:8802`, `max_prompt_chars=8000`, `daily_cap=150`); `openai` / `azure-openai` / `ollama` remain explicit switchable alternatives with no silent failover. |
| **Job Fit Thresholds** | Level 1 runs locally at 0 tokens on every ingested role; Level 2 auto-queues when **`L1 >= 75`** (with zero hard blockers), capped at **`25/day`** (configurable in Settings), plus manual trigger on any card. |
| **CV Generation Strategy** | **3–5 reusable role-family archetypes** (e.g., `swe`, `quant`, `startup`, `ai-ml`, `ib`, editable in Profile) + **0-token deterministic assembly** via `build_draft()` from `profile_facts`; LLM tokens are reserved strictly for JD-specific delta patches. |
| **Cover Letters** | **Opt-in per role** (toggled manually or recommended by L2), compiled via Typst 1-page PDF from a modular block bank + grounded LLM tailoring. |
| **Password Management** | Dedicated **free job-applications-only Bitwarden vault** (zero personal credentials, synced to desktop Firefox) + per-employer email aliases. Accountless ATS boards use `auth_strategy: none`; account-gated portals default to `human_password_manager`. |
| **Scraper Sources & Regions** | Managed dynamically via UI and `job_sources` config (target company slugs, startup feeds, and region filters populated via the Sources drawer). |

### Current Repo Baseline vs. Target Additions
| Workflow | Existing Foundation | New / Modified Components |
| --- | --- | --- |
| **1. Scraper** | Single-link `fetch_jd()` with IP-pinned SSRF guard (`_public_target()`), ATS detection (Workday/Greenhouse/Lever/Taleo/iCIMS), deadline extraction (`cvauto/ingest/fetch_jd.py`). | `cvauto/ingest/scraper/` adapters (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, HN/JSON/RSS feeds), `job_sources` + `scrape_runs` tables, tenant-scoped dedup, Sources API + UI drawer. |
| **2. Job Fit** | `roles.fit_*` columns (`schema.sql`), `profile_facts` + `master_notes`, `ReviewClient`. | `cvauto/fit/level1.py` (deterministic gates/taxonomy/BM25), `cvauto/fit/level2.py` (`role_fit.v1`), `role_fit_scores` table, Choose Jobs L1/L2 badges & sort, Settings threshold/budget controls. |
| **3. CV & CL Tailoring** | Deterministic `build_draft()` (`draft.py`), Typst 1-page PDF + `pypdf` ATS check, `Redaction` + `PIIGuard`, `cv_review.v1`, `verify.py`, manual patch staging & info questions. | Editable CV archetypes, `cover_letters` + `templates/cover_letter.typ`, harsh `cv_review.v2` / `cl_review.v1`, `cvauto/review/autofix.py`, `prompt-edit` endpoints, privacy fixes in `queue_review` / `answer_question` / `tokenize.py`. |
| **4. Muse Apply** | 2-handoff protocol (`START_APPLICATION.v1` → `FORM_REVIEW_REPORT.v1` → CP2 → `CONFIRM_SUBMIT.v1` → `SUBMISSION_RECEIPT.v1` + `STATUS.v1`), `manual.py`, `auto.py`, Sentinel wait, no-replay `OUTCOME_UNKNOWN`. | Live `selectors.toml` calibration, `auth_strategy` unification across auto/manual, `Resume Authentication` same-chat flow, CP1 outbound field allowlist, multi-document manifest (CV + CL), `ats_accounts` non-secret registry. |

---

## 2. Workflow 1 — Token-Free Job Scraper

**Objective:** Continuously discover roles across mainstream ATS platforms and startup job boards with **0 LLM tokens**, landing deduplicated postings in `INBOX`.

### Supported Source Adapters (`cvauto/ingest/scraper/`)
- **ATS Public JSON APIs (Primary):**
  - `greenhouse.py`: `https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true`
  - `lever.py`: `https://api.lever.co/v0/postings/{slug}?mode=json`
  - `ashby.py`: `https://api.ashbyhq.com/posting-api/job-board/{slug}` *(also add `ashby` to `detect_ats()` in `fetch_jd.py`)*
  - `feeds.py`: SmartRecruiters / Workable public JSON endpoints, RSS/Atom feeds, HN "Who's Hiring" (free Algolia HN API), Remotive / Himalayas / Arbeitnow public JSON APIs, and curated GitHub internship/startup JSON trackers.
- **Gated Startup Boards (YC Work at a Startup, Wellfound, Otta/WTTJ, LinkedIn):**
  - **No anti-bot bypasses or logged-in scraping.** Target startups from these boards are tracked via their underlying Ashby/Greenhouse/Lever company slugs in `job_sources`; individual gated listings continue using **Add by Link** (`POST /api/roles/add-by-link`).

### Guardrails, Schema & Interface
- **Network Safety:** Every feed request, pagination link, redirect, and JD fetch reuses `_public_target()` from `cvauto/ingest/fetch_jd.py` (IP pinning, `trust_env=False`, max 6 redirects, 2 MB cap) plus per-host rate limiting, per-run timeout budgets, and immediate stop on `403`/`429`/CAPTCHA/login walls.
- **Data Model (`cvauto/db/schema.sql`):**
  - `job_sources (id, kind, name, config_json, region_hint, enabled, poll_interval_mins, last_run_at, last_status, last_error)`
  - `scrape_runs (id, source_id, started_at, finished_at, fetched_count, added_count, updated_count, skipped_count, error_code)`
  - Add `ats_tenant` to `roles` and widen `UNIQUE(ats_vendor, ats_req_id)` → `UNIQUE(ats_vendor, ats_tenant, ats_req_id)`, with fallback dedup on canonical `url_hash` and `(company_norm, title_norm, location_norm)`.
- **Trust Invariant:** HTML is stripped to bounded plain text; scraped roles enter `INBOX` only and can never auto-advance or trigger applications.
- **API & UI:** `GET/POST/PATCH /api/sources`, `POST /api/sources/{id}/run`, `POST /api/sources/run-all`; **Sources** drawer in **Choose jobs** showing source health, run counts, and manual/scheduled sync controls.

---

## 3. Workflow 2 — Two-Level Job Fit Analysis

**Objective:** Score all incoming roles instantaneously at **Level 1 (0 tokens)** and trigger deep **Level 2 (LLM)** evaluation only on high-potential roles (`L1 >= 75`) or by manual click. Keep `fit_l1`, `fit_l2`, and post-tailoring `cv_fit_score` strictly separate.

### Level 1 — Deterministic Local Scorer (`cvauto/fit/level1.py`, 0 Tokens)
Executes automatically on every scraped or imported role:
1. **Hard Eligibility Gates (`pass | warn | fail`):** Region / visa right-to-work (`application_details`), seniority / graduation-year mismatch (e.g., flags senior Staff roles when profile targets intern/new-grad), expired deadline, company blocklist.
2. **Skill & Taxonomy Match:** Canonical alias normalization (`TS`↔`TypeScript`, `K8s`↔`Kubernetes`, `C++`, `PyTorch`, etc.) matched against `profile_facts`; explicit penalties for required skills in `do_not_list`, partial credit for `learning` skills.
3. **Weighted Lexical Score (BM25 / Keyword Overlap):** Role title (`3×` weight) + JD body against `profile_facts` and `master_notes.targetDirection`.
4. **Archetype Selection:** Computes per-archetype affinity to populate `recommended_variant`.

### Level 2 — LLM Deep Fit (`cvauto/fit/level2.py`)
- **Triggers:** Manual button on any role card (priority queue) OR automatic enqueue when `l1_score >= 75` (`settings['fit.l2_auto_threshold']`), `hard_blockers == []`, and `fit.l2_auto_enabled == true`. Bounded by daily cap (`25/day` default) and deduplicated by `(role_id, jd_sha, profile_rev)`.
- **Pipeline:** Reuses `Redaction` + `PIIGuard` + `untrusted_data()` prompt fencing + `ReviewClient` (`m365_proxy`), returning strict `role_fit.v1` JSON.
- **Output (Advisory Only):** `l2_score (0–100)`, `apply_priority (strong_yes | maybe | skip)`, `seniority_check`, `top_strengths[]`, `key_gaps[]`, `red_flags[]`, `recommended_variant`, `cover_letter_recommended (bool)`. Cannot mutate facts, approve documents, or initiate applications.

### Schema, API & UI
- **New Table:** `role_fit_scores (role_id, level ['l1'|'l2'], score, breakdown_json, recommended_variant, jd_sha, profile_rev, scorer_version, provider, model, status, error_code, created_at)`. Imported `roles.fit_total` is never treated as local L1 proof.
- **API & UI:** `POST /api/roles/{id}/fit/l1`, `POST /api/roles/{id}/fit/l2`; L1/L2 score badges, expandable breakdowns, and L1/L2 sort filters in **Choose jobs**; threshold and daily budget controls in **Settings**.

---

## 4. Workflow 3 — CV & Cover Letter Tailoring Loop

**Objective:** Maximize CV/CL quality per token through a structured **Generate → Harsh Annotate (R1) → Constrained Auto-Fix + Human Q&A → Harsh Re-Annotate (R2) & Directed Edit Prompt → CP1** loop.

### 4.1 Generate (Archetype CV + Opt-In Cover Letter)
- **CV v0 (`0 tokens`):** Extend `cvauto/render/draft.py` from hardcoded `quant|swe|ib|general` to editable role-family archetype profiles (section limits, keyword boosts, pinned bullets). `build_draft()` ranks verified `profile_facts` against the JD and compiles a 1-page Typst PDF (`templates/classic.typ`) with `pypdf` ATS verification before spending a single LLM token.
- **Cover Letter v0 (Opt-In per Role):**
  - New `cover_letters` table (versioned symmetrically to `cv_versions`: `doc_json`, `pdf_path`, `pdf_sha256`, `pages`, `ats_text_ok`, `approved_at`) + `cvauto/render/templates/cover_letter.typ`.
  - Assembled from a reusable **CL Block Bank** (archetype evidence blocks linked to `profile_facts`) + one grounded LLM tailoring call (`cl_draft.v1`) only when enabled for that role.

### 4.2 Round 1 Annotate — Harsh M365 Copilot Critique
- Upgrade `cv_review.v1` → **`cv_review.v2`** (plus parallel `cl_review.v1`) with an adversarial hiring-bar rubric:
  - `strengths[]`: concrete JD matches with cited `bullet_id`s
  - `weak_points[]`: ruthless critiques with `severity (blocker | high | medium | low)`, `bullet_id`, and `fix_class (auto_fixable | needs_user_input | structural)`
  - `info_questions[]`: focused questions for every missing metric, unclear scope, or unverified skill
  - `patch_proposals[]`: grounded replacements citing `source_fact_ids`
- **Prompt Budget & Privacy Hardening:**
  1. Keep flattened prompts strictly `<= 8,000` chars (`m365_proxy/cli.py`); always run CV and Cover Letter reviews as **separate** turns.
  2. Persist `strict` redaction mode on queued review jobs (`queue_review()` in `cvauto/review/service.py`).
  3. Restrict `Redaction.rehydrate()` (`tokenize.py`) by field provenance so contact placeholders can never rehydrate into CV bullets or CL prose.
  4. Require explicit PII classification when `answer_question()` creates a new `profile_facts` row (replacing hardcoded `pii='none'`).

### 4.3 Round 1 Auto-Fix + Human Ambiguity Queue (`cvauto/review/autofix.py`)
Because `cvauto/review/verify.py` verifies fact IDs, numbers, and entities — not causality, ownership inflation, or safe deletions — Auto-Fix applies strictly bounded changes:

| Patch Category | Round-1 Auto-Fix Behavior |
| --- | --- |
| `op == 'replace'`, `grounding == 'grounded'`, `fix_class == 'auto_fixable'`, no `unblocks` dependency, no same-bullet conflict, passes `do_not_list` & leadership-verb drift guard, post-apply Typst render satisfies `pages == 1` & `ats_text_ok == 1` | **Auto-apply** into a new `cv_versions` row (`origin='autofix'`, `parent_id=prev`, full diff + 1-click revert). |
| Missing metrics, upgraded ownership/seniority, `needs_fact`, `info_questions[]` | **Hold for human** in the **Open Questions Queue** (answering saves a classified fact to `profile_facts` and re-evaluates/unblocks dependent patches). |
| Substantive bullet `delete`, conflicting same-bullet patches, 1-page overflow trade-offs | **Hold for human** as explicit Patch Cards. |
| Contact, eligibility, legal, or demographic fields | **Never auto-fix.** |

- **Loop Bound:** Maximum **1 auto-fix pass** per review round; approved CV/CL versions are immutable.

### 4.4 Round 2 Re-Annotate + User-Directed LLM Edit Prompt
- **Round 2 Harsh Re-Annotation:** Runs `cv_review.v2` (and `cl_review.v1` if enabled) on the post-auto-fix + post-Q&A revision, displaying updated score, remaining weaknesses, and diff vs. v0.
- **Directed Edit Prompt (`POST /api/roles/{id}/cv/prompt-edit`, `.../cl/prompt-edit`):**
  - Natural-language instruction box in **Review CV** (e.g., *"Integrate my benchmark latency answer into Experience #1 and tighten Projects by 2 lines"*).
  - Routes through the identical guarded pipeline (`Redaction` + `PIIGuard` + `untrusted_data()` + `prompt_edit.v1` JSON schema), returning verified `patch_proposals[]` + live Typst `line_delta` preview — never ungrounded freeform rewrites. User stages/applies and approves **CP1**.

---

## 5. Workflow 4 — Automated Apply via Muse & Isolated Bitwarden Auth

**Objective:** Automate ATS form filling and PDF submission through Muse's Secure VM while ensuring **zero passwords or authentication secrets ever touch `CV_Auto`, SQLite, Muse LLM prompts, logs, or Windows clipboard**.

### Trust Boundary & Bitwarden Password Architecture
- `PlaywrightSideChatTransport` (`cvauto/muse_bridge/auto.py`) automates the **local** Muse Side Chat browser, **not** the ATS browser inside Muse's remote cloud VM.
- **Hard Prohibition:** Never generate passwords locally in `CV_Auto`, never embed credentials in `START_APPLICATION.v1`, and never pass credentials through Windows clipboard (vulnerable to clipboard history, sync, and logs).
- **Operational Model:**
  - **Accountless ATS boards (Greenhouse, Lever, Ashby):** `auth_strategy: none` — Muse fills forms straight through to the Review page with zero credentials involved.
  - **Account-gated ATS boards (Workday, iCIMS, Taleo) — Default `auth_strategy: human_password_manager`:**
    1. Use a **free, dedicated job-applications-only Bitwarden account** containing *only* ATS portal logins (strictly isolated from personal Firefox logins, banking, primary email, and work accounts), synced to your desktop Firefox via the Bitwarden extension.
    2. Use a stable per-employer email alias (e.g., `you+acme@...`) per ATS portal so account recovery stays independent of Muse.
    3. When Muse encounters account signup, login, MFA, or CAPTCHA, it pauses cleanly on `APPLY_BLOCKED`. You generate/save a 24+ char CSPRNG password in Bitwarden and complete authentication directly in Muse's live VM browser (Phase 0 verifies Bitwarden extension support inside Muse's VM vs. interactive VM-window entry).
    4. **Per-application fallbacks:** `muse_secure_store` (`hatch-authd` + alias recovery, explicit opt-in after Phase 0) or **Open in Local Firefox** for any high-friction portal.

### Application & Authentication State Flow
```text
CP1 (approve CV + optional CL manifest + outbound field allowlist + ATS origin + auth_strategy)
  ↓
START_APPLICATION.v1 (non-secret metadata only; zero passwords)
  ├─ No account needed → fills form → FORM_REVIEW_REPORT.v1
  └─ Account signup / login / MFA / CAPTCHA needed
       → Muse stops with status=BLOCKED + typed code:
         (account_signup_required | account_login_required | email_verification_required | mfa_required | captcha_required)
       → Human authenticates in Muse's VM browser using dedicated job-apps Bitwarden vault
       → Human clicks "Resume Authentication" in CV_Auto (no password field exists in CV_Auto)
       → Resumes SAME attempt & SAME Side Chat (newer report seq required) → FORM_REVIEW_REPORT.v1
  ↓
PRESUBMIT_REVIEW → CP2 (verify all CV/CL upload SHA-256 hashes + fields) → at-most-once CONFIRM_SUBMIT.v1 → SUBMISSION_RECEIPT.v1
```

### Mandatory Muse Bridge Fixes & Security Invariants
1. **Unify `auth_strategy` across `auto` and `manual` (`cvauto/muse_bridge/manual.py`, `schemas.py`):** Replace hardcoded `password_rule` with explicit `auth_strategy` (`none | human_password_manager | human_passwordless | muse_secure_store`) enforced identically in both transports.
2. **Separate `Resume Authentication` from `Restart Application` (`manual.py`, `auto.py`):** Resuming from `APPLY_BLOCKED` continues the existing `application_id` and `side_chat_ref` (requiring a strictly newer report `seq`) rather than opening a fresh Side Chat and risking duplicate account creation.
3. **Explicit CP1 Outbound Field Allowlist (`manual.py:140–156`):** Replace broad merging of non-diversity `application_details` fields with a role/region allowlist previewed at CP1; keep `account_email` alias separate from contact email.
4. **Versioned Multi-Document Attachment Manifest (`schemas.py`, `auto.py`):** Upgrade single `cv: PDFRef` to `documents[]` (`doc_type: cv|cover_letter`, `version_id`, `sha256`, `required`). CP1 approves the exact bundle; CP2 blocks if any required CV or CL upload hash is missing or mismatched.
5. **Credential-Free Persistence & Non-Secret Account Registry:**
   - Reject credential-shaped fields from reports, `new_questions`, CP2 corrections, and Answer Bank. Replace raw unstructured `STATUS` persistence (`auto.py:247–253`) with structured reconciliation payloads (strip query-string tokens/reset links).
   - Add non-secret `ats_accounts (domain, tenant, email_alias, auth_strategy, vault_item_hint, state, last_verified_at)` table so repeat applications to the same employer reuse an existing verified account.
6. **Execution Invariants:** Zero automatic retries on auth/MFA/CAPTCHA failures; never auto-click Sentinel cards; CP1 ≠ submission consent; `CONFIRM_SUBMIT` is strictly at-most-once; `OUTCOME_UNKNOWN` reconciles solely via read-only `STATUS`.

---

## 6. Phased Implementation & Verification Plan

| Phase | Deliverables & Target Files | Verification Gate |
| --- | --- | --- |
| **Phase 0: Live Bridges & Secret-Safe Contracts** | Calibrate live `m365_proxy/selectors.toml` & `muse_proxy/selectors.toml` with fictional data; test Muse PDF multi-attach, Bitwarden VM ergonomics, and Sentinel pause; implement Workflow 4 contract fixes (`schemas.py`, `manual.py`, `auto.py`, `schema.sql`: `auth_strategy`, `Resume` same-chat flow, CP1 field allowlist, multi-doc manifest, `ats_accounts`). | `pytest tests/test_muse_bridge_and_api.py tests/test_browser_proxies.py`; synthetic secret leak test confirms zero secrets in SQLite/packets/events/logs; fictional dry run pauses on `account_signup_required` and resumes same Side Chat without replaying `CONFIRM`. |
| **Phase 1: Token-Free Job Scraper** | Build `cvauto/ingest/scraper/` (`base.py`, `greenhouse.py`, `lever.py`, `ashby.py`, `feeds.py`, `runner.py`) reusing `_public_target()`; add `ashby` to `detect_ats()`; add `job_sources`, `scrape_runs`, and tenant-scoped `roles` dedup; add `/api/sources*` routes + **Sources** drawer in **Choose jobs**. | Fixture tests verify SSRF/redirect/size fail-closed behavior, zero duplicate inserts across repeat runs, clean `INBOX` ingestion, and 0 LLM calls. |
| **Phase 2: 2-Level Job Fit** | Build `cvauto/fit/level1.py` and `cvauto/fit/level2.py` (`role_fit.v1`); add `role_fit_scores` table; wire auto-enqueue at `L1 >= 75` (`25/day` cap) + manual L2 button; add L1/L2 badges/sort in **Choose jobs** and Settings controls. | Deterministic L1 snapshot tests pass; L2 deduplicates on `(role_id, jd_sha, profile_rev)`, respects daily cap, passes `PIIGuard`, and cannot mutate facts or stages. |
| **Phase 3: CV Archetypes, Harsh R1 & Auto-Fix** | Editable archetype configs in `draft.py`; `cv_review.v2` harsh rubric; `cvauto/review/autofix.py`; privacy fixes in `queue_review`, `answer_question`, `tokenize.py`; Open Questions Queue & Auto-Fix diff UI in **Review CV**. | `pytest tests/test_review_grounding.py tests/test_typst_render.py`; auto-fix rejects substantive deletes, verb/metric inflation, and 2-page overflows; 1-click revert restores exact `parent_id`. |
| **Phase 4: Opt-In Cover Letters, R2 & Directed Prompt Edit** | `cover_letters` table + `templates/cover_letter.typ` + CL block bank + `cl_review.v1`; `POST /api/roles/{id}/cv|cl/prompt-edit`; Round-2 re-annotation flow; CP1 multi-doc bundle approval UI. | Directed edits pass `Redaction`/`verify.py` and cannot inject ungrounded numbers; CP1/CP2 block if required CL hash is missing or mismatched. |
| **Phase 5: End-to-End Dry Run & Pilot** | Full pipeline run (Scrape → L1 → L2 → Archetype Draft → Harsh R1 → Auto-Fix → Q&A → Harsh R2 + Prompt Edit → CP1 → Muse Auto + Bitwarden Auth Checkpoint → CP2 → Receipt) on fictional data, followed by 1–2 low-stakes real applications. | Full targeted test suite + `tests/test_frontend_build.py` pass; zero-credential-leak audit passes; manual Muse fallback verified end-to-end. |
