# Playback tools

`assets/frontend/playback-tools.js` is appended **after bridge.js in the same
script**. It wraps the existing function bindings, including `clearScreen`, so
close buttons already bound to native `closePlay` receive cleanup. No polling,
startup requests, DOM redesign, alternate player, or extra media slots are added.

## Existing paths verified before extending

- `bridge_play.py`: process/account-scoped `OrderedDict` LRU, capacity 256,
  monotonic 1,500-second TTL, defensive copies, lock, and `use_cache=False`.
- `play_resolve.py`: authenticated `/resolve`, including `fresh=1` forwarding.
- `bridge.js`: native forward/backward media slots, current-album resources,
  `playToken`, `preloadGeneration`, mirror retry, fresh retry, watchdog,
  soft-failure cooldown, explicit retry/continue, and account-aware recovery.

These paths remain authoritative. The additions are:

- Sequential playback resolves metadata for the next **three** playable items.
  The first retains its existing native media preload; only items two and three
  receive metadata lookahead, sequentially. No extra video/image/audio nodes are
  created. Author/search queues and later batches are read without modifying
  navigation state. Roam keeps its existing selected target, without extra draws.
- Frontend metadata and in-flight bookkeeping each have six-entry bounds;
  metadata has a 90-second maximum lifetime and honors server expiry. Only
  speculative neighbors are cached; current/fresh results keep the native
  recovery sequence. At most two added lookahead jobs may remain outstanding,
  including across rapid plan changes. Generation and playback-token checks stop
  lookahead continuation after close or plan replacement.
- Resolver TTL is shortened to the earliest known `x-expires`, `expires`, or
  `expire` epoch-seconds deadline found in returned media URLs, minus 30 seconds.
  Unknown signing schemes retain the existing 25-minute ceiling; malformed,
  nonfinite, or expired recognized deadlines are not cached.
  `cache_expires_at` exposes the effective deadline to the frontend. Expired
  native media slots are discarded before reuse.
- Fresh requests remove the previous signature **before** resolving, so failure
  cannot leave it available. Thirty-two fixed resolver lock stripes serialize
  overlapping same-item resolution/fresh attempts without unbounded lock state.
  Fresh frontend requests invalidate pending native preload generations too.
- Explicit retry reports `正在重新取直链…`, marks the item for the existing
  fresh path, and retains native service recovery. Retry and continue buttons
  retain a token guard, including detached buttons held across close/reopen.

## Authenticated manager integration

The manager HTTP handler authenticates **before** dispatching either verb. The
module does not authenticate HTTP itself and must not be exposed before that
boundary. Dispatch signature:

```python
bridge_playback_state.dispatch(manager, method, path, payload=None)
# -> (dict, HTTP status) or None for another route
```

Call with the complete request path, including the GET query string:

```text
GET /playback/state?account=<page-account>&id=<item>
POST /playback/state
{"account":"<page-account>","id":"<item>","position":25.5,"duration":120}
```

Success: `{"ok":true,"account":"...","id":"...","state":null}` or `state`
containing `position`, `duration`, and `updated_at`. Unknown routes return `None`;
invalid input returns 400, unknown accounts 404, unsupported methods 405, and
storage failure 503. Use no-store response headers, as for other manager routes.

Scope is the explicit page account, never the registry's active selection.
`manager.registry.account(account)` must find the account;
`manager.registry.base(account)` determines its directory. Identifiers allow
`legacy` or a 32-character lowercase hex account key, and 1–32 decimal digits for
items. Numeric fields accept finite JSON numbers only, reject booleans, and
require `0 <= position <= duration <= 604800` with positive duration.

The separate ledger is `<account-base>/douyin_data/playback-state.json`, version 1.
It holds at most 512 entries, is read only below 256 KiB, and expires entries after
30 days. Reads never create, prune, or rewrite files. Writes validate and prune
under a process lock, use a unique temporary file in the same directory, flush
and fsync it, then `os.replace`. Failure retains the old ledger and removes the
temporary file. One authenticated manager process owns writes; this is not a
multi-process database or an interprocess-lock implementation.

Positions below five seconds or within `max(5 seconds, 2% of duration)` of the
end are removed rather than resumed. Corrupt, future-dated, or expired records
are ignored. Collection/exclusion/recycle/login state is never used for resume.

