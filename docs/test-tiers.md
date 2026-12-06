# Test tiers and timing budgets

Use the project interpreter with `-B`. Listing never starts a resolver or test, reads a baseline, or writes a report.

```powershell
venv\Scripts\python.exe -B run_tests.py --tier quick --list
venv\Scripts\python.exe -B run_tests.py --tier quick
venv\Scripts\python.exe -B run_tests.py --tier desktop
venv\Scripts\python.exe -B run_tests.py --tier slow --offline
venv\Scripts\python.exe -B run_tests.py --tier all --list
venv\Scripts\python.exe -B run_tests.py --only test_project_hygiene.py
```

| Tier | Selection | Default suite wall-clock cap |
| --- | --- | ---: |
| quick | Explicit short, resolver-independent checks and fixture-based API/unit checks | 300 s |
| desktop | Native built desktop checks, including accounts UI with its desktop argument | 900 s |
| slow | Remaining regular browser, integration, resolver and long-session checks | 3600 s |
| all | All regular checks plus native desktop checks | 5400 s |

These are initial engineering budgets, not measured performance claims. Every registered script retains its explicit timeout. Each child gets the smaller of its script timeout and the remaining suite time; an exhausted suite records failures for unrun required checks and exits 1. Resolver readiness time counts toward the suite cap. Timeouts include launch and interpreter overhead, so wall time can exceed the cap slightly while cleanup and reports complete. Use `--suite-budget 600` for an explicit positive, finite override. A timing comparison does not certify a test's correctness.

Without `--tier`, the existing regular registry is selected, plus the new optional feature checks, under a 5400 s suite cap. `--desktop` appends the existing native checks to the current selection. `--only` retains its exact registered command semantics, intersects the selected tier and filters, and still requires `--desktop` or an appropriate explicit tier for desktop-only scripts. A leading `./` and Windows path separators are normalized. `--offline` filters out resolver-dependent checks; it does not promise that every remaining test is browser-free. `--with-legacy` explicitly appends the old interactive tests. `all` does not implicitly enable legacy tests. Resolver services started by the runner remain available after it exits, preserving existing playback behavior.

The optional concurrent-build registrations are `test_library_api.py`, `test_library_index.py`, `test_library_tools_ui.py`, `test_maintenance.py`, `test_playback_tools.py`, `test_project_hygiene.py`, and `test_iteration_integration.py`. Their absence is a visible SKIP, recorded in `optional_skipped` and in each row, and does not fail a concurrent build. Missing existing required scripts still fail. A skipped script is excluded from the passing count. Integration and library UI tests are in slow; other optional additions are in quick. An optional missing script selected with `--only` also skips explicitly.

Reports retain `rows`, `failed`, resolver information and `legacy_skipped`, and add the tier, suite time/budget, optional skips, timing warnings and per-script budgets. By default reports use `test_report.json`, while individual outputs use `_runs/`. Use `--report _runs/tier-report.json` to keep an existing report intact.

## Optional saved timing baseline

```powershell
# Save only a complete successful run. Choose a new baseline filename intentionally.
venv\Scripts\python.exe -B run_tests.py --tier quick --save-baseline _runs/quick-baseline.json
# Compare timings, without modifying the baseline
venv\Scripts\python.exe -B run_tests.py --tier quick --baseline _runs/quick-baseline.json --report _runs/quick-report.json
```

A successful script warns when its time is more than both 1.5 times its successful baseline time and one second above it. New, skipped and failed baseline rows are not compared. Suite cap overruns also warn. Timing warnings alone do not turn passing checks red. Baselines use runner report JSON; unreadable or malformed baselines are argument errors. Failed, incomplete or over-budget runs never replace a baseline. No baseline is created implicitly. Compare equivalent hardware, selections, browser state and datasets; concurrent builds and cold caches affect timings.

## Bounded verification for this change

```powershell
venv\Scripts\python.exe -B test_project_hygiene.py
```

This runs actual hygiene moves and byte-preservation checks in disposable temporary roots, proves reference and launcher exclusions, checks dry-run/idempotency/collision/scan-drift behavior, exercises real subprocess success/failure/timeout through the runner, and verifies tier/filter/baseline/list semantics. JavaScript intermediate cleanup is tested on success, error and launch exception without touching other invocations. It does not run the broad application, native desktop, network or long-session suites. A tier listing is selection evidence only, not test-pass evidence.
