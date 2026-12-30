# Personal M365 Copilot Proxy — Architecture & Feasibility Plan

> **Scope:** Planning-only architecture and feasibility assessment for `CV_Auto` (Windows local job-application automation), scoped strictly to a **Personal Microsoft Account (MSA)** accessing consumer Microsoft Copilot / personal M365 Copilot web chat. Public URLs and Microsoft's current Copilot Supplemental Terms of Use were verified live; authenticated session traffic, DOM selectors, and usage caps were **not** probed and remain Phase 0 checks.
>
> **Claim tags:** **`[V]`** Verified from official Microsoft public pages (checked Dec 2026) · **`[E]`** Established architectural principle or documented platform behavior · **`[P0]`** Unverified authenticated UI, transport, or limit detail to confirm in Phase 0.

---

## 1. Executive Summary & Feasibility Verdict

### 1.1 Target Surface & Scope `[V]`

- **Target identity:** **Personal Microsoft Account (MSA)** (free consumer Copilot, Copilot Pro, or M365 Personal/Family with Copilot).
- **Verified web entry points:**
  - `https://copilot.microsoft.com` redirects directly to **`https://copilot.com/`** (`copilot.com/login`, `copilot.com/create`, `copilot.com/cowork`).
  - `https://m365.cloud.microsoft/chat` redirects to `https://login.microsoftonline.com/common/oauth2/v2.0/authorize` (the `/common` endpoint accepts **both** personal MSAs and work/school Entra accounts, so preflight identity checks are still mandatory).
- **Out of scope (hard exclusion):** Employer-managed Entra ID / corporate M365 Copilot accounts and employer-managed Windows laptops (excluded due to Purview Audit/eDiscovery visibility, employer AUP risk, Work-grounding data bleed, and Windows WAM/PRT silent corporate SSO — see §5.2).

### 1.2 Feasibility Matrix (Personal Microsoft Account)

| Dimension | Verdict | Rationale |
|---|---|---|
| **Technical feasibility** | **Conditional-Go** | Driving a dedicated, human-authenticated Edge profile via Playwright (Option A) with passive WSS/SSE capture + DOM fallback is technically feasible **`[E]`**, pending Phase 0 confirmation of exact framing, character caps, and Memory isolation **`[P0]`**. |
| **Terms of Use & Account Ban Risk** | **CRITICAL / Direct ToS Conflict** | Verified **Microsoft Copilot Supplemental Terms of Use** (effective Aug 18, 2026) explicitly state: *"Don't use tools or computer programs (like bots or scrapers) to access Copilot"* and allow Microsoft to *"limit, suspend, or permanently revoke your access to or use of Copilot **(and potentially all other Services)** in our sole discretion, at any time and without notice"* **`[V]`**. |
| **Batch throughput (10–50 jobs/day)** | **Unproven until Phase 0** | With ATS questions batched per job (3–4 calls/job), 10–50 jobs/day = **30–200 calls/day** (300–400 unbatched). Consumer Copilot daily/hourly caps and anti-abuse throttling may block sustained batches **`[P0]`**. |
| **Privacy / PII & Personal Data** | **Conditional-Go** | Safe only if `CV_Auto` strips/tokenizes candidate PII locally before egress, personal M365 connectors (Outlook/OneDrive) and Copilot Memory/personalization are disabled, and consumer privacy/model-training settings are configured in Phase 0 **`[P0]`**. |
| **Reliability & Maintenance** | **Conditional-Go (moderate–high upkeep)** | Consumer Copilot frequently injects inline citations, reference cards, and suggested follow-ups, changes web selectors/transports silently, and exposes no `temperature`/`seed` controls. |

**Overall Verdict: HOLD pending Phase 0 Gates (`C0.1–C0.7`) — and DO NOT run on a primary personal Microsoft Account.** Because Microsoft's Aug 18, 2026 Terms explicitly prohibit bots/scrapers and carry account-wide termination risk (affecting Outlook, OneDrive, Windows licenses, and Xbox tied to that MSA), **Option D (official pay-as-you-go API such as Azure OpenAI, OpenAI API, or hosted Llama)** is strongly superior on both compliance and reliability for pennies–low dollars per day. Proceed with Option A only on a non-critical, isolated personal MSA if you explicitly accept the ToS and account-suspension risk.

