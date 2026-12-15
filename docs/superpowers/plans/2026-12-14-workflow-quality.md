# Workflow quality and verified releases implementation plan

Goal: Preserve professional generation, isolate evidence-backed Quick Part-Time generation, repair local profile/workspace continuity, and publish verified Windows x64 and Intel macOS packages.
Architecture: An explicit ModelSettings.workflow_mode (professional default; quick-part-time opt-in) controls the new path. Keep existing PDF geometry and professional engine. Quick analysis groups source-quoted capabilities and separately exposes eligibility. Quick generation uses same-role source evidence, concise selection, and honest transferability; unsupported claims block export. Canonical master source remains separate from tailored workspaces.
Spec: ../USER_HANDOFF.txt in the parent quality-remediation workspace is the complete user request, retained locally and excluded from public commits.

## Constraints
- Preserve IT capability aliases, ranking, scoring, model modes, 80% automatic threshold, and all prior local fixes.
- Preserve fixed PDF fonts/margins/spacing and Interests in both workflows.
- No invented personal history, metrics or availability; no personal profile in public fixtures/releases.
- Existing workspaces default professional; manual launches default quick-part-time and remain reopenable.
- Cover letters only on explicit action; a combined action is explicit authorization.
- Atomic writes, versioned provenance, stale-result detection, local credential preservation.
- Publish only exact-commit native packages that pass complete suites and architecture/launch checks.

## Review focus
- Generic first heading, titleless/hybrid postings, and flattened sections must not switch professional mode.
- Accommodation/physical/location/schedule text stays outside accomplishment priorities.
- Same metric for different activity/employer context fails quick export.
- Tailored edits never update canonical profile; intentional deletions survive migration/reopen.
- Old checked PDFs/letters must not appear current after source/mode/posting edits.

## Tasks
- [x] Establish baseline: full suites, record failures, Contrast reproduction, representative technical snapshots and PDFs. Audit installed vs repository versions.
- [x] Add persisted workflow mode (backward-compatible ModelSettings). Add UI selector and title/company fields, explicit combined generation, editable availability preferences, stale document handling. Tests first, then implementation.
- [x] Implement quick_analysis.analyze_quick(profile, posting, keywords=()) returning existing row schema plus category/quotes/transferability explanations. Preserve professional analyze_posting path. Add Contrast structural variations, eight occupations and technical short-token tests.
- [x] Implement evidence-backed quick generation branch in engine.run; retain current role and Interests, filter irrelevant skills/certs, concise bullets, tolerate justified whitespace without changing PDF geometry. Source/metric/context guard and checked matching cover letter. Test real engine output and exports.
- [x] Repair workspace/profile lifecycle in JobPilot bridge and RF desktop_support/profile_repair: one-time owner repair, source revision tracking, refresh unchanged source snapshots, preserve tailored changes/conflict notices, manual reopening, settings preservation. Tests first.
- [x] Synchronize shared RF modules into JobPilot with explicit integration exceptions and hash verification. Restore pre-existing local sync/UI/engine fixes omitted from upstream as needed without erasing newer changes.
- [x] Run full suites, lint/format, actual configured model evaluations and offline evaluations; render and inspect resulting PDFs. Benchmark each phase. Produce local replacement documents and public synthetic regression fixtures.
- [ ] Fresh independent review, resolve important findings, version both apps, commit and push both repositories (user explicitly authorized). Native CI builds and upgrade/updater/data checks; publish only green artifacts and verify hashes/source/architecture. Install updated Windows apps after verification; preserve local backups.
- [ ] Deliver report: root causes, retained/revised/reverted changes, before/after priorities/bullets, real documents, test/benchmark/migration results, limitations, commits/releases/downloads/update instructions.

## Execution ledger
2026-12-14: Isolated branches fix/workflow-quality created from latest origin/main (JP bec9e77, RF edc1301). RF baseline: 186 tests pass, 1 skipped. JP baseline running. User explicitly requested implementation/push/publish and independent judgment; no design approval interruption. No product changes installed yet.

2026-12-14: Baselines established (RF 186 unittest tests plus subsequent full pytest coverage; JP 786 passed/4 skipped). Explicit workflow, source-grounded quick engine, profile lifecycle, stale document guards, restored prior local fixes and shared-engine pinning implemented. Independent review findings addressed with red-to-green regressions. RF full suite: 279 passed, 1 skipped, 71 subtests. Native source GUI smoke and all eight technical PDFs pass, Interests and geometry unchanged. Actual configured Qwen professional run passed after two rounds; Quick safely falls back when model wording adds unsupported scope. Release/package verification and Windows installation remain pending.

Final source checks: RF 281 passed, 1 skipped, 71 subtests; JP 874 passed and 4 platform skips in the complete run, with three legacy non-IT assertions still calling the Professional default. Those callers now explicitly select Quick Part-Time and pass targeted verification. Both skill selection and choices are checked. Web format, nine extension tests, lint, formatting and 21 shared-module hashes pass. Native full CI remains the final release gate. Shared RF source pinned to ecfe9f50f1e37fc08bc7946d45bdb73fec96dd27 (0.4.8).
