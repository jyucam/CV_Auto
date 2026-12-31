# Set up the browser bridges on a personal Windows PC

Start with mock CV review and **manual Muse**. Browser mode is optional and depends on what your accounts actually show. A valid selector file is not proof that today's website, account, or workflow is safe. Test with fictional data before using either bridge on a real application.

## 1. Pre-flight: decide whether to use the web bridges

1. Run `dsregcmd /status` in PowerShell. On an unmanaged personal PC, **AzureAdJoined**, **EnterpriseJoined**, and **DomainJoined** should say `NO`. Check **WorkplaceJoined** and **Settings → Accounts → Access work or school** too; if the device or session is managed or you aren't sure, stop and use the alternatives below. If the browser URL ends in `.mcas.ms` or Copilot shows a work/school identity, stop. Do not work around the policy.
2. Use isolated, non-primary **personal** accounts, not accounts or browser profiles you already use for email, work, or school. In Muse, turn off AI training and the **Interests Connector**. In Copilot, turn off **Memory**, personalization/training where available, and connected personal data (mail, files, or other sources). Setting names may vary. If you cannot verify they're off, keep using manual or official/local review.
3. Consumer web terms, account limits, and UI can change. Check the applicable terms before proceeding; this bridge is not an official API, isn't endorsed by the providers, and may stop working. Don't circumvent rate limits, account checks or application-site policies. Never export HARs, browser state or cookies/tokens. Sign-in, MFA, passkeys and CAPTCHAs always require you; the bridge does not type credentials or interact with those challenges.