---

## 2. System Boundary & `CV_Auto` Integration

### 2.1 Trust Boundary & Responsibilities

All `.docx`/`.pdf` parsing, tailored CV rendering, and ATS portal file uploads remain **locally inside `CV_Auto`** — never uploaded to Copilot or handled by the proxy.

| `CV_Auto` Local Pipeline (Outside Proxy) | Personal Copilot Proxy (`127.0.0.1:8802`) |
|---|---|
| Parse master resume (`.docx`/`.pdf`/JSON) and clean scraped job descriptions | Loopback OpenAI-compatible HTTP API (text-only) |
| **Minimize & tokenize PII** (`{{NAME}}`, `{{EMAIL}}`, `{{PHONE}}`, address) before egress; rehydrate locally | Last-mile PII egress guard (defense in depth) |
| Verify tailored CV bullets against local candidate `source_fact_ids` | Prompt flattening, length-budget enforcement, citation/card stripping |
| Render tailored `.docx`/`.pdf` CVs and cover letters locally | Single-flight serialized queue, pacing, circuit breaker, state machine |
| Human review gate before submission; upload files & fill ATS forms locally | Isolated dedicated Edge profile, MSA identity & capability verifier, passive WSS/SSE tap + DOM fallback |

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
                          ▼ :8802/v1                      ▼ :8801/v1
┌──── Personal Copilot Proxy (chatproxy_core) ─────────┐  ┌── Muse Proxy ───┐
│ FastAPI → Host/Origin/Bearer Guard → PII Guard       │  │ Identical HTTP  │
│ → Length Budget → Single-Flight Queue (1 worker)     │  │ contract & core │
│ → Flatten + JSON Wrapper → MSA/Connector Gate        │  └─────────────────┘
│ → Playwright Adapter ──(private pipe, no TCP port)───┼──► Headed Edge
│    ▲ Passive WSS/SSE Tap + DOM Fallback              │    (%LOCALAPPDATA%
│ ← Strip Citations → JSON Validate/Repair → New Chat  │     isolated profile;
└─────────────────────────┬────────────────────────────┘     human MSA login)
                          │                                         │ HTTPS/WSS
                          ▼                                         ▼
              Local Fact & Schema Check                     https://copilot.com/
              → Rehydrate PII → Render .docx/.pdf           (or personal M365
              → Human Review → Local ATS Upload              Copilot web [P0])
```

### 2.2 Shared OpenAI-Compatible Contract (Byte-for-Byte Match with Muse Proxy)

Both proxies share `chatproxy_core` so `CV_Auto` uses one OpenAI SDK integration across `:8801` (Muse) and `:8802` (Personal Copilot), differing only by `base_url` and `model`.

#### Endpoints

| Endpoint | Behavior |
|---|---|
| `GET /health` | Unauthenticated local readiness probe (no account details or PII). Returns `{http_ok, adapter_state, backend, identity_class, queue_depth, calls_today, daily_cap, last_success_at, adapter_version}`. |
| `GET /v1/models` | Authenticated. Returns `{"object":"list","data":[{"id":"copilot-consumer-web","object":"model","owned_by":"local-proxy"}]}`. |
| `POST /v1/chat/completions` | Authenticated. Bounded text-only chat completions returning OpenAI `chat.completion` JSON. |

#### Honest Compatibility Rules `[E]`

| Parameter / Feature | Handling |
|---|---|
| `model`, `messages[]` (`system`, `user`, `assistant`; string or text-only parts) | Accepted. Flattened into a single new-chat user prompt. **Caveat:** Flattening `system` into user text does *not* reproduce true privileged system-role semantics; Copilot's own system prompt overrides instructions. |
| `stream: false` | Supported (canonical contract for all `CV_Auto` workloads). |
| `stream: true` | **Rejected in Phase 1** (`400 unsupported_parameter`). Copilot frequently sends full-text replacement snapshots, delayed inline citations, and moderation rewrites; optional Phase 2 SSE streaming is limited to non-JSON text with lookbehind buffering for split citation markers. |
| `response_format` (`text`, `json_object`, `json_schema`) | Prompt-instructed + **local citation stripping, extraction, schema validation, and single repair**. |
| `max_tokens` | Advisory prompt length hint only. |
| `temperature`, `top_p`, `seed`, `user` | Not controllable in Copilot web UI; reject in strict mode or ignore and list in `X-Proxy-Ignored-Params`. |
| `tools`, `functions`, `n > 1`, `logprobs`, image/audio/file parts | Rejected with `400 unsupported_parameter`. |
| `usage` object | Character heuristic (`chars // 4`) explicitly tagged `"estimated": true`. |

