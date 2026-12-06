# Local library API

`bridge_library_api.dispatch(manager, method, path, payload=None)` returns `(dict, status)` for the four routes below, or `None` for an unowned route. This module does not start a server, alter frontend code, launch a worker, rebuild a page, or contact Douyin. Parent integration owns routing and authorization.

## Integration

Call `dispatch` only **after the manager server's existing local-origin and token checks**. Pass the actual `bridge_accounts.Manager`; its `registry`, `lock`, `task`, and `workers` are used directly. Pass a decoded JSON object for POST, or put GET parameters in the URL. Send the returned object/status through the existing JSON response helper. An explicit account is mandatory; `registry.active` is never a request default. Do not construct an index or run a search at server startup: importing the API does no indexing.

```python
from bridge_library_api import dispatch

# Inside the parent's already-authorized handler:
response = dispatch(manager, method, path, payload)
if response is not None:
    value, status = response
    # Parent handler sends value/status with its normal JSON helper.
```

Accounts are `legacy`, a registered 32-character lowercase hex ID, or `all`. Unknown accounts return 404. Account registry paths and source files cannot redirect through symbolic links/junctions. No identity, cookies, templates, filesystem paths, or manager token is returned in result items.

## Search

GET or POST `/library/search`:

```json
{"account":"legacy","q":"春日 小王","author":"","duration":"all","batch":"","offset":0,"limit":100}
```

Response:

```json
{"ok":true,"items":[{"id":"123","account":"legacy","account_name":"Old account","desc":"春日","author":"小王","author_uid":"456","duration_ms":60000,"publish":"","seq":0,"window":"?","batch":"时间未知","batches":["时间未知"],"sources":["fav"],"recycled":false,"excluded":[],"url":"https://www.douyin.com/video/123"}],"total":1,"backend":"fts5-trigram"}
```

Whitespace separates literal words. All words must occur in the description or author, case-insensitively using Python Unicode case folding. Words may match different fields. Quotes, `%`, `_`, and FTS operators are literal input. The `author` filter is a case-insensitive name substring OR exact author UID. It combines with all other filters using AND.

Duration values mirror the existing frontend and use exact milliseconds:

| Value | Range |
| --- | --- |
| `all` | Any duration |
| `short` | Positive and less than 60,000 ms |
| `medium` | 60,000 inclusive to 300,000 exclusive |
| `long` | 300,000 inclusive to 900,000 exclusive |
| `longest` | At least 900,000 ms |
| `unknown` | Missing, invalid, nonpositive or non-video metadata |

Unknown duration never falls into a short-video range. `dur` seconds are not treated as duration evidence. Images, albums and live items count as unknown even when a numeric duration exists.

Search responses include top-level `batches`, the sorted union of actual indexed batch names across the requested accounts, independent of the current page/filter. Use this list for indexed-mode batch options rather than generated-page labels. `batch` matches an exact member of each item's `batches`. The shadow index derives favorite/like batches from collect/like windows using current default caps 80/200 and at most four even subdivisions per quarter, excluding recycled IDs from those pools. It does not parse generated HTML or reproduce custom generator CLI caps/category or recycle batch navigation. Duplicate favorite/like IDs within an account become one item with both `sources` and all favorite/like batch labels. Source descriptions are retained in full for search/export, whereas generated cards may truncate them.

`offset` is 0–10,000,000; `limit` is 1–1,000. Ordering is `(account ID, item ID)` ascending, with exact total before pagination. Merged results retain separate rows for the same video ID in different accounts, including provenance. Merged reads write only disposable per-account index files, never source JSON or account selection. Multiple accounts are read independently, not from a globally synchronized snapshot.

## Shadow index

Each account owns `douyin_data/.library-index.sqlite3`; deleting this file simply causes a rebuild on the next request. The index never substitutes for source JSON. It indexes only `favorites.json`, `likes.json`, `recycle.json`, and `exclude.json`. Construction is lazy, with file modification/creation nanoseconds and size as freshness hints. A change during source normalization returns 409 for retry. Deliberate same-size rewrites restoring all filesystem timestamps are outside this freshness contract.

