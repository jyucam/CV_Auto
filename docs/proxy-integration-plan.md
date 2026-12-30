# Proxy integration plan

CV_Auto works out of the box with **mock review + manual Muse**. Optional Playwright bridges are implemented; do not connect a real account until the applicable attended checks in the [personal Windows setup guide](../PROXY_SETUP_README.md) pass. That guide also covers the official API and local Ollama alternatives.

| Surface | Contract and implementation |
| --- | --- |
| CV_Auto API and SPA, `127.0.0.1:8800` | `web/src/api.ts` → `cvauto/api/app.py`. FastAPI serves `web/dist/`; all `/api/*` routes require a bearer token. Review requests go through `cvauto/review/service.py` and `cvauto/review/client.py`; they remove or tokenize contact details, and strict mode redacts known organizations. |
| Copilot text proxy, `127.0.0.1:8802` | `python -m m365_proxy.cli serve`, model `copilot-consumer-web`. `m365_proxy/adapter.py` checks the personal identity and opens a fresh turn in the dedicated Edge profile. |
| Muse application dispatch, inside CV_Auto | `cvauto/muse_bridge/auto.py` uses a dedicated Chrome profile. `manual.py` and `schemas.py` own packet generation, CP1/CP2 guards, and report and receipt validation in both modes. No Muse text proxy is needed. |
| Optional Muse text proxy, `127.0.0.1:8801` | `python -m muse_proxy.cli serve`, model `muse-web`. `muse_proxy/adapter.py` uses a fresh Side Chat per turn and deletes it after capture. It never accepts PDFs or ATS packets. |

## Text proxy lifecycle and safety

`chatproxy_core/server.py` provides loopback `GET /health` and bearer-authenticated `/v1/models` and `/v1/chat/completions`. `SingleFlightQueue` owns pacing, limits, and JSON validation/repair. It stops on `outcome_unknown` to prevent a replay, and shuts down before the browser context. `chatproxy_core/browser.py` validates selector packs, starts installed Edge/Chrome over Playwright's private pipe and checks the current origin. Capture is passive: configured same-origin JSON/SSE/WebSocket completion events or stable new assistant DOM text after Working/Stop clears. No private endpoint is called directly. CLI `login` and `probe` run in the same dedicated profile, without sending a prompt.

With Copilot, stop on Defender session proxy, work/connected-data indicators, sign-in or checkpoint screens. For a text-only Muse turn, a Sentinel card means deny (if the scoped Deny selector is configured), attempt cleanup, and return `policy_blocked`. The bridge never clicks Approve.

Token files are separate under `%LOCALAPPDATA%\CV_Auto\<service>\token`: `cvauto` for `:8800`, `copilot-proxy` for `:8802`, and `muse-proxy` for `:8801`. `CVAUTO_PROXY_TOKEN` overrides token loading in that process. Keep browser profiles and tokens private. Only one process can own each browser profile at a time.

## Muse application handoff

- CP1 locks the exact PDF version and ATS account policy. START creates a queued `muse_jobs` row, opens a fresh Side Chat, stores its reference before sending and attaches the verified PDF. The same report import checks application ID, nonce and uploaded PDF hash in both modes.
- CP2 records explicit approval of the current report hash and corrections. It does **not** dispatch. The separate `/muse/confirm-packet` request is the at-most-once CONFIRM boundary. In auto mode it uses the exact Side Chat from START. If a sent CONFIRM is ambiguous, mark `OUTCOME_UNKNOWN`; never resend it. `/muse/status-packet` is read-only reconciliation in the same chat.
- Browser calls never run inside SQLite transactions. During a Sentinel wait, the dispatcher records `awaiting_sentinel` and a timestamp. The operator decides in the browser; the dispatcher does not click Approve or Deny. Monitor the status in **Review application**, then review the imported report or receipt.

Validate the contract offline with `tests/test_browser_proxies.py`, then use only fictional data on a form you control for the attended pilot. See the original [M365 Copilot design](../m365-copilot-proxy.md), [Muse proxy design](../muse-proxy.md), and [CV_Auto design](../cv-auto-design.md) for background.