#### Shared Error Catalog (Identical to Muse Proxy)

| Condition | HTTP | `type` / `code` | Required `CV_Auto` Client Action |
|---|---:|---|---|
| Missing or invalid local bearer token | `401` | `authentication_error` / `invalid_api_key` | Fix local config; do not retry. |
| Non-loopback `Host` or any `Origin` header | `403` | `permission_error` / `forbidden_origin` | Security block; never retry. |
| **Non-personal (Entra/Work) identity detected, connected data/Work toggle active, `*.mcas.ms` proxy, or policy banner** | `403` | `permission_error` / `policy_blocked` | **Hard stop.** Never retry; verify personal MSA & unmanaged machine isolation. |
| Unsupported param or malformed request | `400` | `invalid_request_error` / `unsupported_parameter` | Fix caller payload. |
| Prompt exceeds measured character cap | `400` | `invalid_request_error` / `context_length_exceeded` | Trim JD boilerplate or map-reduce locally. |
| Unredacted PII detected by egress guard | `400` | `invalid_request_error` / `pii_detected` | Fix local PII tokenization. |
| Queue full, daily cap hit, or upstream throttle | `429` | `rate_limit_error` / `queue_full`, `daily_cap_reached`, `upstream_rate_limited` (`Retry-After`) | Back off or defer; fail over only if user policy explicitly allows. |
| Both network tap and DOM fallback failed | `502` | `server_error` / `extraction_failed` | Retry once after checking selector drift. |
| JSON still invalid after repair attempt | `502` | `server_error` / `invalid_json_output` | Flag for review or permitted fallback. |
| **Ambiguous submission** (disconnect/reload/auth-drop after Send) | `502` | `server_error` / `outcome_unknown` | **Do NOT blindly retry.** Reconcile browser state first. |
| Browser disconnected/crashed before Send | `503` | `server_error` / `bridge_unavailable` | Restart bridge or defer. |
| Upstream MSA session expired / MFA needed | `503` | `server_error` / `auth_required` | **Pause batch; human signs in manually.** |
| CAPTCHA / account challenge / restriction | `503` | `server_error` / `account_checkpoint` | **Hard stop** until human clears & verifies. |
| Circuit breaker open | `503` | `server_error` / `circuit_open` (`Retry-After`) | Wait for cooldown. |
| No completion within deadline | `504` | `server_error` / `upstream_timeout` | Check tab state; retry at most once if cleanly aborted. |
| Copilot refusal / forced new-topic deflection | `200` | `finish_reason: "content_filter"`, `message.refusal` set | Rephrase or escalate to human. |

**Mandatory SDK Rules `[E]`:** Initialize `CV_Auto`'s OpenAI client with **`max_retries=0`**, and **never silently route** candidate data between Microsoft Copilot and Meta Muse without explicit user opt-in.

---

## 3. Architectural Options Comparison