**One-minute alternative for CV review:** In **Settings & Import**, choose `mock` for offline review, `openai` with `https://api.openai.com/v1` and a supported model such as `gpt-4.1-mini`, or `azure-openai` with `https://RESOURCE.openai.azure.com/openai/v1` and your deployment name. Set `OPENAI_API_KEY` or `AZURE_OPENAI_API_KEY` privately in the terminal that starts CV_Auto; never put the key in the UI. For local review, start [Ollama](https://ollama.com/), run `ollama pull llama3.1`, then select `ollama`, `http://127.0.0.1:11434/v1`, and `llama3.1`. Save and try a fictional CV. None of these needs a browser bridge; Muse can stay manual.

## 2. Install into the repository venv

From the repo root (run the venv creation only if `.venv` doesn't already exist):

```powershell
# Skip creating .venv if it already exists. If `py` is not recognised, use `python` or your Python 3.12 path:
py -3.12 -m venv .venv
# Fallback if `py` is not recognised:
# python -m venv .venv
# & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv

.\.venv\Scripts\python.exe -m pip install -e '.[test,browser]'
```

Use installed **Microsoft Edge** (default) or **Google Chrome** for Copilot, and **Google Chrome** for Muse. Do **not** run `playwright install`. The launcher uses separate, headed profiles under `%LOCALAPPDATA%\CV_Auto\profiles\`, with Playwright's private pipe, not a TCP debugging port. Never point `-Profile` (CLI `--profile`) at your everyday browser profile or reuse a profile across bridges or channels. To exercise the proxy contract with no account, use `.\scripts\start-proxies.ps1 -Copilot -Mock` or `.\scripts\start-proxies.ps1 -Muse -Mock`.

## 3. Personal M365 Copilot CV review (`:8802`)

1. Copy the template, check that `origin` is the HTTPS origin you intend to visit (no path), then open the dedicated Edge profile:

   ```powershell
   Copy-Item .\m365_proxy\selectors.example.toml .\m365_proxy\selectors.toml
   .\scripts\start-proxies.ps1 -Copilot -Login
   ```

   Sign in yourself. Finish any legitimate checkpoints, confirm this is the personal account, and turn off the features from pre-flight. Leave the terminal waiting while you inspect the browser. Do not use this browser for unrelated accounts.
2. With fictional data, open **DevTools → Elements** (`F12`, then the element picker). Inspect New Chat, the editable composer itself, Send, Stop while generating, and the outer element of each assistant reply. Prefer a stable accessible label or `data-testid` over a long generated CSS path. For example, if DevTools shows `data-testid="composer"`, write `composer = '[data-testid="composer"]'` in `[chat]` and verify it matches exactly one visible input. Verify Send matches one control even when disabled. Optional `new_chat` may be blank only if navigating to `origin` always starts a fresh chat. Set `[identity]` to actual selectors for sign-in, account checkpoint, work/school identity and connected-data indicators. Set `personal_identity` to a positive visible indicator of your isolated personal account; if you can't verify one, don't enable the bridge. Do not set safety selectors to placeholders that never match.
3. Start with DOM extraction. Optionally inspect one **Network → Fetch/XHR or WS** turn to identify an exact same-origin **turn endpoint path** and completion field. Configure `[transport]` only for that path and the text/complete fields; `snapshot_mode` means whole accumulated text per frame, otherwise frames are deltas. Never capture auth/profile traffic or save a HAR. For cross-origin streams use DOM extraction. Verify that the final reply is distinct from old messages, and test refusal and throttle indicators with synthetic data. If the UI navigates unexpectedly after Send or you cannot identify a reliable end state, stop and use an alternative.
4. **Memory canary:** In one chat, ask Copilot to remember a fictional word such as `CANARY-PLUM-734`. Start a fresh chat and ask what word you asked it to remember **without including the word**. Stop if it recalls it or if connected content shows up. Ensure Memory is off, clear the fictional conversations using the UI, return to the configured origin and press Enter in the login terminal.
5. Run the probe, then start the live server. Conditional selectors such as Stop or a login wall may have no match on the idle screen; verify them manually when the state is present. Stop if a required idle control or a safety check fails.

   ```powershell
   .\scripts\start-proxies.ps1 -Copilot -Probe
   .\scripts\start-proxies.ps1 -Copilot
   # In another terminal:
   Invoke-RestMethod http://127.0.0.1:8802/health
   ```

   In CV_Auto **Settings & Import**, choose `copilot-web`, `http://127.0.0.1:8802/v1`, `copilot-consumer-web`. Run a strict-redaction review on a fictional CV first. CV_Auto reads the loopback bearer token on the server side. Keep the backend's default pacing; don't batch turns to work around upstream limits.

### Use Chrome for Copilot

With the Copilot selector pack in place, use the same channel for sign-in, probe, and serve:

```powershell
.\scripts\start-proxies.ps1 -Copilot -Channel chrome -Login
.\scripts\start-proxies.ps1 -Copilot -Channel chrome -Probe
.\scripts\start-proxies.ps1 -Copilot -Channel chrome
```

Chrome uses the isolated `copilot-personal-chrome` profile, not Edge's `copilot-personal` or Muse's `muse`. Sign in separately, repeat the personal-account, disabled-feature, and fictional-data checks above, and confirm the probe passes before serving. Alternatively, set `$env:CVAUTO_M365_CHANNEL = 'chrome'` in each Copilot terminal and omit `-Channel chrome`. If you specify a dedicated `-Profile`, pass that same path for all three commands.

## 4. Muse Side Chat for applications (inside CV_Auto)

**Start in manual mode.** Approve the one-page PDF at CP1. Generate START in **Review application**, paste it into a dedicated Side Chat and attach **Download Exact PDF**. Paste back the report, verify the hash and fields, then approve CP2. CONFIRM is a separate action; send it once in the **same** Side Chat and import the receipt. If the outcome is unclear, use read-only STATUS. This workflow requires neither Playwright nor the Muse text proxy.

To pilot auto mode on a test form you control, using only a fictional CV:

1. Copy the template and open the dedicated Chrome profile. Set `origin` to the actual Muse HTTPS origin if it differs from the example.

   ```powershell
   Copy-Item .\muse_proxy\selectors.example.toml .\muse_proxy\selectors.toml
   .\scripts\start-proxies.ps1 -Muse -Login
   ```

2. In DevTools, capture **New Side Chat**, and the active Side Chat's composer, Send, Working, reply bubbles, and Delete. Do not reuse Main Chat controls; scope these selectors under the Side Chat container. Opening a fresh Side Chat must give it a stable, distinct same-origin URL path **before** you send anything. Paste that URL back into the address bar to check that it opens the exact same chat; don't proceed if the reference lives only in UI state or includes query strings/fragments. Capture `attach_pdf` from the actual `<input type="file">`, not the visible upload button. A hidden file input is fine. If markdown is rendered, set optional `report_block` relative to an assistant bubble (e.g. `pre code.language-cvauto-report`); don't point it at ordinary code blocks. Capture the Sentinel card while it's visible, and the sign-in/checkpoint indicators. `sentinel_deny` is optional, used only by the standalone text proxy, and must be an accessible button named **Deny** inside that card. Never capture an Approve selector for this tool.
3. Close login by pressing Enter, then run `.\scripts\start-proxies.ps1 -Muse -Probe`. This opens an empty Side Chat, tests the idle controls and checks for a file input. Verify conditional selectors by hand. Close the empty pilot chat in Muse when finished.
4. **PDF/Sentinel dry run:** With a fictional application and empty test form, compare the local SHA-256 with `sha256sum` on the **actual file being uploaded** by Muse. The report must say `uploaded_ok: true` and include the same hash. Do not use a hash copied from the START packet as proof.

   ```powershell
   Get-FileHash -Algorithm SHA256 .\path\to\fictional-cv.pdf
   ```

   In Muse's test environment, use `sha256sum -- /path/to/uploaded-fictional-cv.pdf`. Verify that START stops *before* Submit, the report returns a `cvauto-report` block, and nothing is saved to Muse memory. Trigger a harmless Sentinel request in the test environment and verify the card selector only matches the real approval card. Deny one request by hand and verify the task doesn't proceed. Do not pilot against a live ATS.
5. Restart CV_Auto so it loads the pack. In **Settings & Import** set Muse mode to `auto`; health should show `ready` (pack loaded). Run the fictional application through **Start in Muse Side Chat**. When CV_Auto says it's waiting for Sentinel, inspect the request and choose in the **Muse browser**. Review the imported CP2 audit. CP2 only records approval; **Send CONFIRM_SUBMIT.v1 to Muse** is the separate, explicit dispatch. Verify both the normal receipt flow and your read-only reconciliation procedure before using auto mode with real data. Switch back to `manual` whenever idle; finish or stop the active handoff first. Use the original Side Chat and never paste a CONFIRM that has already been issued or sent.

The standalone Muse **text** proxy is optional (`.\scripts\start-proxies.ps1 -Muse`, `http://127.0.0.1:8801/v1`, `muse-web`). It denies a text-only turn that triggers Sentinel, attempts to delete its Side Chat, and returns `policy_blocked`. Never use it for PDF or ATS packets. Do not run it with the default `muse` profile at the same time as the dispatcher/login/probe; one process owns a profile. If you need both, use a **separate dedicated profile/account** for the text proxy via `python -m muse_proxy.cli serve --profile <path>` (use the venv Python), and sign in with that profile explicitly.

## 5. Daily runbook

1. Close `-Login` and `-Probe` windows before serving. In terminal 1, run `.\scripts\start-proxies.ps1 -Copilot` if you use Copilot review; confirm `READY` in `/health`. In a separate terminal only if needed, start the Muse **text** proxy (skip it for Muse application dispatch).
2. In the app terminal, run `.\scripts\start.ps1` for your workspace (`-Demo` for separate fictional data). Use **Settings & Import** to select the tested providers. Auto Muse opens its dedicated Chrome window on dispatch; keep it available for Sentinel and human checkpoints. To stop, let any pending handoff finish, then stop CV_Auto and each proxy with Ctrl+C. Don't start another instance on the same port or profile.
3. **`AUTH_REQUIRED` / `ACCOUNT_CHECKPOINT`:** Stop the process that owns that profile, use the matching `-Login`, and resolve the checkpoint manually. Run `-Probe` before restarting. If it keeps happening, fall back to manual/official/local and avoid repeated automated calls.
4. **`OUTCOME_UNKNOWN`:** A browser disconnect or timeout after clicking Send can leave the action in flight. For an application, inspect the original Side Chat/ATS and run **read-only `STATUS.v1`**. If the bridge stopped before sending but had already issued the packet, check the original Side Chat before marking the outcome unknown for reconciliation; never issue another CONFIRM for that attempt. Deny any STATUS request to change fields or submit. Do not resend CONFIRM and do not approve a pending Sentinel card if you can't establish what it would do. For a text proxy, inspect the existing chat; only restart the paused bridge once you know what happened.
5. **Selector drift or `setup_required`:** Stop, update the local TOML using DevTools and fictional data, probe, then restart. `-Selectors <path>` overrides the pack for one CLI invocation. For the app's auto dispatcher set `$env:CVAUTO_MUSE_SELECTORS` in the app terminal before starting; `CVAUTO_M365_SELECTORS` is the corresponding Copilot override. Never route around `.mcas.ms`, a work identity, a connected-data warning, or an unexpected origin.
6. Keep `%LOCALAPPDATA%\CV_Auto\` private. Its `cvauto`, `copilot-proxy`, and `muse-proxy` token files and the `profiles` directory are local secrets. Verify only your Windows user (and normal system administrators) can access the profiles, and don't sync or share them. Do not share unlock links, paste tokens in logs, or commit selector packs, CVs, reports or receipts.
