# Workspace controls

Implement the three requested controls in the existing dashboard. User preference is to proceed without approval questions and avoid unrelated refactoring.

- Clear all problems marks outstanding records resolved in one transaction, retaining their history. The response identifies the resolved records so a stale background poll cannot restore them. New problems remain visible.
- Move the global update button into the navigation footer with deliberate spacing below Preferences. Keep it reachable on short screens and visible in the mobile layout.
- A persistent Show details / Hide details control collapses the right-hand worker and application-profile panel. The opportunity list takes the released width on wide screens. Remember this browser's choice, and keep the control usable when storage is unavailable.

Reuse the existing problem-resolution semantics and dashboard grid instead of deleting history or adding dependencies. Leave the navigation and resume/PDF functionality unchanged.

## Additional source and email failures reported during implementation

The user's follow-up adds worker/source visibility and email reliability. Logs show worker-thread exits after storage failures; busy flags can remain set because initial/final persistence bypasses cleanup. Supervise existing loops and guarantee cleanup without creating parallel workers. Show recovering/stale states honestly and include configured waiting sources in search progress.

The saved email audit reproduced fallback starvation, frozen legacy retry records, date-only enrichment omissions, and remote-role false exclusions. Retain bounded source checks and protected workflow states. Give each alert its employer fallback, version legacy retry recovery, enrich only sourced publication dates, and recognize explicit role/workplace evidence without assuming broad company references establish remote eligibility.
