# Account maintenance

`bridge_maintenance.py` uses the real account `Manager`; it never changes the selected account. The account server starts/stops maintenance with its own lifecycle. Importing the modules performs no synchronization. Changes in this module do not change the account snapshot schema or rewrite library/snapshot fields.

## Daily incremental updates and completion

Accounts default to `enabled: true`, `daily_time: "09:00"`, `health_enabled: false`. Times use the OS local clock. The persisted first-observed local date is ineligible for automatic work. Newly registered accounts get their own first date. Changing settings does not reset scheduling history. The service polls every 30 seconds and starts only `manager.start('sync', account, 'incremental')`, retaining the worker's add-only behavior. Missed dates are not replayed; backwards clock changes do not repeat a reserved date.

A live Manager thread, running/cancelling task, health job, or occupied operation lock defers launch. Before launch the local date is atomically reserved. After acceptance the account's `scheduled_run` persists the exact Manager task ID, date, previous reservation, prior worker run ID, and observation outcome. `tick()` observes that same task's terminal state before dispatching more work. A replaced/unavailable task outcome is never guessed to be success or grounds for retry. A crash between reservation and recording the accepted task can skip work but cannot cause duplicate requests.

Only explicit lock contention releases the reservation for another attempt. Current `Manager._run` catches `operation_lock` failures as `state: "failed"`, no code, and the exact message `已有登录、同步或切换任务，请等待完成或取消后重试`. Maintenance recognizes that exact message only when no code exists, or the explicit future codes `lock_busy`/`busy`. It does not substring-match remote errors. Synchronous start busy rejects are similarly limited to the known fixed messages. Network/login/build failures, cancellation and unknown failures consume the date; manual retry remains possible through the account API. No parent-owned Manager patch or atomic-start hook is required for the current implementation. The regression suite injects lock takeover in the actual Manager worker and asserts zero subprocess launches before lock acquisition.

## Automatic and manual sampled health

`health_enabled` controls **automatic checks only** and defaults to false. On eligible dates at/after `daily_time`, a bounded automatic check runs after that account's scheduled sync reaches a terminal outcome, or once due if daily sync is disabled/already attempted. It samples at most `AUTO_SAMPLES = 5` unique IDs. `last_health_date` is a separate persisted daily reservation; starting an automatic job consumes it, including failures/cancellation, so restart cannot repeat health traffic. Busy rejection before job acceptance does not consume it. Automatic checks also skip the first-observed day. The sync `enabled` setting does not override the separate automatic health switch.

An authenticated explicit `POST /maintenance/check` works while `health_enabled` is false. `DEFAULT_SAMPLES = MAX_SAMPLES = 20`. Omitted limit defaults to 20; accepted limits are JSON integers **1 through 20 inclusive**. Booleans, floats, strings, zero, negative values and values above 20 return 400; there is no clamping. Parent UI: `value="20" min="1" max="20" step="1"`, with matching 1–20 integer validation. Manual checks do not consume the automatic daily reservation.

IDs are taken only from the explicit account's favorites/likes, deduplicated, oldest/unseen evidence first. Samples are at least 2 seconds apart across jobs with no remote retry. Each resolver subprocess uses `Registry.env(account)` and a 25-second timeout. It calls `bridge_play.resolve` directly, bypassing playback recycling side effects. Manager and operation locks cover each sample. If Manager/external work takes over between samples the check defers.

`POST /maintenance/cancel` with `{ "account": "ID" }` returns 200 `{ "ok": true, "account": "ID", "health": {...} }`. Matching active work moves to `cancelling`, then `cancelled` after any in-flight resolver finishes (at most its timeout); completed in-flight evidence is retained. Idle/other-account cancellation is idempotent and does not cancel that other account. Each check has a separate Event; cancellation interrupts delays and prevents later samples, without stopping the scheduler, Manager sync, or subsequent checks. Server shutdown separately stops both scheduler and health work. Parent should expose a cancel button while the selected account's health state is `running`/`cancelling`, POST this endpoint, and poll `/maintenance/status?account=ID` to observe the final state.

