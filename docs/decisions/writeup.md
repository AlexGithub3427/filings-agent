# Write-up decisions

## Status

Nothing built. DOC-1 to DOC-4 are planned for week 7.

## Standing decisions (set at project setup)

### D-DOC-1 · Headline numbers come only from the frozen held-out set
_2026-12-11 · DOC-1 · accepted_

**Decision:** The README results table reports the mean of 3 runs on the held-out test set (EVL-6), frozen in week 3 and run only at checkpoints. Dev-set numbers are never reported as results.
**Why:** The dev set is used for tuning, so its numbers are optimistic.

### D-DOC-2 · The write-up includes what didn't work
_2026-12-11 · DOC-2, DOC-3 · accepted_

**Decision:** `docs/writeup.md` covers the headline, the ablation table, failure analysis, dead ends and cost. `docs/architecture.md` shows only what was kept. These decision files are the source for the dead-ends section: every cut component should have a superseding decision with its numbers.
