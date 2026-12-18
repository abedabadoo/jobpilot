# Workspace Controls Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans for this small, consolidated change; preserve other work in the existing isolated worktree.

**Goal:** Bulk-clear problems, separate the update button from Preferences, and collapse/reopen the right-hand details panel.

**Architecture:** Add an atomic store operation and authenticated API route; retain existing problem tombstones in the browser. Use the current sidebar footer and dashboard grid, with a local preference for details visibility.

**Tech Stack:** SQLite, FastAPI, vanilla HTML/CSS/JavaScript, pytest and Playwright. No dependencies added.

**Spec:** ../specs/2026-12-18-workspace-controls-design.md

## Global Constraints

Preserve checked documents, resume formatting, application history, monitoring preferences and the existing Windows/Intel Mac startup repairs. Do not clear the user's actual problems merely to test the new button.

## Review Focus

Stale polls must not restore cleared problems; new records must remain visible. Failed requests must preserve retryable problems. Already resolved history must retain its original timestamp. Narrow/short windows must keep updates reachable. Storage failures must not prevent toggling details.

### Task 1: Bulk resolution

- [x] Add failing store/API/browser tests in tests/test_store.py, tests/test_api.py and tests/test_dashboard_actions.py.
- [x] Implement Store.resolve_all_problems() returning resolved IDs, POST /api/problems/resolve-all, and the Clear all problems button in web/index.html and web/app.js.
- [x] Verify token enforcement, idempotence, unchanged historical records, immediate UI updates, stale polling and request failure.

### Task 2: Layout controls

- [x] Add browser tests for update-button separation/reachability at 900x1440, short desktop and mobile sizes, plus details collapse/reopen and reload persistence.
- [x] Move the update button into the footer in web/index.html and web/style.css; add the details toggle in web/index.html and web/app.js, reclaiming its grid column in web/style.css.
- [x] Verify real geometry and controls, including unavailable localStorage.

### Task 3: Ship

- [x] Run focused checks, one consolidated local regression, format/lint and review. Review corrections have fresh targeted coverage; native CI checks the final commit in full.
- [ ] Publish one version with native Windows and Intel Mac verification; install the tested Windows package and confirm the controls without clearing live problems.

### Additional source/email request

- [x] Reproduce worker read/final-write failures, poisoned email/preparation busy flags, and omitted pending sources; guarantee cleanup and supervise the existing worker loops.
- [x] Reproduce legacy retry suppression and six-alert employer-fallback starvation; preserve bounded retries while ensuring every alert receives fallback.
- [x] Add date-only enrichment with sourced dates, bounded checks and legacy cooldown support, preserving documents and workflow state.
- [x] Recognize explicit remote-role evidence and workplace metadata; reconsider only automatic verified email location exclusions.
- [ ] Include focused worker/email/geography checks in the consolidated regression and native release verification.

**Storage:** Compress existing reproducible build outputs in place to preserve their bytes while keeping package-staging space available. Applicant data, documents, models and rollback ZIPs remain intact.
