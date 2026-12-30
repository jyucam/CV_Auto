# CV_Auto

CV_Auto is a loopback-only job search and application workspace with four integrated workflows:

1. **Token-Free Job Scraper (`Choose jobs → Sources`):** Polls public ATS and startup feeds (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, HN Who's Hiring, RSS/Atom, and JSON feeds) through an IP-pinned SSRF guard with tenant-scoped deduplication and zero LLM calls.
2. **Two-Level Job Fit Analysis (`Choose jobs`):** Runs a 0-token local **Level 1** scorer (hard eligibility gates, canonical skill aliases, `do_not_list` penalties, weighted lexical match, archetype suggestion) on every ingested role, and triggers **Level 2** LLM deep fit manually or automatically at `L1 >= 75` (configurable daily cap in **Settings & Import**).
3. **CV & Cover Letter Tailoring (`Review CV`, `Profile`):** Builds 0-token deterministic drafts from editable role-family CV archetypes (`general`, `quant`, `swe`, `startup`, `ai-ml`, `ib`, plus custom presets) and opt-in Typst 1-page cover letters (`Cover Letter Blocks`). Supports harsh `cv_review.v2` / `cl_review.v1` critiques, constrained Round-1 **Auto-Fix** with 1-click **Revert**, persistent **Open Questions**, Round-2 re-annotation, and guarded **User-Directed LLM Edit Prompts**.
4. **Muse Automated Apply & Safe Auth (`Review application`):** Uses a two-handoff protocol (`START_APPLICATION.v1` → CP2 → at-most-once `CONFIRM_SUBMIT.v1`) with multi-document SHA-256 verification (CV + optional cover letter), CP1 outbound field allowlists, non-secret `ats_accounts` tracking, and a **Human Authentication Checkpoint** designed for a dedicated job-applications-only Bitwarden vault (never entering passwords into CV_Auto or Side Chat).

Mock review and manual Muse handoff work out of the box. Optional Playwright bridges support personal M365 Copilot (`:8802`) and Muse Side Chat dispatch after setup. Nothing in the app approves a Sentinel card for you. See [PROXY_SETUP_README.md](PROXY_SETUP_README.md) for the full attended browser setup guide.

## Start on Windows

From the repository root, install Python 3.12 and Node.js 22 (with npm), then set up the backend once (skip the venv step if `.venv` already exists):

```powershell
# Use `py -3.12` if available; if `py` is not recognised, use `python` or the full Python 3.12 path:
py -3.12 -m venv .venv
# Fallback if `py` is not recognised:
# python -m venv .venv
# & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv

.\.venv\Scripts\python.exe -m pip install -e '.[test]'
```

Start a fictional demo with one command:

```powershell
.\scripts\start.ps1 -Demo
```

The launcher builds the SPA if `web/dist/index.html` is absent, seeds `data/demo/cvauto.db` on its first run, and opens the default browser after authenticated `/api/health` responds. Omit `-Demo` for your own workspace at `data/cvauto.db`. Use `-NoBrowser` to print the unlock URL without opening it, or `-Port 8810` to use a different loopback port. Stop with Ctrl+C. The demo and real databases (and their local artifacts) are separate.

The unlock URL contains a private token after `#token=`. The fragment never travels over HTTP; the SPA stores the token in the tab's session storage and clears the fragment. **Lock** clears the stored token. If you opened the plain URL, retrieve the token and paste it into **Unlock Local Workspace**:

```powershell
(Get-Content "$env:LOCALAPPDATA\CV_Auto\cvauto\token" -Raw).Trim()
```

If you deliberately set `CVAUTO_PROXY_TOKEN` before launch, use that value instead. Do not share the unlock URL or commit tokens, local PDF artifacts, databases, or receipts.

### Manual startup and development

```powershell
.\scripts\npm.ps1 --prefix web install
.\scripts\npm.ps1 --prefix web run build
.\.venv\Scripts\python.exe -m cvauto.cli init-db --db data/cvauto.db
.\.venv\Scripts\python.exe -m cvauto.cli serve --db data/cvauto.db --port 8800
```

Open <http://127.0.0.1:8800/>. For a manually seeded demo, use `seed-demo --db data/demo/cvauto.db` in place of `init-db` and pass that path to `serve`. The Python launcher uses Uvicorn; `GET /` serves the actual `web/dist/index.html`. After changing frontend source, rebuild to refresh the production bundle. For hot reload, set `$env:CVAUTO_DEV_CORS = '1'` **before** starting the backend on port 8800, then run `.\scripts\npm.ps1 --prefix web run dev` from a second terminal and open <http://127.0.0.1:5173/>. The Vite development proxy sends `/api` requests to the local backend.

The API schema is at <http://127.0.0.1:8800/openapi.json>. Every `/api/*` request, including health and PDF downloads, needs bearer authentication:

```powershell
$token = (Get-Content "$env:LOCALAPPDATA\CV_Auto\cvauto\token" -Raw).Trim()
Invoke-RestMethod http://127.0.0.1:8800/api/health -Headers @{ Authorization = "Bearer $token" }
```

### Import your real internship-review-queue data

1. Export `internship-review-queue` as JSON with `roles` and `applications` arrays. Start CV_Auto **without** `-Demo`.
2. Unlock, open **Settings & Import**, and select the export file or paste the JSON. Click **Import JSON**. The import won't overwrite existing role IDs or application attempts.
3. Add your CV details and contact info in **Profile** (**Master profile**, **Application details**, and **Answer bank**). Imported stage and score metadata do not prove that a local PDF exists or that a Muse report is approved. Redraft an imported CV in **Review CV** to compile verified local bytes; imported submitted roles can be managed as tracking records.

The CLI equivalent is `.\.venv\Scripts\python.exe -m cvauto.cli import-irq path/to/export.json --db data/cvauto.db`. **Seed Demo Data** in settings is for a separate, empty workspace; the API rejects mixing demo data into a populated workspace.

## Review and submit with Muse

1. In **Choose jobs**, sync sources (or add a job by link), review L1/L2 fit scores, shortlist a role, and draft the recommended CV archetype (and an optional cover letter in **Review CV → Cover Letter**).
2. In **Review CV**, run a harsh review, apply constrained Round-1 **Auto-Fix** (or revert cleanly), answer open evidence questions, run Round 2 or **Direct an LLM Edit**, and approve **CP1** — previewing exact outbound fields, approved CV/cover-letter PDFs, ATS account policy, and `auth_strategy` (`none` for accountless boards like Greenhouse/Lever/Ashby; `human_password_manager` with a dedicated job-apps Bitwarden vault + per-employer email alias for Workday/iCIMS/Taleo). Never enter a password or MFA code in CV_Auto.
3. In **Review application**, generate `START_APPLICATION.v1`. In manual mode, copy it to a dedicated Muse Side Chat, attach **Download Exact CV** (and **Download Exact Cover Letter** if included), and paste back `FORM_REVIEW_REPORT.v1`. If Muse pauses at a **Human Authentication Checkpoint** (`account_signup_required`, `account_login_required`, MFA, or CAPTCHA), authenticate directly in Muse's ATS browser session using your dedicated Bitwarden vault, then click **Resume Authentication** to continue the original Side Chat (**Restart Application** starts a fresh chat).
4. At **CP2**, review the form report and resolve required questions. Missing or mismatched SHA-256 hashes on any required CV or cover-letter upload block approval.
5. Generate `CONFIRM_SUBMIT.v1` once. Check the final form and handle any Sentinel card yourself in Muse. Import `SUBMISSION_RECEIPT.v1`, then track the result in **Submitted**. If the outcome is ambiguous, mark it unknown and use read-only `STATUS.v1` (`STATUS_REPORT.v1` is informational; only a matching receipt marks submission). Never resend CONFIRM.

## Set up the proxies (Quick Start)

Full pre-flight safety checks, DevTools selector capture instructions, memory canary, and troubleshooting are in **[PROXY_SETUP_README.md](PROXY_SETUP_README.md)**. Quick-start commands on Windows:

1. **Install browser bridge extras** (uses your installed Edge for Copilot and Chrome for Muse; do not run `playwright install`):

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e '.[test,browser]'
   ```

2. **Personal M365 Copilot proxy (`127.0.0.1:8802`):**

   ```powershell
   Copy-Item .\m365_proxy\selectors.example.toml .\m365_proxy\selectors.toml
   .\scripts\start-proxies.ps1 -Copilot -Login   # Sign into isolated personal account; disable Memory & training
   # Fill in live selectors in m365_proxy\selectors.toml per PROXY_SETUP_README.md, then:
   .\scripts\start-proxies.ps1 -Copilot -Probe
   .\scripts\start-proxies.ps1 -Copilot
   ```

   Then in **Settings & Import**, select `copilot-web`, `http://127.0.0.1:8802/v1`, `copilot-consumer-web`.

3. **Muse Side Chat auto dispatcher (runs inside CV_Auto):**

   ```powershell
   Copy-Item .\muse_proxy\selectors.example.toml .\muse_proxy\selectors.toml
   .\scripts\start-proxies.ps1 -Muse -Login      # Sign in; turn off AI training & Interests Connector
   # Fill in live Side Chat + file-input selectors in muse_proxy\selectors.toml per PROXY_SETUP_README.md, then:
   .\scripts\start-proxies.ps1 -Muse -Probe
   ```

   Restart CV_Auto so it loads `muse_proxy\selectors.toml`, then switch **Muse mode** to `auto` in **Settings & Import** after passing a fictional-data dry run.

Use **Settings & Import** to switch anytime to `mock`, official `openai` / `azure-openai` APIs, local `ollama`, or `manual` Muse mode. Architecture and plan references: [Workflow execution plan](docs/workflow-execution-plan.md), [Proxy integration plan](docs/proxy-integration-plan.md), [CV_Auto design](cv-auto-design.md), [Muse proxy](muse-proxy.md), and [M365 Copilot proxy](m365-copilot-proxy.md).

## Verify

```powershell
.\scripts\npm.ps1 --prefix web install
.\scripts\npm.ps1 --prefix web run typecheck
.\scripts\npm.ps1 --prefix web run build
.\.venv\Scripts\pytest.exe -q
```

Build before pytest to exercise the production SPA response and its bundled JS/CSS. The backend suite can run without Node; that build-specific test is skipped when `web/dist/index.html` is absent.