Only explicit evidence is definitive: `status_self_see`, `private`, `aweme_private` mean private; `aweme_deleted`, `deleted` mean gone. Generic gone/missing media, login/network errors, timeout/rate limiting and exceptions remain unknown. Successful resolution means available. The separate `<account base>/douyin_data/maintenance-health.json` ledger stores only ID, classification and time. It never contains resolver URLs, cookies, raw responses or exception messages. Favorites, likes, snapshots, recycle entries and backups remain untouched. Malformed existing settings/ledgers/libraries are preserved and reported rather than reset. In-memory health status can disappear on restart; committed item evidence remains.

## Notifications and parent UI contract

Only a scheduled task's successful completion with a **positive** added count generates an event. The worker's new `account-sync.json` run must be complete, incremental, and differ from the run present at scheduling. Its `counts.favorites` and `counts.likes` are incremental additions and are summed; fetched/received totals are not additions. No notification is sent at launch, for zero additions, failure, cancellation, health results, or generic daily work.

Example event:

```json
{
  "id": "scheduled-sync:ACCOUNT:TASK_ID",
  "account": "ACCOUNT",
  "kind": "sync_complete",
  "date": "2026-11-24",
  "count": 5,
  "message": "同步完成，新增 5 项"
}
```

The stable ID derives from the actual Manager task ID, not polling time. Event and observed outcome commit atomically in the same settings write. Polling/restart cannot generate a second event for an observed run. Queue reads are non-destructive and account-filtered; at most 100 events are retained. Obsolete launch/health events from older settings files are not returned. Parent `operations-tools.js` should retain its localStorage dedup by event `id`, using `bridge.notifications.<account>` and never clear/ack the server queue on read. The supplied fixed `message` can be shown as a balloon only for these positive events. Health errors/results stay in status/log views.

## Progress and PNG fallback

Authenticated `GET /progress?account=ID` returns:

```json
{
  "ok": true,
  "account": "ID",
  "task": {"kind": "sync", "mode": "incremental", "state": "running"},
  "progress": {
    "state": "running",
    "stage": "favorites",
    "message": "同步收藏",
    "count": 17,
    "elapsed_seconds": 65.2
  },
  "maintenance": {"ok": true, "accounts": {}, "health": {"state": "idle"}, "error": null}
}
```

`maintenance` remains an additive compatibility field. Existing account status/snapshot fields are preserved. Only the requested account is read; another account's live task is represented as idle. Manager lifecycle overrides file state, especially running/cancelling/cancelled/failed, so `clear()` cannot falsely report a running sync as complete. Sources in priority order are current `task.progress`, account-local `progress.json` (the parent's parallel PNG/JSON writer), and `account-sync.json`. Worker fields `kind`, `received`, `count`, and `counts.favorites/likes` are normalized; `pages` is not misrepresented as an item count. Structured JSON timestamps or worker file mtime must be within 120 seconds (5 seconds future clock tolerance); inline task progress with no timestamp is usable only while the matching task is live. Current elapsed time derives from a valid `started_at` while running; otherwise a valid elapsed value or zero is returned.

Stages/labels are fixed, never copied from raw messages:

| JSON stage | Fixed message |
| --- | --- |
| `session` (numeric 1, verify/login) | 验证登录状态 |
| `favorites` (2, fav) | 同步收藏 |
| `likes` (3, like) | 同步喜欢 |
| `rebuild` (4, build) | 补封面与生成页面 |
| `error` (5) | 同步出错，请查看更新日志 |
| `limited` (6) | 限流等待恢复 |
| `complete` (0) | 同步完成 |

Lifecycle labels override the stage message for cancelling/cancelled/failed/complete. Aliases `done/completed/success`, `error`, `canceled`, `stopping`, `pending/starting` normalize to complete, failed, cancelled, cancelling, running. Optional `progress.error` is restricted to `lock_busy`, `busy`, `cancelled`, `session_expired`, `incomplete`, `interrupted`, `failed`, `page_failed`, `sync_start_failed`. Raw task/error/message/URL/credential values are never forwarded.

