# Acceptance Reliability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Repair the reported real application failures and make subsequent releases pass representative user flows.
**Architecture:** Versioned service compatibility and safe ownership checks; separate resume/content and letter/metadata fingerprints; durable checked-document records; role/evidence-level canonical profile sync and portable profile packages. Keep discovery and part-time quality changes isolated from Professional generation.
**Tech Stack:** Existing Python/FastAPI, Qt/PySide6, native pywebview, plain dashboard JavaScript and SQLite. Reuse existing dependencies.
**Spec:** docs/acceptance-reliability-design.md and the user-supplied acceptance report retained privately outside either repository.

## Global Constraints
- Preserve the Professional/IT workflow, 80% automatic resume threshold, opt-in cover letters and existing PDF typography/geometry.
- No fabricated personal history, availability, accomplishments or posting dates; public tests and releases use fictional profiles.
- Never terminate an unrelated process or overwrite an active operation; preserve preferences and document recovery.
- No per-defect version increments or repeated historical release investigation; one final complete verification batch.

## Review Focus
- A new frontend must not quietly bind an old backend or a different data directory.
- Naming after generation and Save As must preserve the checked run and PDF bytes.
- Job-board boilerplate, quoted headers and opaque identifiers must not become application metadata.
- A locally edited old employer must not block a different newly added employer; intentional deletions persist.
- A new posting or failed regeneration must not make an earlier saved PDF unrecoverable.

## Tasks
- [x] P0 service identity: trace the actual manual button request and route response; test incompatible and matching services, active operations and incorrect ownership. Implement health/build/capability diagnostics and safe service replacement. Files: launcher.py, jobpilot/service.py, a focused service compatibility helper, frontend diagnostics, installer/update helpers, corresponding tests.
- [x] P0 checked documents and metadata: reproduce generate → missing company → name application → Save Checked PDF; separate content and letter signatures, prevent metadata signals from clearing checked results, validate/infer metadata conservatively, retain saved/previous document access. Files: both desktop_window.py overrides, workflow_support.py, desktop_cover.py, desktop_support.py, bridge and UI tests.
- [x] P0 canonical profile sync and portability: merge roles/evidence using stable identities and three-way baselines, preserve edits/deletions, show source/status/conflicts with review actions. Export/import validated profile/preferences packages with checksums and backups, excluding credentials and device model settings. Files: local_profile.py, shared profile_sync.py and focused portability helper, profile UI, tests.
- [x] P1 inbox discovery and deduplication: trace captured alert links through fetch/verification/import, research active postings independently, preserve truthful date provenance, match canonical/historical identities and removed/applied records. Files: email/alert/collector modules, store and dashboard as indicated by evidence; targeted fixtures/tests.
- [x] P1 scan and Problems quality: reproduce partial Greenhouse scans, resume across checks with persistent progress, distinguish blocked/partial/error states and aggregate repeated source failures. Files: collectors/catalog/service/store plus source status UI and regression tests.
- [x] P1 non-IT quality: compare actual supplied studio/dishwasher flows, improve relevant source selection and supported plain-language alternatives without weakening actor/activity/metric provenance. Reject boilerplate obligations as priorities; retain concise meaningful short technical terms. Files: quick_analysis.py, quick_workflow.py, requirement_extraction.py and tests. Generate and visually inspect representative PDFs through the existing renderer.
- [x] P2 usability: persistent updates on both apps, reusable portable applicant preferences, explicit cover-letter storage/recovery, clear runtime progress and safe cancellation. Reuse P0 compatibility and document helpers rather than adding parallel implementations.
- [ ] Final: synchronize shared modules once; run complete suites, real document/save scenarios and native Windows/Intel Mac button-to-service-to-editor flows; publish consolidated versions only after final implementation is ready. Upgrade this PC safely and report outcomes, evidence and limitations.

## Investigation ledger
2026-12-15: Starting from user-confirmed releases JP 1.5.8 (d9681f8) and RF 0.4.9 (6fa6902). Existing isolated worktrees reused on fix/acceptance-reliability. Source confirms the manual UI sends POST, and launcher reuse checks only health.ok. Source also confirms metadata edits call _input_changed, which clears result/run_dir; export prompts for metadata after generation. Current role sync treats experience as one field. These are investigation findings, not a claim that the Mac HTTP failure has been reproduced locally.

2026-12-15 implementation ledger: P0 identity/drain, metadata/content signatures, UUID checked-run history, granular profile merges, visible conflict review and verified backup portability implemented. P1 source checkpoints/retries, independent employer lookup, provider-ID reconciliation, substantive Quick selection and semantic extraction implemented. P2 persistent updates, source-level availability, archived letter wording/PDFs, safe cancellation and timing diagnostics implemented. Final verification remains pending.
Final review fixed: diagnostic helper qualification; unresolved source-deletion conflict persistence (RED→GREEN); saved Quick cover wording fingerprint (RED→GREEN); new email/cover operation admission during drain/shutdown (RED→GREEN). Workspace-save failure retains checked run and permits saving a checked PDF separately.
Ruling: retain the existing Professional/IT generation budget and PDF geometry; bound only Quick rewriting and instrument both modes. The 39-second Windows measurement cannot prove the cause of the user's ten-minute Intel Mac run; per-stage records now make that diagnosis observable.
Final: minor (deferred): pre-existing CLI reuse of a fixed run directory retains only the latest previous-checked copy. Desktop generation uses unique run directories and its Saved documents history preserves all checked versions.

Final local verification: JP complete suite 978 passed, 4 native-platform/privilege skips, 14 subtests passed; RF 318 passed, 1 skip, 71 subtests. Windows packaged dashboard manual POST handoff twice and job POST handoff passed with the same frozen editor PID and correct workspaces, normal native close and exit code zero. Wheel isolated import/resources/manifest/dashboard smoke, Ruff formatting/lint and 9 extension tests pass. Intel Mac native verification and publication are gated by the new exact-commit CI runs. Source portable export verified privately: 8 current-employer bullets, 6 prior-employer, 5 internship; Interests and four unconfirmed notes preserved without device settings.