## Browser lifecycle and offline behavior

Persistence requires `window.BRIDGE_ACCOUNT` with `managed`, `id`, `managerToken`,
and optional `managerPort` (default 9022). Requests go directly to the manager,
using `X-Bridge-Token`; playback resolver credentials and ports are not reused.
No requests occur during startup. `window.__bridgeReadOnlySmoke` disables all
position reads and writes even when the account is configured.

Opening native playback creates a session bound to `playToken`, account, and
item. Resume waits for both its GET result and the current video's metadata,
checks both saved and actual durations, and seeks at most once. Close cancels
reads; a second token check rejects responses even if abort loses a race. New
sessions, same-item reopen, account changes, user progress, pointer interaction,
and pause prevent stale delayed seeks. Album/iframe playback is not resumed.

`timeupdate` saves at most once per ten seconds after meaningful playback or
interaction. Pause, ended, clear, close, and pagehide flush changed progress;
initial autoplay at zero does not overwrite an unread saved position. Same-item
writes are serialized across sessions and intermediate samples coalesced; six
outstanding item queues bound memory. Requests abort after three seconds and
fail silently, leaving native playback available offline. Pagehide keepalive is
best effort, and a browser/process crash may lose the last unsaved seconds.
No localStorage position mirror, offline write backlog, or automatic server
startup is introduced. Native mirror retry/watchdog/iframe fallback remains in
charge of playback recovery.

## Verification

Use the repository interpreter with bytecode disabled:

```bash
venv/Scripts/python.exe -B -m unittest -v test_playback_tools
venv/Scripts/python.exe -B -m unittest -v test_security_offline.CacheTests test_security_offline.SerializationTests test_resolver_lifecycle
venv/Scripts/python.exe -B test_preload_lifecycle.py
venv/Scripts/python.exe -B test_preload_plan.py
venv/Scripts/python.exe -B test_playback_races.py
venv/Scripts/python.exe -B test_recovery_races.py
venv/Scripts/python.exe -B test_video_reuse.py
venv/Scripts/python.exe -B test_media_release.py
venv/Scripts/python.exe -B test_playback_keyboard.py
```

The new tests use temporary ledgers, mocked resolver work, and the actual appended
frontend running in Edge with synthetic data. Browser HTTP/media are intercepted;
the authentication test uses an ephemeral loopback manager with a synthetic token
and temporary registry. No real credentials, user state, or network media are
touched. The completed targeted run passed 43 unittest cases (33 new plus 10
existing), preload lifecycle 6/6, preload plan 9/9, playback races 10/10, recovery
races 16/16, fullscreen reuse 15/15, media release 4/4, and Edge keyboard 52/52.
These checks do not
claim real CDN renewal, real-account resume, desktop packaging, native Windows
recovery, or crash-proof delivery of browser keepalive requests.

## Parent handoff: root causes observed

- The existing cache ceiling did not inspect signed URL deadlines, and a failed
  fresh attempt left the previous signature cached. Expiry-aware TTL and early
  invalidation now cover both paths; fixed lock stripes order overlapping work.
- The native retry handler cleared its soft-failure marker before reopening, so
  explicit retry could request the cached signature. The wrapper marks fresh,
  guards both buttons by session, and resets the fullscreen source identity.
- Caching current/fresh responses in the first extension draft bypassed the
  watchdog's expected ordinary reopen request. Restricting frontend caching to
  speculative neighbors restored the existing 16-case recovery suite.
- Aborting synthetic media URLs initially invoked native recovery and changed
  the queue under lifecycle tests. Holding intercepted media requests tests the
  intended race; teardown closes playback and aborts held routes explicitly.
- The first manager test expected 403; this boundary correctly returns 401 for a
  missing token. The assertion now matches the existing authentication contract.
- One combined run hit an existing exclusion endpoint HTTP 500; isolated and
  final combined reruns passed. Its underlying cause was not established; no
  exclusion/server files were changed to hide the failure.
- A combined shell deadline interrupted recovery verification; the timeout was
  not counted as a pass. Separate final runs completed successfully.
- The first search attempted unavailable `rg`; subsequent searches used the
  installed fallback. Repository mistake-index updates belong to the parent;
  this task assigns no new identifiers and edits only its six owned files.