Absent, malformed, stale, cross-account or unrecognized stage data returns **`"progress": {}`**. Parent must leave PNG fallback active in that case. In `operations-tools.js::paint`, guard **before** merging task state or setting `structuredAt`:

```javascript
if (!result || result.ok === false || !result.progress ||
    !Object.keys(result.progress).length) return;
const state = Object.assign({}, result.task || {}, result.progress);
```

Without that guard an idle/running task alone refreshes `structuredAt` and can suppress PNG despite an empty structured channel. This change, sample input bounds, and the health cancel button belong to the parent frontend; maintenance does not edit those files.

## HTTP routing and persistence

`dispatch(manager, method, path, payload=None)` returns `(JSON, status)` or None for unrelated routes. Account server enforces existing Host/Origin and `X-Bridge-Token` checks before dispatch, including cancellation. No new unauthenticated endpoint is introduced.

| Method | Path | Input | Response |
| --- | --- | --- | --- |
| GET | `/maintenance/settings?account=ID` | Required registered account | Settings, first_seen_date, last_run_date and last_health_date (internal scheduled_run is omitted) |
| POST | `/maintenance/settings` | `{account, enabled?, daily_time?, health_enabled?}` | Persisted settings |
| POST | `/maintenance/check` | `{account, limit?}` | 202 asynchronous `{ok,state,account,checked,total}` |
| POST | `/maintenance/cancel` | `{account}` | 200 account and health state, idempotent |
| GET | `/maintenance/status?account=ID` | Optional account filter | Settings and health state; omitted filter returns known accounts |
| GET | `/maintenance/notifications?account=ID` | Optional account filter | `{ok,notifications:[...]}`, oldest first, non-destructive |
| GET | `/progress?account=ID` | Required registered account | Normalized task/progress and additive maintenance status |

Invalid inputs return 400, unsupported maintenance methods 405, busy work 409, storage failures 503. GETs never initiate sync or health; settings/progress may persist first-seen defaults. Settings/reservations/notifications live in `<home>/.bridge-maintenance.json`, written with the existing atomic JSON helper and in-process lock. Independently embedding multiple services for one home is unsupported. Optional library/playback dispatch modules are called after authorization when installed; absence is tolerated, internal import failures are not masked.

## Offline verification

```text
venv/Scripts/python.exe -B -m unittest test_maintenance test_maintenance_integration -q
```

Tests use temporary registries/data, fake clocks/resolvers, actual Manager workers running offline fixture scripts, and authenticated loopback HTTP on ephemeral ports. Coverage includes real Manager lock takeover before Popen, contention retry vs network failure, persisted completion IDs/events, daily auto-health dedup, manual checks with auto off, scoped cancellation and fresh Events, dual PNG/JSON writer output, nested worker progress, alias states, stale fallback, secret filtering, and unchanged source library bytes. No real network sync, resolver requests or user data mutation is performed.

Verified on November 23, 2026:

```text
venv/Scripts/python.exe -B -m unittest test_maintenance test_maintenance_integration test_accounts test_account_feedback test_account_outcomes test_incremental_sync -q
Ran 119 tests in 19.404s — OK
```

The run emitted existing HTTPError cleanup ResourceWarnings (401/409) from neighboring account tests, with no failing assertions. Changed Python files passed AST syntax parsing. The integration script is registered in `run_tests.py` optional tests; `--offline --only test_maintenance_integration.py --list` selects it without launching services. Frontend/native UI and real remote sync were not exercised in this maintenance-owned change.

Validation corrections: the first takeover fixture held the reentrant operation lock on the scheduler thread, so its probe correctly reentered instead of reporting contention. The corrected holder uses a separate thread and waits for confirmed acquisition before releasing the worker gate. The first offline retry fixture assumed a nonexistent `BRIDGE_DATA` variable; it now uses the actual `BRIDGE_HOME`/`BRIDGE_ACCOUNT_ID` environment. Both corrections were followed by the successful actual-Manager test and the full offline regression command above. Environment note: this host lacks both `rg` and its dependent Grep tool; subsequent inspection used Read/grep. A herdr start timed out and a follow-up chat inspection confirmed no running agent; implementation and test evidence came from this session, not a delegation receipt.
