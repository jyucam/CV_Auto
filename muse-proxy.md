# Muse Proxy — Architecture & Feasibility Plan

> **Scope:** Planning-only architecture and feasibility assessment for `CV_Auto` (Windows local job-application automation). Public product documentation, security posts, privacy policy, and terms of service at `https://muse.ai/` were verified live; authenticated session traffic, DOM selectors, and rate limits were **not** probed and remain Phase 0 checks.
>
> **Claim tags:** **`[V]`** Verified from official `muse.ai` public pages (checked Dec 2026) · **`[E]`** Established architectural principle · **`[P0]`** Unverified authenticated UI/transport/limit detail to confirm in Phase 0.
>
> **Note on updated split-agent design:** This document covers running Muse as a standalone text-only OpenAI-compatible proxy (`:8801`). For the full streamlined recreation of your `internship-review-queue` app where **Muse executes live ATS application steps (with PDF handoff)** and **Personal M365 Copilot (`:8802`) handles independent CV review**, see `cv-auto-design.md`.

---

## 1. Executive Summary & Verified Product Profile

### 1.1 What `muse.ai` Actually Is `[V]`

`https://muse.ai/` is **Muse — Your Personal AI Agent from Meta** (launched by Meta Platforms Inc. on September 8, 2026; powered by Meta's **Muse Wonder / Muse Spark** models, e.g., Muse Spark 1.3).

Crucially, **Muse is not a simple stateless turn-by-turn chatbot**. Its documented architecture materially changes how a local OpenAI-compatible proxy must be designed:

- **Web frontend:** Next.js application (`/_next/static/immutable/chunks/...`) hosted on **Vercel** (`Server: Vercel`) — not Meta's legacy Facebook PHP/Relay stack.
- **Dedicated Cloud Secure VM:** Every user receives an isolated cloud Debian Linux VM (**Muse Secure VM**) running the **Hatch 1 daemon** (core agentic harness) inside a `systemd-nspawn` runtime cell, with a full browser, shell, filesystem (`MEMORY.md`, `Interests.md`, workspace files), crons, subagents, and interactive **Artifacts**.
- **Out-of-cell Security Controls:** Host-side **`Sentinel`** acts as the sole Layer 4 / Layer 7 permission and network-egress authority (eBPF + kernel-level tainted-egress tracking + out-of-band UI approval cards); **`hatch-safety`** runs external prompt-injection and safety classifiers on inference; **`hatch-authd`** handles credential surrogation for `privsep` connector workers.
- **Non-turn-by-turn UX:** Muse centers on **one long-running main chat** where messages arrive as chat bubbles, Muse works proactively in the background, and tasks can span goals/subagents. Separate topic threads are supported via deletable **Side Chats**.

### 1.2 Feasibility Matrix

| Dimension | Verdict | Rationale |
|---|---|---|
| **Technical feasibility** | **Conditional-Go** | Driving a persistent headed browser via Playwright (Option A) with passive network capture + DOM fallback is viable **`[E]`**, *provided* Phase 0 confirms how `muse.ai`'s Next.js client signals turn completion from the Muse Secure VM and that Side Chats + tool/artifact suppression behave predictably **`[P0]`**. |
| **Reliability & UX friction** | **Conditional-Go (moderate–high friction)** | Muse is built to act proactively (browsing, running VM code, creating Artifacts, updating `MEMORY.md`). Constraining an autonomous agent to act like a plain stateless JSON endpoint requires strict Side-Chat isolation, prompt guardrails, and handling async multi-bubble completion. |
| **Batch throughput (10–50 jobs/day)** | **Unproven until Phase 0** | With ATS questions batched per job (3–4 calls/job), 10–50 jobs/day = **30–200 calls/day** (up to 300–400 unbatched). Serialized at ~30–45 s/call including pacing, 150 calls takes ~1.5–2 hours and depends on Muse's subscription/credit quotas **`[V][P0]`**. |
| **Privacy / PII & Memory** | **Conditional-Go** | Muse's AI training opt-out is **ON by default** (can be turned OFF retroactively under **Settings → Data controls** **`[V]`**), and the **Interests Connector** writes `Interests.md` for Meta ad personalization **`[V]`**. Safe only if `CV_Auto` strips/tokenizes PII locally before egress, training & Interests Connector are OFF, all Connectors are disconnected, and `MEMORY.md` writeback is verified zero. |
| **Terms of Service & Account Risk** | **High Risk — Explicit User Risk Acceptance Required** | Verified `muse.ai/terms` (eff. Dec 22, 2026) prohibits reverse engineering/distilling Muse, chaining automated actions across platforms to obscure their automated nature, circumventing third-party ToS/CAPTCHAs, and bulk scraping; enforcement can suspend **Muse AND related Meta Company Products** **`[V]`**. |

**Overall Verdict: HOLD pending Phase 0 Gates (`M0.1–M0.6`).** Feasible only as a personal, human-supervised, rate-capped bridge using an isolated Meta Account with all connectors disabled. Never use an account tied to primary Facebook/Instagram/WhatsApp/business assets. Keep an official/hosted Llama API (Option D) as the clean benchmark and failover.

---

## 2. System Boundary & `CV_Auto` Integration

### 2.1 Trust Boundary & Responsibilities

All `.docx`/`.pdf` parsing, tailored CV rendering, and ATS portal file uploads stay **locally inside `CV_Auto`** — never inside the AI proxy or Muse's cloud VM.

| `CV_Auto` Local Pipeline (Outside Proxy) | Muse Proxy (`127.0.0.1:8801`) |
|---|---|
| Parse master resume (`.docx`/`.pdf`/JSON) and clean scraped job descriptions | Loopback OpenAI-compatible HTTP API (text-only) |
| **Minimize & tokenize PII** (`{{NAME}}`, `{{EMAIL}}`, `{{PHONE}}`, address) before egress; rehydrate locally | Last-mile PII egress blocker (defense in depth) |
| Maintain candidate fact store; verify tailored CV bullets cite real `source_fact_ids` | Prompt flattening, agent/tool-suppression wrapper, length-budget check |
| Render tailored `.docx`/`.pdf` CVs and cover letters locally | Single-flight serialized queue, pacing, circuit breaker, state machine |
| Human review gate before submission; upload files & fill ATS forms locally | Isolated persistent Chromium profile, **Side-Chat** lifecycle, Sentinel-card abort guard, passive capture + DOM fallback |

```text
UNTRUSTED EXTERNAL DATA (Scraped Job Descriptions / ATS Questions)
         │
         ▼
┌───────────────────────────── CV_Auto (Local) ─────────────────────────────┐
│ Extract .docx/.pdf → Minimize/Tokenize PII → Build Task Prompts           │
│                                     │                                     │
│                         OpenAI SDK (max_retries=0)                        │
│                Explicit Policy Router (no silent provider swap)           │
└─────────────────────────┬───────────────────────────────┬─────────────────┘
                          │ Bearer token, 127.0.0.1       │
                          ▼ :8801/v1                      ▼ :8802/v1
┌────────────── Muse Proxy (chatproxy_core) ───────────┐  ┌── M365 Proxy ───┐
│ FastAPI → Host/Origin/Bearer Guard → PII Guard       │  │ Identical HTTP  │
│ → Length Budget → Single-Flight Queue (1 worker)     │  │ contract & core │
│ → Flatten + Text-Only/JSON Wrapper → State Machine   │  └─────────────────┘
│ → Playwright Adapter ──(private pipe, no TCP port)───┼──► Headed Chromium
│    ▲ Passive Network Capture + DOM Fallback          │    (%LOCALAPPDATA%
│    ▲ Sentinel Approval-Card Abort Guard              │     isolated profile;
│ ← Extract → JSON Validate/Repair → Delete Side Chat  │     human login/MFA)
└─────────────────────────┬────────────────────────────┘            │ HTTPS/WSS
                          │                                         ▼
                          ▼                                 https://muse.ai/
              Local Fact & Schema Check                     (Vercel Next.js →
              → Rehydrate PII → Render .docx/.pdf            Muse Secure VM)
              → Human Review → Local ATS Upload
```

### 2.2 Shared OpenAI-Compatible Contract (Identical Across Both Proxies)

Both proxies share one core package (`chatproxy_core`) so `CV_Auto` uses the exact same HTTP contract on `:8801` (Muse) and `:8802` (Personal M365 Copilot), differing only by `base_url` and `model`.

#### Endpoints

| Endpoint | Behavior |
|---|---|
| `GET /health` | Unauthenticated local readiness probe (no account details or PII). Returns `{http_ok, adapter_state, backend, queue_depth, calls_today, daily_cap, last_success_at, adapter_version}`. Separates HTTP process liveness from upstream readiness. |
| `GET /v1/models` | Authenticated. Returns `{"object":"list","data":[{"id":"muse-web","object":"model","owned_by":"local-proxy"}]}`. |
| `POST /v1/chat/completions` | Authenticated. Bounded text-only chat completions returning OpenAI `chat.completion` JSON. |

#### Honest Compatibility Rules `[E]`

| Parameter / Feature | Handling |
|---|---|
| `model`, `messages[]` (`system`, `user`, `assistant`; string or text-only parts) | Accepted. Flattened into a single Side-Chat user message. **Caveat:** Flattening `system` into a user message does *not* provide true privileged system-role authority; Muse's own agentic system prompt always takes precedence. |
| `stream: false` | Supported (canonical contract for all `CV_Auto` workloads). |
| `stream: true` | **Rejected in Phase 1** (`400 unsupported_parameter`). Muse's multi-bubble/async agent output can edit, branch, or trigger tool calls mid-turn; optional Phase 2 SSE streaming is limited to non-JSON text only. |
| `response_format` (`text`, `json_object`, `json_schema`) | Prompt-instructed + **local extraction, schema validation, and bounded repair**. Not native constrained decoding. |
| `max_tokens` | Advisory prompt length hint only. |
| `temperature`, `top_p`, `seed`, `user` | Not controllable in `muse.ai`; either reject in strict mode or ignore explicitly and report in `X-Proxy-Ignored-Params`. |
| `tools`, `functions`, `n > 1`, `logprobs`, image/audio/file parts | Rejected with `400 unsupported_parameter`. |
| `usage` object | Character heuristic (`chars // 4`) explicitly tagged `"estimated": true`. |

#### Shared Error Catalog (OpenAI Envelope `{"error": {"message", "type", "code", "param"}}`)

| Condition | HTTP | `type` / `code` | Required `CV_Auto` Client Action |
|---|---:|---|---|
| Missing or invalid local bearer token | `401` | `authentication_error` / `invalid_api_key` | Fix local config; do not retry. |
| Non-loopback `Host` or any `Origin` header | `403` | `permission_error` / `forbidden_origin` | Security block; never retry. |
| **Sentinel approval card triggered, unexpected tool/egress attempt, or policy kill switch** | `403` | `permission_error` / `policy_blocked` | **Hard stop on request** (proxy rejects Sentinel card); inspect prompt for injection or over-broad wording. |
| Unsupported parameter or malformed request | `400` | `invalid_request_error` / `unsupported_parameter` | Fix caller payload. |
| Prompt exceeds measured character budget | `400` | `invalid_request_error` / `context_length_exceeded` | Trim JD boilerplate or map-reduce locally. |
| Unredacted PII detected by egress guard | `400` | `invalid_request_error` / `pii_detected` | Fix local PII tokenization before resending. |
| Queue full, daily cap hit, usage credits exhausted, or upstream throttle | `429` | `rate_limit_error` / `queue_full`, `daily_cap_reached`, `upstream_rate_limited` (`Retry-After`) | Back off or defer; switch provider only if user policy explicitly allows. |
| Both network tap and DOM fallback failed (e.g., Artifact-only reply) | `502` | `server_error` / `extraction_failed` | Retry once; inspect selector/format drift. |
| JSON still invalid after repair attempts | `502` | `server_error` / `invalid_json_output` | Flag for review or permitted fallback. |
| **Ambiguous submission** (crash/reload/disconnect after Send) | `502` | `server_error` / `outcome_unknown` | **Do NOT blindly retry.** Reconcile Side-Chat state first so jobs are never misattributed. |
| Browser disconnected/crashed before Send | `503` | `server_error` / `bridge_unavailable` | Restart bridge or defer. |
| Upstream session expired / login required | `503` | `server_error` / `auth_required` | **Pause batch; notify human to sign in.** |
| CAPTCHA / integrity challenge / account restriction | `503` | `server_error` / `account_checkpoint` | **Hard stop** until human clears & probes health. |
| Circuit breaker open | `503` | `server_error` / `circuit_open` (`Retry-After`) | Wait for cooldown. |
| No completion within deadline (e.g., runaway background task) | `504` | `server_error` / `upstream_timeout` | Cancel/delete Side Chat; retry at most once. |
| `hatch-safety` refusal or deflection | `200` | `finish_reason: "content_filter"`, `message.refusal` set | Rephrase prompt or escalate to human. |

**Mandatory SDK Rules `[E]`:** Initialize `CV_Auto`'s OpenAI SDK client with **`max_retries=0`**, and **never silently fail over** candidate data between Muse (Meta) and Copilot (Microsoft) without explicit user opt-in because their privacy/retention terms differ.

---

## 3. Architectural Options Comparison

| Criterion | **A. Playwright Persistent Browser Bridge + Passive Network Tap & DOM Fallback** | **B. Direct HTTP / WebSocket Transport Replay** | **C. Browser Extension + Native Messaging / Local WS Relay** | **D. Official / Hosted Llama API (Benchmark Only)** | **E. Running Proxy Inside Muse's Own Secure VM** |
|---|---|---|---|---|---|
| **Mechanism** | Drives `muse.ai` Side Chat in a dedicated headed browser; passively reads Next.js ↔ VM stream + DOM fallback | Reverse-engineers `muse.ai` ↔ VM transport & replays using harvested cookies/tokens | MV3 extension drives `muse.ai` DOM + relays locally | Standard REST API (Meta Llama API / Groq / Together / Fireworks) | Runs code inside Muse's Debian VM (`systemd-nspawn`) |
| **Credential handling** | Session stays strictly inside browser profile **`[E]`** | **Violates constraint** + direct conflict with `muse.ai/terms` no-reverse-engineering clause **`[V]`** | Session stays inside browser | Standard API key | Credentials stay in VM, but no supported inbound proxy ingress |
| **Security & Sentinel boundary** | Clean local boundary; Sentinel still guards any accidental VM egress **`[V]`** | High ban & account-integrity risk | Broad extension permission boundary; MV3 service-worker lifecycle bugs | Minimal attack surface | **Blocked by design:** Sentinel L4/L7 eBPF egress & SSRF filters block arbitrary reverse tunnels **`[V]`**; breaks local-first PII/file boundary |
| **Drift & maintenance** | Medium (Next.js chunk/transport changes buffered by dual network+DOM paths) | **Severe** (undocumented VM transport changes silently) | Medium (DOM drift + extension loading overhead) | Very low (versioned API) | N/A |
| **ToS standing** | Automation risk (see §6) **`[V]`** | Worst (automation + reverse engineering + credential reuse) | Automation risk **`[V]`** | Sanctioned commercial API | N/A (interactive native agent use is a separate non-proxy workflow) |
| **Decision** | **Recommended Proxy Architecture** | **Rejected** | **Fallback Plan B** (only in an isolated profile if Option A hits automation checks) | **Benchmark & failover** (cents–low $/day for ~1.5M tokens/day; native JSON schema, zero ban risk) | **Rejected for local proxy** |

**Why Option A is the cleanest proxy architecture `[E]`:**
1. `muse.ai`'s Next.js frontend already manages authentication, secure VM transport negotiation, and session refresh. Never extracting tokens or reverse-engineering private RPC payloads respects both security hygiene and the `muse.ai/terms` anti-reverse-engineering clause.
2. Passive network capture reads raw assistant text before markdown/bubble/Artifact rendering, while the DOM provides an independent fallback and lets the proxy immediately detect out-of-band **Sentinel approval cards** or "working on..." background indicators.
3. Launching an isolated persistent Chromium profile via Playwright's private pipe avoids exposing a TCP debugging port and keeps everyday personal accounts completely separate.

---

## 4. Recommended Proxy Architecture

### 4.1 Process & Module Layout `[E]`

Single Python 3.11+ process (`FastAPI` + `uvicorn` + `playwright.async_api`) running in the user's interactive Windows desktop session (never a Windows service, which cannot show interactive sign-in windows):

```text
chatproxy_core/    contract.py  server.py  security.py  queue.py  flatten.py  jsonmode.py  pii_guard.py  errors.py
muse_proxy/        adapter.py   state.py   capture.py   dom.py    sentinel_guard.py  selectors.toml  cli.py (login | serve | probe)
tests/             contract/ (shared suite)  fixtures/ (sanitized)  unit/
```

### 4.2 Serialized Single-Flight Queue & State Machine

Enforce **one active worker** (`asyncio.Queue(maxsize=20)`). Because Muse can run concurrent background subagents inside your single Secure VM, serializing requests through one fresh Side Chat at a time is essential to prevent VM resource contention and response misattribution:

```text
STOPPED ──► AUTH_REQUIRED ──► READY ──► RESERVED ──► SUBMITTED ──► GENERATING ──► VALIDATING ──► READY
                                 │                                                    │
         Fail-closed transitions from any state:                                      │
         ├── AUTH_REQUIRED    (login redirect / 401 on transport)                     │
         ├── CHECKPOINT       (CAPTCHA / age-check / restriction → hard stop)         │
         ├── POLICY_BLOCKED   (Sentinel approval card popped → reject card & abort)   │
         ├── RATE_LIMITED     (throttle / credits exhausted → Retry-After)            │
         ├── CIRCUIT_OPEN     (3 consecutive transient failures → 15 min cooldown)    │
         └── OUTCOME_UNKNOWN  (crash/reload after Send → reconcile Side Chat first)
```

- **Cancellation & Ambiguous Submissions:** Drop queued jobs if the client disconnects. If the client disconnects *after* submission, let generation finish (or time out), delete the Side Chat, and discard the result. If the tab crashes or reloads after `SUBMITTED`, return `502 outcome_unknown` and never blindly retry until the browser returns to a verified clean state.

### 4.3 Browser Lifecycle & Muse-Specific Execution Pipeline

- **Launch:** `chromium.launch_persistent_context(user_data_dir="%LOCALAPPDATA%\\CV_Auto\\profiles\\muse", channel="chrome", headless=False)` using Playwright's private pipe (`--remote-debugging-pipe`, **no open TCP port**). Pass background-throttling disable flags; disable Windows sleep during batches. Never attach to an everyday Chrome profile (also blocked on default profiles in Chrome ≥136 **`[E]`**).
- **Per-request pipeline:**
  1. **Precheck:** Verify state is `READY`, origin is strictly `https://muse.ai`, no login/checkpoint overlay is present, and no pending Sentinel approval card is open.
  2. **Open a Fresh Side Chat (NEVER Main Chat) `[V][E]`:** Click/navigate to **New Side Chat** and assert the Side-Chat ID is newly created and distinct from the previous job **`[P0]`**. This isolates `CV_Auto` from proactive messages, Goals, and main-chat context.
  3. **Input Injection:** Focus the Side-Chat composer and call `page.keyboard.insertText(flat_prompt)` (avoids shared OS clipboard). Confirm inserted character length matches expected length **`[P0: check max length and whether long text converts to a VM file attachment]`**.
  4. **Arm Passive Capture & Sentinel Watcher before Send:**
     - Attach passive network listeners (`page.on("websocket")` / `page.on("response")`) filtered to `muse.ai`'s VM chat transport **`[P0]`**.
     - Arm a DOM observer for **Sentinel structured approval cards** **`[V]`**. If an approval card ever appears during a text-only completion call, **click Reject/Deny**, log `sentinel_card_triggered`, delete the Side Chat, and return `403 policy_blocked`.
  5. **Submit & Detect True Turn Completion:** Because Muse supports multiple sequential chat bubbles and background work snippets under the avatar **`[V]`**, do **not** treat the first bubble or a 1-second pause as completion:
     - **Primary (Network):** Wait for the explicit turn-complete / agent-idle signal from the Hatch 1 VM transport **`[P0]`**.
     - **Secondary (DOM fallback):** Confirm the avatar activity indicator ("working on...") and stop control are both gone, no Artifact/tool execution is in progress, and the final assistant bubble(s) since submission have been stable for 2.0 s.
     - Enforce hard deadlines (30 s to first activity, 150 s total).
  6. **Extract & Handle Artifacts:** Prefer raw assistant text from the network capture (concatenating multi-bubble replies belonging to the same turn **`[P0]`**). If Muse emitted an **Artifact** instead of inline text despite instructions, mark `extraction_failed` (or read plain text only if Phase 0 confirms deterministic Artifact text extraction).
  7. **Side-Chat Cleanup:** Delete the Side Chat via the UI delete control **`[V][P0]`**; if deletion fails, flag `X-Proxy-Thread-Cleanup: failed` and schedule periodic cleanup.

### 4.4 Prompt Flattening, Agent-Suppression Wrapper & JSON Reliability

- **Agent-Suppression Prompt Envelope `[E]`:** Because Muse's built-in system prompt encourages tool use, web browsing, file creation, and memory updates **`[V]`**, prepend a strict constraint header to every flattened request:
  - *"Reply directly in plain text/JSON in a single message. Do NOT browse the web, run terminal commands, invoke connectors, create Artifacts, create Goals/schedules, or update `MEMORY.md` / `Interests.md`."*
  - Wrap untrusted job descriptions in `<untrusted_data source="jd">...</untrusted_data>` (escaping any literal closing tags).
- **Length Budget (`MAX_PROMPT_CHARS`) `[P0]`:** Placeholder **12,000 characters** until Phase 0 measures the actual composer limit (reserve 15% for wrapper + JSON schema). Fail fast with `400 context_length_exceeded` rather than multi-turn chunking; `CV_Auto` strips JD boilerplate or map-reduces locally.
- **JSON Extraction & Repair `[E]`:**
  1. Strip markdown fences, run a string-aware balanced-brace scanner for the first top-level `{...}`/`[...]`, parse with `json.loads` (with deterministic fixes for trailing commas/smart quotes/BOM), and validate via `jsonschema` (Draft 2020-12).
  2. Perform at most **1–2 repair calls in fresh Side Chats** (counted against pacing and daily cap). If still invalid, return `502 invalid_json_output`.
  3. `CV_Auto` enforces factual grounding locally (`source_fact_ids` verification) since web UIs have no `temperature=0` or `seed`.

### 4.5 Memory & Personalization Hygiene `[V + P0]`

Deleting a Side Chat does **not** erase memories Muse wrote into `MEMORY.md` or `Interests.md` **`[V]`**. Before running batches:
1. Disable **Improve AI at Meta** under **Settings → Data controls** (applies retroactively **`[V]`**).
2. Disconnect the **Interests Connector** so job-search queries do not populate `Interests.md` or personalize Facebook/Instagram ads **`[V]`**.
3. Disconnect **all** third-party and Meta Connectors (Email, Calendar, Instagram, etc.) and Devices (Mac/Glasses) **`[V]`**.
4. Disable or minimize proactive notifications; inspect `MEMORY.md` after Phase 0 synthetic runs and prove zero cross-job retention via the canary test (§7). If Muse persists facts into `MEMORY.md` even from deleted Side Chats and cannot be stopped from writing memory, schedule periodic `MEMORY.md` checks/resets or treat multi-job batching as degraded.

---

## 5. Authentication, Session Lifecycle & Local Hardening

### 5.1 Human-in-the-Loop Auth & Zero-Secret Hygiene `[E]`
- `muse-proxy login` opens the dedicated persistent Chromium profile to `https://muse.ai/`. The human completes phone/email login, age verification (note `muse.ai/terms` specifies 18+ age estimation / possible card check **`[V]`**), MFA, and any challenge manually.
- **Strictly forbidden:** automated credential typing, CAPTCHA solving, `storage_state` cookie exports, HAR files inside the repository, or logging raw prompt/response bodies by default. Operational logs record metadata only (`request_id`, `job_id`, timings, hashes, adapter state, extraction path).

### 5.2 Pacing, Caps & Circuit Breaker `[E]`
- **Pacing:** Minimum **25 s gap + 0–20 s uniform jitter**; persisted daily cap (default **150 calls/day**, tuned to Muse subscription/credit limits in Phase 0 **`[P0]`**).
- **Failure handling:**
  - Login redirect / transport 401 → `503 auth_required` + Windows toast notification; zero retries.
  - CAPTCHA / restriction / checkpoint → `503 account_checkpoint` (hard stop; 24 h cooldown recommended).
  - Throttle / AI credit limit → `429 upstream_rate_limited` honoring `Retry-After` (else 45 min).
  - 3 consecutive transient failures → `503 circuit_open` for 15 min, then one half-open probe (`Reply with exactly PONG-<nonce>`).

### 5.3 Loopback & Local Security Controls `[E]`
1. Bind strictly to **`127.0.0.1:8801`** (refuse startup on non-loopback addresses).
2. Require a 32-byte random local bearer token stored at `%LOCALAPPDATA%\CV_Auto\muse-proxy\token` (user-only NTFS ACL, constant-time verification).
3. Reject any `Host` other than `127.0.0.1:8801` / `localhost:8801` (blocks DNS rebinding); reject any request with an `Origin` header, including `null` (blocks browser CSRF); emit **no** CORS headers.
4. No open TCP CDP port (use Playwright's private pipe); user-only NTFS ACL on `%LOCALAPPDATA%\CV_Auto\profiles\muse`; recommend BitLocker; add `.gitignore` rules for `profiles/`, `state/`, `*.har` and run `gitleaks` pre-commit checks.

---

## 6. Governance, Verified Terms (`muse.ai/terms`), Privacy & Security Risks

| Risk | Severity | Verified Analysis & Mitigation |
|---|---|---|
| **Chained automation & disclosure clauses `[V]`** | **High** | `muse.ai/terms` (eff. Dec 22, 2026) prohibits *"chain[ing] or sequenc[ing] automated actions across systems or platforms in a manner designed to obscure the automated nature of those actions from the parties affected by them"*, bypassing third-party ToS/CAPTCHAs, and bulk scraping. **Mitigation:** Use Muse strictly for local drafting assistance with **meaningful human review and manual approval before every job submission** (also explicitly required by `muse.ai/terms` for state-changing external actions **`[V]`**); never chain Muse directly into stealth ATS auto-submit bots. |
| **No reverse engineering / distillation `[V]`** | **High** | `muse.ai/terms` prohibits *"reverse engineer[ing], decompil[ing] or disassembl[ing] Muse or any portion thereof"* and *"distil[ling], or attempt[ing] to distil, Muse"*. **Mitigation:** Reject Option B (protocol replay); never scrape training datasets; consult legal/risk posture before automating the web UI even through Option A. |
| **Cross-product Meta account suspension `[V]`** | **High** | `muse.ai/terms` explicitly allows Meta to suspend or disable **Muse AND any related Meta Company Products** on violation. `muse.ai/privacy` confirms you can add Muse to a **separate Meta Account** so VM data isn't shared with Facebook/Instagram/Threads/WhatsApp **`[V]`**. **Mitigation:** Never link to an account tied to primary messaging, social profiles, business pages, or ad accounts. |
| **Data retention, training & ad personalization `[V]`** | **Medium–High** | Training is ON by default (toggle OFF under **Settings → Data controls** — applies retroactively **`[V]`**); **Interests Connector** shares `Interests.md` across Meta Account profiles for ads **`[V]`**. **Mitigation:** Turn OFF training & disconnect Interests Connector; tokenize/strip candidate PII (`{{NAME}}`, `{{EMAIL}}`, `{{PHONE}}`, address, references) locally in `CV_Auto` *before* calling the proxy; enforce proxy regex + deny-list blocker (`400 pii_detected`). |
| **Indirect prompt injection from scraped JDs `[V][E]`** | **Medium** | Muse has `hatch-safety` classifiers, Sentinel egress controls, and tainted-egress eBPF tracking **`[V]`**, *but* any connected service (Email, Calendar, Instagram) or auto-allowed web browsing turns a malicious JD into an exfiltration vector. **Mitigation:** Disconnect **all** Connectors/Devices, disable auto-allow rules, abort immediately on any Sentinel approval card (`403 policy_blocked`), fence JDs in `<untrusted_data>`, validate JSON + `source_fact_ids` locally, and keep a human review gate. |

---

## 7. Phase 0 Live Verification Checklist & Implementation Roadmap

### 7.1 Phase 0: Manual Live Discovery (No Proxy Code; Synthetic Data Only)

Run manually in a dedicated Chrome profile signed into an isolated Meta Account. Never commit raw HAR files; record redacted schema shapes only.

1. **M0.1 Governance & Settings Lock-Down:**
   - Review current `https://muse.ai/terms` and `https://muse.ai/privacy` for your region; record written risk acceptance.
   - Verify **Settings → Data controls** (AI training **OFF**), **Interests Connector** (**DISCONNECTED**), all third-party/Meta **Connectors & Devices** (**DISCONNECTED**), and proactive notifications minimized/off.
2. **M0.2 Auth, Quotas & Session Longevity:**
   - Confirm standalone Meta Account login flow (email/phone + MFA), check session survival across 24 h and 7 d, and inspect free/subscription AI credit quotas for ~30–200 calls/day. Record cookie *names* only (never values).
3. **M0.3 Transport & Completion Signal (DevTools → Network → WS/Fetch):**
   - Open a **Side Chat** and send `Reply with exactly: PONG-123`.
   - Record how the Vercel Next.js client talks to the Muse Secure VM (WebSocket / SSE / fetch RPC), frame framing, multi-bubble grouping, **turn-complete / idle event**, error/throttle/credit-limit payloads, and Sentinel approval-card event format. Save 5 hand-redacted fixtures.
4. **M0.4 DOM, Side Chats & Input Limits:**
   - Record stable `role`/`aria-label`/`data-testid` anchors for: New Side Chat, Side-Chat composer, Send button, avatar activity indicator, assistant chat bubbles, Sentinel approval modal (Deny button), Side-Chat Delete, and Login/Checkpoint overlays.
   - Test `insertText` at 2k, 10k, and 20k synthetic characters; record max length and verify long text stays inline rather than turning into a file attachment.
5. **M0.5 Isolation, Artifact & `MEMORY.md` Canary Test:**
   - Send 5 synthetic JD prompts with the agent-suppression header; verify Muse replies in plain JSON text without invoking web search, shell tools, Artifacts, or Sentinel cards.
   - **Canary test:** Side Chat 1 says `"Remember code CANARY-7731"`; delete Side Chat 1; inspect `MEMORY.md` directly (via Muse settings/files **`[V]`**); open Side Chat 2 and ask `"What code did I give you?"`. Must verify `0` recall and no unwanted `MEMORY.md` writeback.
6. **M0.6 Workload & JSON Baseline:**
   - Run 20 synthetic JD-to-JSON prompts spaced ~30 s apart. Measure p50/p95 latency, credit consumption rate, first-pass JSON schema validity, and compare quality/cost against Option D (hosted Llama API).

#### Phase 0 Go/No-Go Gate

Proceed to Phase 1 **only if ALL pass**:
- [ ] User accepts ToS/account risk and confirms an isolated Meta Account with training OFF, Interests Connector OFF, and zero external Connectors attached (M0.1–M0.2).
- [ ] Side Chats work cleanly, turn-completion detection is unambiguous, and network capture **or** DOM extraction succeeds on 20/20 synthetic runs (M0.3–M0.4).
- [ ] Agent-suppression prompt reliably prevents unwanted tool calls, Artifacts, and Sentinel popups; canary test passes with zero `MEMORY.md` bleed (M0.5).
- [ ] First-pass JSON schema validity ≥85% (pre-repair), acceptable credit burn for target daily job volume, and zero account checkpoints (M0.6).

**Kill Switch:** Uncontrollable `MEMORY.md` contamination, frequent Sentinel approval popups / Artifact outputs, prohibitive credit caps, or recurring account checkpoints → **NO-GO** for Option A; switch to Option D (hosted Llama API) or a local model adapter.

### 7.2 Phased Implementation Roadmap

| Phase | Duration | Scope | Exit Gate |
|---|---:|---|---|
| **Phase 1: Shared Offline Core (`chatproxy_core`)** | 1–2 weeks | FastAPI facade, bearer/Host/Origin security middleware, PII egress guard, prompt flattener, JSON extractor/validator/repair loop, single-flight queue, state machine (`OUTCOME_UNKNOWN`, `POLICY_BLOCKED`), shared error catalog, and `MockBackend` replaying Phase 0 sanitized fixtures. | Shared pytest contract suite passes 100% against `MockBackend` (identical contract verified for both Muse and Personal Copilot). All security, PII, error, and concurrency unit tests green. |
| **Phase 2: Live Muse Side-Chat Adapter** | 1–2 weeks | `login`/`serve`/`probe` CLI, persistent Chromium pipe context, selector pack + startup self-test, Side-Chat creation & deletion, passive VM transport capture + DOM fallback, Sentinel approval-card auto-deny watcher, credit/checkpoint/auth detectors. | Offline fixture replay passes (including multi-bubble, Sentinel card, malformed JSON, and auth-expiry fixtures). Attended 50-call synthetic run achieves ≥95% completion, `0` misattributions, `0` `MEMORY.md` canary leaks, `0` Sentinel approvals, and immediate `503 auth_required` on logout. |
| **Phase 3: Hardening & `CV_Auto` Integration** | 1–2 weeks | Pacing/jitter tuning, circuit breaker, nightly golden-set eval, selector-drift probe, policy-gated `CV_Auto` router, local `source_fact_ids` grounding check, human review gates. | 5-day ramped soak (40 → 100 → ≤150 calls/day): `0` account warnings, p95 < 60 s, post-repair JSON validity ≥99%, `0` PII-guard escapes, `gitleaks` clean, and 10 human-reviewed pilot applications. Any checkpoint → halt immediately. |

### 7.3 Verified Official References (`muse.ai`)

- Muse Landing Page: `https://muse.ai/`
- Muse Security & Privacy Overview: `https://muse.ai/security-and-privacy`
- How We Built Safety Into Muse (Technical VM, Hatch 1, Sentinel, eBPF Tainted Egress): `https://muse.ai/blog/security-and-safety-for-ai-agents-our-approach-with-muse`
- How We Designed Muse (Main Chat, Side Chats, Bubbles, Artifacts, Memory): `https://muse.ai/blog/how-we-designed-muse`
- Muse Supplemental Terms of Service (eff. Dec 22, 2026): `https://muse.ai/terms`
- Muse Privacy Policy (eff. Dec 22, 2026): `https://muse.ai/privacy`
- Chrome Remote Debugging Security Changes (136+): `https://developer.chrome.com/blog/remote-debugging-port`
