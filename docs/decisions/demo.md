# Demo decisions

## Status

Nothing built. DEM-1 to DEM-4 are planned for week 6.

## Standing decisions (set at project setup)

### D-DEM-1 · The demo is capped at 3 days
_2026-12-11 · DEM-1 to DEM-4 · accepted_

**Decision:** FastAPI endpoint (streams the answer, returns citations and a trace link) and a Streamlit UI with clickable citations. Trace view and public deploy are P1.
**Why:** Results over infrastructure: the demo shows the system, but the eval numbers are the deliverable. No custom front end or dashboards beyond what DEM items ask for.

### D-DEM-2 · A public deploy has a rate limit and a spend cap
_2026-12-11 · DEM-4 · accepted_

**Decision:** Per-IP rate limit, a daily spend cap, and 5–6 example questions.
**Why:** A public URL that calls paid models must not be able to run up unbounded cost.