SQLite FTS5 with the trigram tokenizer is attempted at build time. A missing FTS module/tokenizer falls back to ordinary SQLite scans; tests also exercise `LibraryIndex(base, use_fts=False)`. Words at least three characters use bound, quoted FTS candidate queries; one/two-character Chinese uses literal `instr` scans, combined with longer-word candidates when present. All candidates are checked again against case-folded text for identical AND semantics. `backend` reports `fts5-trigram`, `scan`, or the backend plus `+short-unicode-scan`; merged responses join distinct backend names.

Rebuild publication is one SQLite transaction. Each result's count and page share a read transaction. Connections are explicitly closed, including on failure, for Windows file lifetime correctness. In-process rebuilds and ledger changes are serialized. Malformed JSON fails closed; the existing published index and source bytes are preserved. A corrupted SQLite file returns a storage error; remove only the disposable database to rebuild it.

## Confirmed local batch actions

POST `/library/bulk`:

```json
{"account":"legacy","action":"recycle","ids":["123","456"],"confirm":true}
```

`confirm` must be JSON boolean `true`; every ID must exist in that explicit account. There are 1–10,000 ID strings per call; duplicates are collapsed. `all` is always rejected with `merged_read_only` (409). No remote deletion, unlike, unfavorite, browser operation, or worker/page launch occurs. The only HTTP request is the local worker capability ping when a worker is present.

| Action | Existing local schema changed |
| --- | --- |
| `recycle` | `recycle.json`: `{id: {at, ts, reason, msg, src}}`; new entries use `reason: manual`, `src: library`. Existing entries and their first timestamp remain intact. |
| `exclude` | `exclude.json`: `{hot: {id: {at, author, desc}}}`; excludes from the existing default `hot` category only. Other tabs and entries remain intact. |
| `restore` | Removes selected IDs from recycling and every category exclusion book. Does not change favorites or likes. |

Response includes `ok`, `account`, `action`, actual distinct `changed` item count, `local_only:true`, and `rebuild_required`. Idempotent calls report zero and avoid ledger writes. Successful changes invalidate the next shadow search through source freshness. Parent integration decides when to rebuild the generated page.

The entire read/modify/replace runs under the actual `manager.lock`, the library RLock, existing cross-process `bridge_accounts.operation_lock(registry.home)`, and shared `bridge_ledger.lock_for(recycle_path)`. Both ledger paths in the same account use one permanent `.bridge-ledger.lock` sidecar, a thread RLock, and Windows `msvcrt` / POSIX `flock`. Nested same-thread calls are reentrant. `bridge_exclude.add/remove` use this shared lock; the parent must wrap playback recycle read/modify/write with it too. Writes retain atomic JSON replacement.

A running worker or occupied playback port is normal. Such workers must answer loopback `/ping` with matching `account`, `home`, and `features:["account-ledger-lock-v1"]`. Missing/mismatched capabilities return `worker_restart_required` (409): restart the old manager and playback workers. Advertise the feature only after all worker ledger writers cooperate. Actual running/cancelling tasks for the selected account still return `task_busy`; external account-operation locks still reject. No worker is stopped or launched by bulk. Restore replaces two files separately, so a disk failure can leave a partial restore; retry is safe.

## Export

GET or POST `/library/export`; selected IDs are supplied as a JSON array (normally POST):

```json
{"account":"legacy","ids":["123"],"format":"html"}
```

Returns `{ok, content, filename, mime}`. Formats are `csv`, `markdown`, and `html`. Filenames are fixed `bridge-library.csv`, `.md`, or `.html`; user values never become paths. The module returns text and writes no export file.

CSV includes a UTF-8 BOM and standard CSV quoting. All cells beginning with spreadsheet formula markers (`=`, `+`, `-`, `@`, including after leading whitespace) or tab/CR/LF receive a leading apostrophe. Markdown escapes HTML, table delimiters and Markdown syntax and flattens newlines. HTML uses `lang="zh-CN"`, meaningful Chinese column/link labels, escaped cells, inline CSS, and a restrictive CSP without scripts, external resources or images. Canonical numeric Douyin video URLs become clickable source links with `noopener noreferrer`; other URLs remain escaped text. Account provenance is included in all formats.

