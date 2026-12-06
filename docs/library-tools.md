# Progressive library tools

Owned files: `assets/frontend/library-tools.js`, `assets/frontend/library-tools.css`, `test_library_tools_ui.py`, and this document. No base assets, template, account registry, generated page, browser profile, ledgers, or shared test reports need editing.

## Integration

Inline the CSS after `bridge.css` and JavaScript after `bridge.js`, **inside the same classic script**. The module intentionally uses the base lexical globals (`DATA`, `BATCHES`, `ST`, `viewKey`, `durationMatches`, `visible`, `hitAll`, `render`, and the search scheduler). A separate module script cannot access them. Installation is idempotent, checks for the grid/search controls, and adds a closed “库工具” disclosure immediately above the existing grid. Existing controls are never moved or replaced. No manager requests run on installation.

The current parent asset loader may already include these filenames. The UI test independently composes the real base template, accounts script, bridge script and this module, so a passing test does not depend on the parent having integrated them.

## Behavior

- The existing search field accepts whitespace-separated AND words, normalized with NFKC and case folding. Words can match different fields: description/title, author, and author UID. Author filtering has its own AND words. Duration and named-batch filters intersect with the search. Empty search retains the existing batch browser. A nonempty filter searches all batches in the current category. The new duration selector shares the existing per-tab duration state with the base duration menu.
- Duration uses the base `duration_ms` semantics and exact range boundaries. Image collections, live photos, missing or invalid durations count as unknown. There is no seconds/milliseconds guessing.
- The added filter pass is cached by source array identity, normalized query tokens, category, and filters, including normalized author tokens. The parent's `tokens(q)` / `tokens(el('author').value)` cache signature normalization is preserved. Batch membership uses a Set. Local rendering uses the base pointer-safe scheduler and card reconciliation. IME provisional input neither commits filters nor sends an indexed query. Search input focus is retained.
- “索引搜索” is opt-in. It searches the account library rather than the current category; the UI explicitly states that difference. Requests are debounced by 220 ms, abort previous fetches, and independently reject stale replies using a monotonically increasing sequence. Each service call has a 20-second deadline, including service readiness. Single-account failure falls back to the embedded current-category library. An all-account failure stays visibly unavailable rather than labeling current-account data as merged results.
- Selection is explicit. Enter selection mode or choose “选择可见”; click or Ctrl/Command-click toggles a row and Shift-click adds the visible anchor range. Checkboxes support Space and Enter. Selection count includes rows retained across filter/page changes. “选择可见” adds only displayed rows, never undisplayed indexed results. Clear resets both the selection and range anchor. Switching category/account scope clears selection. Outside selection mode, existing play and author controls retain their behavior.
- The three bulk actions require a native confirmation stating that only the local library changes. Requests are bound to the page account, reject mixed-account selections, require `managerToken`, and carry `confirm:true`. After an acknowledged mutation, the UI submits exactly one local-only `/accounts/rebuild` with `{id:account}`. It captures the returned task ID, requires the page account and `kind:'rebuild'`, then observes `/accounts` every 500 ms for that exact task. Only `complete` permits native `{bridgeAccounts:'reload'}` or browser `location.reload()`, so the newly generated HTML supplies current embedded `DATA`, `IDX`, and `BATCHES`. It never dispatches remote sync or pretends a plain refresh before generation would load the ledger. While awaiting regeneration the existing display remains visible and the status explicitly says it is awaiting the local rebuild. A replaced/wrong-account task, failed/cancelled task, transport failure, or 120-second observation deadline stops the flow, retains selection, and explains whether the ledger save was acknowledged. There is no automatic mutation or rebuild retry. Each individual service request retains its 20-second deadline; the final observation can extend the overall wait by that request deadline. Selection clears only after verified rebuild completion and reload dispatch.
- CSV, Markdown and standalone HTML export use manager-returned content and metadata, then create a Blob download. Object URLs are revoked after dispatch; no data is uploaded elsewhere. The backend owns CSV formula escaping, Markdown escaping, and escaped, self-contained HTML generation. The frontend does not execute returned HTML or insert it into the page. It strips directory components from the download filename.
- Merged results always show source account name and ID, use `(account,id)` selection keys, and require an explicit account on every row. They cannot invoke library bulk writes, maintenance writes, or hidden-grid O/X shortcuts. These guards exist in handlers as well as disabled controls. Account-specific playback cannot be safely isolated through the current frontend player interface, so indexed/merged rows offer only an external source link; HTTP(S) URLs are allowed and other schemes are rejected. Name collisions remain distinguishable through IDs.
- Export sends exact `selections:[{account,id}]` only, matching the API's mutually exclusive input contract. Selecting only account A's row never includes account B's row merely because they share an ID; selecting both keeps both provenance pairs. Merged requests carry `account:'all'`; single-account requests still carry explicit provenance.
- Rule statistics load on disclosure/refresh and allowlist the flattened contract. Each rule shows its label, account name/ID, Chinese `命中` and `独占` counts; account summaries show matched and overlapping item counts; overlap pairs show both rule labels and `重叠` counts. Arbitrary keys, nested objects, raw rule IDs, and JSON dumps are not rendered. Current-account indexed responses that explicitly identify another account are discarded.
- Maintenance settings/status load on disclosure or explicit refresh, always with `?account=<page account>`. All-account view displays `全部账号视图只读`, disables writes including cancellation, and sends **no maintenance GET or POST**. Flat settings are supported alongside the older `settings` wrapper. Status and action results accept top-level `health:{state,account,checked,total}`; earlier flat health responses remain supported. State names are mapped to Chinese labels, checked/total are shown as item counts, and error presence becomes a readable service warning without rendering internal fields. Explicit wrong-account settings, health, or action responses are rejected. Stale settings/status replies cannot overwrite a newer action result.
- Saving the schedule, starting a manual sample, and cancelling are explicit account-bound POSTs. Manual checks work when automatic health checks are off. The conservative client default is **5**, accepting integers **1–10**, regardless of a newer server permitting a larger sample. Cancellation sends `/maintenance/cancel {account}` and displays the returned health state/counts. Merely opening a disclosure never starts checks or sync. Status remains an on-demand snapshot; parent owns shared notification/progress polling.