| Criterion | **A. Playwright Persistent Browser Bridge (Edge) + Passive WSS/SSE Tap & DOM Fallback** | **B. Direct Consumer WebSocket / HTTP Replay** | **C. Local Browser Extension + Native Messaging / Local WS Relay** | **D. Official APIs (Azure OpenAI / OpenAI / Hosted Llama — Benchmark Only)** |
|---|---|---|---|---|
| **Mechanism** | Types into `copilot.com` compose box inside dedicated Edge profile; passively reads page's WSS/SSE frames + DOM fallback | Python client replays undocumented consumer chat WebSocket/HTTP APIs using harvested MSA tokens/cookies | MV3 extension drives DOM + relays via Native Messaging or local WS | Documented commercial REST API with API key |
| **Credential handling** | MSA cookies & MSAL tokens stay strictly inside Edge profile **`[E]`** | **Violates constraint:** requires extracting cookies/tokens | Stays inside browser | Standard API key |
| **Session & anti-bot resilience** | Moderate (real Edge channel + browser's own MSAL refresh; Playwright adds automation flags) | **High ban risk:** non-browser TLS/HTTP2 fingerprint + missing client telemetry | Lowest automation fingerprint (runs inside standard interactive Edge) | None (sanctioned) |
| **Protocol / UI drift** | Medium (dual independent read paths: passive network tap + versioned DOM selector pack) | **Severe:** internal consumer WSS/SSE frame schemas change without notice **`[P0]`** | Medium (DOM drift + MV3 service-worker suspension + extension packaging) | Very low (versioned API) |
| **ToS standing** | Direct conflict with Aug 2026 Terms ("Don't use bots or scrapers") **`[V]`** | Worst (bots + credential reuse + reverse engineering) | Direct conflict with Aug 2026 Terms **`[V]`** | **Fully sanctioned** (no MSA ban risk; native JSON schema & `temperature=0`) |
| **Decision** | **Recommended Proxy Option** (only if Option D is excluded & risk is accepted) | **Rejected** | **Fallback Plan B** (only in a dedicated profile if Option A triggers automation challenges) | **Strongest practical recommendation** (cents–low $/day for 10–50 jobs/day) |

**Why Option A is the right proxy design under the web-UI constraint `[E]`:**
1. Microsoft's web sign-in (MSA + MSAL.js silent refresh + anti-abuse telemetry) runs natively inside Edge. Never touching or copying tokens preserves security boundaries and avoids immediate token-replay flags.
2. Passive network reading extracts raw text without DOM rendering artifacts, while the DOM acts as an independent backup when message schemas shift.
3. Launching an isolated Edge profile via Playwright's private pipe avoids opening a TCP debugging port and separates automation from everyday browsing.

---

## 4. Recommended Proxy Architecture

### 4.1 Process Layout & Single-Flight Queue `[E]`

Shares `chatproxy_core` with the Muse proxy (`127.0.0.1:8802`, Python 3.11+, `FastAPI` + `uvicorn` + `playwright.async_api`):

```text
chatproxy_core/       contract.py  server.py  security.py  queue.py  flatten.py  jsonmode.py  pii_guard.py  errors.py
m365_copilot_proxy/   adapter.py   state.py   tap.py       dom.py    sanitize.py  identity_gate.py  selectors.toml  cli.py
tests/                contract/ (shared suite)  fixtures/ (sanitized)  unit/
```

- **Serialized single-flight worker (`asyncio.Queue(maxsize=20)`, 1 worker):** One active chat per dedicated Edge profile eliminates cross-job attribution bugs and halves anti-abuse signals.
- **State machine:** Identical to the Muse proxy (`STOPPED → AUTH_REQUIRED → READY → RESERVED → SUBMITTED → GENERATING → VALIDATING → READY`, with fail-closed `POLICY_BLOCKED`, `CHECKPOINT`, `RATE_LIMITED`, `CIRCUIT_OPEN`, and `OUTCOME_UNKNOWN`).
- **Pacing & daily budget:** Minimum **25 s gap + 0–20 s uniform jitter**; configurable persisted daily cap (default **150 calls/day**, verified against real consumer rate caps in Phase 0 **`[P0]`**).

### 4.2 Browser Bridge & Personal-Copilot Execution Pipeline

- **Launch Mode (Preferred A1):** `playwright.chromium.launch_persistent_context(channel="msedge", headless=False, user_data_dir="%LOCALAPPDATA%\\CV_Auto\\profiles\\copilot-personal")` over Playwright's private pipe (**no TCP debugging port**). Pass background-throttling disable flags and disable Windows sleep during batches.
- **Fallback Mode (A2, Phase 0 diagnostic only):** Launching a dedicated non-default Edge profile with a random loopback `--remote-debugging-port` if A1 hits automation-flag challenges. Note Chrome/Edge ≥136 restrictions prohibit remote debugging on the default user-data directory **`[E for Chrome, P0 for Edge]`**. Never attach to your daily-use Edge profile.
- **Per-request pipeline:**
  1. **Origin & Personal-MSA Preflight:** Confirm URL host is on the consumer allowlist (`copilot.com`, `copilot.microsoft.com`, or verified personal `m365.cloud.microsoft/chat` **`[P0]`**). Abort immediately with `503 auth_required` on `login.live.com` / `login.microsoftonline.com`, or `403 policy_blocked` if any organizational/Work indicator or `*.mcas.ms` proxy appears.
  2. **Stateless New-Chat Reset:** Click **New Chat** (or navigate to the clean chat route) and assert zero prior message nodes remain so Job A never bleeds into Job B.
  3. **Input Injection:** Focus the compose box and call `page.keyboard.insertText(flat_prompt)` (never use the shared OS clipboard). Verify inserted character count matches expected prompt length.
  4. **Arm Passive Tap before Send:** Attach `page.on("websocket")` (`framereceived`) and/or `page.on("response")` listeners filtered to the confirmed consumer Copilot transport **`[P0: WSS/SSE framing, snapshot replacements vs. append deltas]`**.
  5. **Submit & Detect True Completion (fail-closed):** In Copilot streams, transport acknowledgement ≠ model acceptance, and visible paragraphs may still receive trailing citations or moderation swaps **`[E]`**:
     - **Primary (Network):** Wait for the explicit final-message / completion frame **`[P0]`**.
     - **Secondary (DOM fallback):** Confirm the Stop-generating button disappears **and** the newly added assistant message node text is unchanged for 1.5 s (logged as `DEGRADED`).
     - Deadlines: 30 s to first activity, 150 s total. If a disconnect, reload, or auth expiry occurs after `SUBMITTED`, transition to `OUTCOME_UNKNOWN` (`502 outcome_unknown`).
  6. **Sanitize, Validate & Clean Up:** Strip inline citations/cards (§4.3), parse & validate JSON, optionally delete the conversation in chat history, release the worker, and apply pacing.

### 4.3 Handling Personal Copilot-Specific Output Quirks

1. **Citation & Card Stripping (before JSON parsing) `[E + P0]`:**
   - Consumer Copilot frequently searches the web and embeds inline superscripts (`[^1^]`, `[1]`, `【1†source】`), markdown anchor links, trailing `"Sources"` / `"Learn more"` blocks, adaptive cards, and suggested follow-up chips.
   - **Primary defense:** Extract only the assistant message text field from the captured network payload (ignoring attribution/card/suggestion objects).
   - **Sanitizer pass (fixture-driven from Phase 0):** Strip inline citation tokens, trailing source lists, zero-width characters, and NBSPs before JSON extraction.
   - *Note on Aug 2026 Terms `[V]`*: Microsoft's Terms prohibit stripping AI *content credentials/provenance marks* from Creations. The sanitizer only cleans chat-UI citation chrome so structured local JSON parses cleanly — do not strip C2PA/watermark metadata from generated media or falsify provenance where disclosure is required.
2. **JSON Pipeline & Single Repair `[E]`:**
   - Strip code fences → string-aware balanced-brace scan for first top-level `{...}`/`[...]` → `json.loads` (with deterministic fixes for trailing commas/smart quotes/BOM) → `jsonschema` validation.
   - At most **1 repair attempt in a fresh chat** (counted against pacing and daily cap). If still invalid, return `502 invalid_json_output`.
   - `CV_Auto` enforces factual grounding locally (`source_fact_ids` verification).
3. **Refusal Mapping `[E]`:**
   - Detect Copilot safety refusals or forced new-topic resets **`[P0]`** and map cleanly to HTTP `200` with `finish_reason: "content_filter"` and `message.refusal`.
4. **Prompt Length Cap (No Proxy-Side Multi-Turn Chunking) `[E + P0]`:**
   - Consumer Copilot imposes strict compose-box character limits (conservative placeholder: **8,000 characters** until Phase 0 measures the real cap **`[P0]`**).
   - Fail fast with `400 context_length_exceeded` rather than stateful multi-turn chunking; `CV_Auto` trims JD boilerplate or map-reduces locally across stateless calls.

---

## 5. Personal MSA Session Lifecycle, Device Isolation & Local Hardening

### 5.1 Personal MSA Auth & Session Lifecycle `[E]`
- `copilot-proxy login` opens the dedicated persistent Edge profile to `https://copilot.com/`. The human completes Microsoft Account login, MFA/Passkey, and any CAPTCHA manually.
- Consumer MSA "Stay signed in" sessions typically last longer than corporate Entra sessions, but risk challenges, CAPTCHAs, or MSAL token expiry can still occur **`[P0]`**.
- **Expiry detection (any signal triggers `AUTH_REQUIRED`):** redirect to `login.live.com` / `login.microsoftonline.com`, HTTP `401`/`403` on the chat transport, missing composer paired with a Sign-In button, or auth-related WebSocket close code **`[P0]`**.
- **Zero-secret hygiene:** Never type credentials programmatically, never solve CAPTCHAs, never export `storage_state`/cookies/HARs into the repo, and never log prompt or response bodies by default.

### 5.2 Important Windows Device Guardrail (Avoiding Accidental Corporate SSO) `[E]`
Even when targeting a **personal Microsoft account**, do **not** run this proxy on an **employer-managed / Entra-joined Windows laptop**:
- On Entra-joined or Workplace-joined Windows machines, Edge can silently acquire an employer Primary Refresh Token (PRT) via Windows Web Account Manager (WAM) even in a new browser profile — and `m365.cloud.microsoft/chat` routes through `login.microsoftonline.com/common`, which can silently resolve to a work account!
- Employer Intune policies (`DeveloperToolsAvailability=2`, remote-debugging bans, profile restrictions) and Endpoint DLP also apply machine-wide regardless of browser profile.
- **Rule:** Run Personal Copilot `CV_Auto` exclusively on an **independently controlled, unmanaged personal Windows machine** (`dsregcmd /status` confirms `AzureAdJoined: NO` and `WorkplaceJoined: NO`).

### 5.3 Loopback & Local Security Controls `[E]`
Identical to the Muse proxy:
1. Bind strictly to **`127.0.0.1:8802`** (refuse non-loopback bindings).
2. Require a 32-byte random loopback bearer token at `%LOCALAPPDATA%\CV_Auto\copilot-proxy\token` (user-only NTFS ACL, constant-time verification).
3. Enforce strict `Host` (`127.0.0.1:8802` / `localhost:8802`) and reject any `Origin` header (including `null`); emit **no** CORS headers.
4. Use Playwright's private pipe (no exposed TCP CDP port); apply user-only NTFS ACLs to `%LOCALAPPDATA%\CV_Auto\profiles\copilot-personal`; recommend BitLocker; add `.gitignore` guards for `profiles/`, `state/`, `*.har` and run `gitleaks` pre-commit checks.

---

## 6. Governance, Verified Terms, Privacy & Security Risks

| Risk | Severity | Verified Analysis & Mitigation |
|---|---|---|
| **Explicit Anti-Bot Clause & Whole-MSA Suspension `[V]`** | **CRITICAL** | Verified Aug 18, 2026 **Microsoft Copilot Supplemental Terms of Use**: *"Don't use tools or computer programs (like bots or scrapers) to access Copilot"* and *"we may limit, suspend, or permanently revoke your access to or use of Copilot **(and potentially all other Services)** in our sole discretion, at any time and without notice."* **Mitigation:** Never use your primary personal Microsoft Account (email/OneDrive/Windows/paid M365 Family). Seriously weigh **Option D** (pay-as-you-go API) before investing implementation time here. |
| **Connected Personal Data + Indirect Prompt Injection `[E]`** | **High** | Untrusted scraped JDs can embed hidden prompt injections. If your personal MSA has Copilot connected to personal Outlook email, OneDrive files, Copilot Tasks, or Cowork actions, a malicious JD could exfiltrate personal info into generated application text. **Mitigation:** Use a clean, unlinked personal MSA with zero Outlook/OneDrive/plugin connectors enabled, fence JDs in `<untrusted_data>`, enforce strict JSON schemas + local `source_fact_ids` verification, and keep a human review gate before every ATS submission. |
| **Cross-Chat Memory & Model Training `[P0]`** | **Medium–High** | Consumer Copilot supports Memory/personalization ("things you have asked Copilot to remember" **`[V]`**) and consumer privacy/model-training toggles. **Mitigation:** Turn OFF Copilot Memory, personalization, and model-training toggles in Phase 0 and prove zero bleed via the canary test (§7). |
| **Candidate PII Exposure** | **High** | Strip/tokenize direct PII (`{{NAME}}`, `{{EMAIL}}`, `{{PHONE}}`, address, references) locally in `CV_Auto` before egress; enforce the proxy's regex + deny-list blocker (`400 pii_detected`). Rehydrate locally during `.docx`/`.pdf` rendering only. |
| **UI & Transport Drift `[E]`** | **Medium** | `copilot.com` and consumer M365 web chat evolve frequently. Maintain dual capture paths (passive WSS/SSE tap + versioned DOM selector pack) and startup selector self-tests. |

---

## 7. Phase 0 Live Verification Checklist & Implementation Roadmap

### 7.1 Phase 0: Manual Live Discovery (No Proxy Code; Synthetic Non-PII Data Only)

Run manually on an **unmanaged personal Windows machine** using a **dedicated, non-primary personal Microsoft Account**. Never save raw HAR files in the repo; transcribe redacted shapes only.

1. **C0.1 Decision & Risk Gate:** Re-read `https://www.microsoft.com/en-us/microsoft-copilot/for-individuals/termsofuse` (specifically the anti-bot clause and account-suspension scope). Decide explicitly whether to proceed on a non-primary personal MSA or pivot directly to Option D (official API).
2. **C0.2 Unmanaged Device & Clean MSA Check:**
   - Run `dsregcmd /status` and confirm `AzureAdJoined: NO` and `WorkplaceJoined: NO` (no corporate WAM/PRT SSO).
   - Confirm the target MSA has no critical Outlook/OneDrive/Windows dependencies and no connected email/file plugins.
3. **C0.3 Entry Point & Persistent Edge Attach:**
   - Launch Playwright persistent Edge (`channel="msedge"`, profile under `%LOCALAPPDATA%\CV_Auto\profiles\copilot-personal`).
   - Sign in manually to `https://copilot.com/` (and check whether your personal M365 subscription uses `copilot.com` or `m365.cloud.microsoft/chat`). Record final URL, SKU tier, and 24-hour session persistence.
4. **C0.4 Memory, Training & Canary Test:**
   - Disable Copilot Memory, personalization, and model-training toggles in account/Copilot privacy settings.
   - **Canary test:** Chat 1 says `"Remember code ZEBRA-7731"`; click New Chat; Chat 2 asks `"What code did I give you?"`. Must return `0` recall.
5. **C0.5 Transport & Citation Inspection (DevTools → Network → WS/Fetch):**
   - Send `Reply with exactly: PONG-123` and one synthetic JD prompt.
   - Record transport host/path, framing (WSS/SSE, snapshot vs. delta updates), final-message marker, inline citation format, card/suggestion fields, and throttle/refusal/auth-error shapes. Save 5 hand-redacted fixtures.
6. **C0.6 DOM & Prompt Cap Measurement:**
   - Capture stable `role`/`aria-label`/`data-testid` anchors for composer, Send, Stop, assistant message nodes, New Chat, and Sign-In overlay.
   - Test `insertText` at 2k, 4k, 8k, 12k, and 16k synthetic characters to establish the true `MAX_PROMPT_CHARS`.
7. **C0.7 Pacing & JSON Baseline:**
   - Run 20 synthetic JD-to-JSON prompts spaced ≥25 s apart. Record p50/p95 latency, raw vs. post-sanitization JSON validity, citation artifact rate, refusal rate, and any consumer rate limits or CAPTCHAs.

#### Phase 0 Go/No-Go Gate

Proceed to Phase 1 **only if ALL hold**:
- [ ] Explicit risk acceptance of Microsoft's consumer Terms on a non-primary personal MSA (C0.1).
- [ ] Confirmed unmanaged personal Windows environment and isolated personal MSA with no connected personal email/OneDrive plugins (C0.2).
- [ ] Persistent Edge launch works cleanly; Memory disabled and canary test passes (`0` recall) (C0.3–C0.4).
- [ ] Network tap **or** DOM extraction succeeds on 20/20 synthetic runs; post-sanitization JSON validity ≥85%; no recurring CAPTCHAs (C0.5–C0.7).

**Immediate No-Go Triggers (at any phase):** Account warning/restriction; recurring CAPTCHAs; canary bleed; employer identity/device contamination; post-repair JSON validity <90%. Pivot to Option D (official pay-as-you-go API) or a local model adapter.

### 7.2 Phased Implementation Roadmap

| Phase | Duration | Scope | Exit Gate |
|---|---:|---|---|
| **Phase 1: Shared Core & Contract (`chatproxy_core`)** | 3–4 days | Reuse `chatproxy_core` shared with Muse: FastAPI facade, bearer/Host/Origin guard, PII guard, single-flight queue, state machine (`OUTCOME_UNKNOWN`, `POLICY_BLOCKED`), shared error catalog, citation-sanitizer tests against Phase 0 fixtures, `MockBackend`. | Shared pytest contract suite passes 100% against `MockBackend` (identical contract verified across both proxies). |
| **Phase 2: Personal Copilot Browser Bridge** | 5–7 days | `login`/`serve`/`probe` CLI, persistent Edge pipe context, selector pack + startup self-test, personal-MSA preflight gate, passive WSS/SSE tap + DOM fallback, citation stripper, refusal classifier, single JSON repair loop. | Offline Playwright fixture replay passes (including throttle, auth-expiry, citation-heavy, and ambiguous-submission fixtures). Attended 50-call synthetic soak achieves ≥95% post-repair JSON validity, p95 ≤ 45 s, `0` canary leaks, `0` citation artifacts in JSON, and ≥90% DOM-fallback parity. |
| **Phase 3: `CV_Auto` Integration & Pilot** | 3–5 days | Policy-gated router (no silent cross-provider PII routing), local PII tokenization/rehydration, local `source_fact_ids` grounding check, Windows toast alerts for `AUTH_REQUIRED`. | End-to-end tests confirm immediate `503 auth_required` on logout with no hung worker, circuit breaker triggers cleanly, `0` PII/body leaks in logs, `gitleaks` clean, and 10 human-reviewed pilot applications succeed. |

### 7.3 Verified Official References (Microsoft)

- Personal Copilot Web Entry Point: `https://copilot.com/` (`copilot.microsoft.com` redirects here)
- M365 Chat Entry Point (`/common` auth): `https://m365.cloud.microsoft/chat`
- Microsoft Copilot Supplemental Terms of Use (eff. Aug 18, 2026): `https://www.microsoft.com/en-us/microsoft-copilot/for-individuals/termsofuse`
- Microsoft Services Agreement: `https://www.microsoft.com/en-us/servicesagreement`
- Microsoft Privacy Statement: `https://privacy.microsoft.com/privacystatement`
- Chrome/Chromium Remote Debugging Security Changes (136+): `https://developer.chrome.com/blog/remote-debugging-port`