For merged export send `{"account":"all","selections":[{"account":"<registered-account-id>","id":"123"}],"format":"html"}`. Each pair is checked against that exact account; selecting A/123 never includes B/123. Single-account requests also accept selections, and retain legacy `ids`. Merged bare IDs return `selections_required` (400). Mixed ids/selections, empty or malformed selections reject; missing accounts/items reject the whole response. Exports are held in memory and bounded by 10,000 selection pairs, but total output bytes and registered-account count are not separately capped.

## Rule statistics

GET or POST `/library/rules` with `{account}` returns `{ok, accounts:[{account, account_name, rules, overlaps, matched, overlap_items, total}]}`. Top-level `rules` and `overlaps` also flatten those arrays, preserving `account` and `account_name` on every entry; flattened overlaps add `left_label` and `right_label`. The original `accounts` structure remains available. Each rule reports `id`, `label`, `hits`, and `unique_hits`; each pair reports `left`, `right`, `count` (including zero). `matched` counts the union; `overlap_items` counts items matching two or more rules; `unique_hits` counts items matching only that rule.

Uses the existing `douyin_lib.load_categories(explicit_account_path)` and `_cat_hits` scoring, including the built-in rule, user overrides, negative words, author bonus, and exclusions. Recycled rows and rule-specific excluded rows do not contribute hits. `total` includes all indexed items. Merged statistics remain per account, so no global ID collision or rule-name collision is silently combined. Rules are computed on demand, not at startup or persisted as user data.

## Minimal parent integration patches (not applied here)

Playback owner: import `bridge_ledger` and hold the shared lock around the entire recycle ledger read/modify/replace. In the current checkout this is `record_gone`; if the playback branch extracted `_mark_recycle`, apply the same one-line change there instead:

```diff
+import bridge_ledger
@@ recycle ledger read/modify/write critical section
-    with _recycle_lock:
+    with _recycle_lock, bridge_ledger.lock_for(RECYCLE):
```

After all playback ledger writers use this lock, parent adds this marker to the existing `/ping` response in `play_resolve.py` (retain all existing keys). Do not advertise before the lock patch is present:

```diff
         if u.path == "/ping":
             from bridge_paths import HOME
+            import bridge_ledger
             return self._send({"ok": True, "account": ACCOUNT, "home": str(HOME), "port": self.server.server_port, "pid": os.getpid(),
-                               "up": round(time.time() - _started, 1)})
+                               "up": round(time.time() - _started, 1), "features": [bridge_ledger.FEATURE]})
```

UI owner: replace the export handler's bare-ID construction and payload:

```javascript
const scope = all() ? 'all' : account;
const selections = [...state.selected.values()].map(d => ({account:String(d.account || account), id:idOf(d)}));
const result = await api('/library/export', {account:scope, selections, format:el('format').value});
```

In indexed mode populate the batch select from the search response's `result.batches` string array, preserving the selected value; offline mode continues using `BATCHES[viewKey()]`. The response list is independent of filters and pagination, so it remains usable after a zero-result filter. Query once with `batch:''` on entering indexed/all mode to avoid carrying an unrelated offline label. No frontend files or playback/shared server files were edited for these parent changes.

## Errors and authorization boundary

Failures are `{ok:false,error:<stable_code>,message:<safe_local_message>}`. Validation uses 400; unknown accounts/items 404; method mismatch 405; merged writes, corrupt local JSON, changed sources and busy locks/tasks/workers 409; OS/SQLite storage failures 503. No paths or traceback details are exposed. Unknown routes return `None`. Query duplicates/conflicts are rejected. The dispatcher is not an authentication boundary; parent routing must not expose it before authorization.

## Verification and benchmarks

```bash
venv/Scripts/python.exe -B -m unittest test_library_index test_library_api test_library_ledger -v
venv/Scripts/python.exe -B test_library_index.py --benchmark _runs/library
```

All fixtures use temporary synthetic account registries, libraries, ledgers and ephemeral loopback ports. Network connections are forbidden in API tests. Tests do not access real user ledgers. Benchmarks generate 54,000 and 100,000 synthetic items and report separately timed build and seven warm query samples per query for trigram and forced scan modes. They are unrelated to application startup and do not establish real-library performance. `_runs/library/benchmark.json` records Python/SQLite/platform, command arguments, source SHA256 fingerprints, database size, build milliseconds and query samples. Run the benchmark after final edits so fingerprints match the delivered sources. The synthetic tree is removed afterward; only the report remains.