## Manager protocol

All calls follow `accounts.js`: `window.BRIDGE_ACCOUNT.managerPort || 9022`, loopback host `127.0.0.1`, `X-Bridge-Token: managerToken`, and JSON content type for POSTs. Page account is `config.id || 'legacy'`, never a manager's currently selected task account. When present, `bridgeServicesReady()` is awaited. Missing authentication retains offline features and yields a readable service error without sending a request.

| Endpoint | Method and payload |
| --- | --- |
| `/library/search` | POST `{account:'legacy'\|id\|'all',q,author,duration,batch,offset,limit:100}` → `{ok,items:[{id,account,account_name,...}],total,backend}` |
| `/library/bulk` | POST `{account,action:'recycle'\|'exclude'\|'restore',ids,confirm:true}` |
| `/library/export` | POST `{account,selections:[{account,id}],format:'csv'\|'markdown'\|'html'}` → `{ok,content,filename,mime}` |
| `/library/rules?account=...` | GET → `{ok,rules,...}` |
| `/maintenance/settings?account=...` | GET → settings either at top level or in `settings` |
| `/maintenance/settings` | POST `{account,enabled,daily_time:'HH:MM',health_enabled}` |
| `/maintenance/check` | POST `{account,limit}` |
| `/maintenance/cancel` | POST `{account}` → `{ok,account,health:{state,account,checked,total}}` |
| `/maintenance/status?account=...` | GET → `{ok,health:{state,account,checked,total},error,...}` |
| `/accounts/rebuild` | POST `{id:account}` → `{ok,task:{id,account,kind:'rebuild',state}}` |
| `/accounts` | GET → `{ok,task,...}`; task ID/account/kind are verified, global active account is ignored |

The integration now follows `bridge_library_api.py`, `bridge_accounts.py`, and `bridge_maintenance.py`; backend agents own those files and `docs/library-api.md` / `docs/maintenance.md`. The manager independently authorizes scopes and IDs. Timeout or transport failure cannot prove whether a mutation completed: the UI preserves selection, does not retry automatically, and distinguishes an acknowledged save from an uncertain mutation. Tests use mocked new endpoint responses with the real frontend; parent owns actual-server source-export/rule/bulk end-to-end verification.

## Verification

Run from the repository root:

```text
node --check assets/frontend/library-tools.js
venv/Scripts/python.exe -B test_library_tools_ui.py
```

Tests use actual Edge/Playwright interactions and the actual base assets, with every HTTP request fulfilled or aborted. The manager boundary is synthetic; no live server is contacted. Downloads use Playwright's temporary files. All contexts collect and fail on `pageerror`. The suite exercises local AND/author/duration/batch filtering, IME via Chromium composition, keyboard selection, Ctrl/Shift selection and counts, select-visible/clear, confirmation cancellation and acceptance for all three actions, authenticated payloads, actual Blob downloads in all formats, source labels and duplicate IDs, unsafe link rejection, handler-level read-only guards, delayed responses even when transport ignores abort, offline fallback, missing auth, error selection retention, maintenance validation, and responsive overflow. Playback regression uses in-memory decoded video with the actual base player path and verifies Space after changing works.

Validation on 2026-11-23 after integration fixes:

- `node --check assets/frontend/library-tools.js`: passed.
- `venv/Scripts/python.exe -B test_library_tools_ui.py`: **19/19 passed in 51.714 seconds**, zero browser `pageerror` events, exit 0. Includes both duplicate-ID merged export selections, native reload dispatch for all three bulk actions, actual browser reload with regenerated embedded data, task account/ID mismatch, rebuild failure and busy rejection, bounded observation timeout with no automatic retry, missing-token refusal, scoped maintenance reads, default sample with automatic checks off, cancellation payload, invalid limits, all-account zero-maintenance-call guards, Chinese allowlisted rule/health text, existing playback/IME/pagination/focus tests, both grayscale themes, and 390px overflow.
- `venv/Scripts/python.exe -B -m unittest test_frontend_optimizations.FrontendOptimizationTests.test_continuous_input_coalesces_and_preserves_navigation_nodes -v`: **1/1 passed in 11.945 seconds**, exit 0. The first combined verification exposed the module clearing `aria-busy` before its deferred render; restoring the flag before scheduling fixed the failure while preserving the parent's normalized token signature. This existing test automatically writes its standard `_runs/frontend-optimizations.json` evidence; no test-report source was edited.

These are synthetic Edge/frontend results, not an assertion that actual-server or native desktop end-to-end checks passed. Parent researcher owns actual-server source export/rules/bulk verification; shared notification/progress implementation remains with the parent.

Native WebView2/desktop delivery, production backend routes, real-account maintenance, actual scheduled execution, and the backend's export sanitization/self-containment require parent integration validation. This task performs no real data writes or real network requests.

## Guidance and review notes

Read `AGENTS.md`, `索引录.md`, and BR-0011/0031/0033/0035 before implementation: preserve both Space key phases, existing mounted controls, named/additive styles, and scoped grayscale CSS. New controls use native inputs, labels, disclosure widgets, visible focus, status regions, wrapping rows, and inherited theme colors.

Shared mistake/index files are outside the authorized four-file boundary and were not edited. Parent follow-up: BR-0001 recurred during initial discovery (`rg` is absent, including the Grep tool; subsequent searches used grep). During the original implementation an initial Playwright selector matched both play buttons on a card and was narrowed; the playback test also moved to an in-memory recorded video through the resolver seam to avoid racing base player setup. Integration verification caught a separate module bug: `changed()` cancelled the base scheduled render and reset `aria-busy` without restoring it, allowing readiness observers to consume the previous grid. Fixed locally by setting busy before scheduling; exact navigation regression passed afterward. Parent should record the search readiness issue under the shared mistake mechanism without concurrent edits from this task. `library-tools.css` needed no changes; all source edits stayed within the owned JS, test, and document.
