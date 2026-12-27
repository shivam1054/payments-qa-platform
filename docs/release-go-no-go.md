# Release go / no-go

Nothing touching money movement, ledger postings, balances, fees or compliance decisions ships
without documented test execution and QA sign-off. The decision is a person's.

| # | Check | Evidence |
|---|---|---|
| 1 | MR pipeline green on the release commit: lint, types, every test layer, zero skips | pipeline + `reports/mr.xml` |
| 2 | Evidence bundle from a clean tree: `scripts/qa.sh evidence reports/mr.xml <release>` | `manifest.json` with `"signable": true`, `failed_p0: []` |
| 3 | Last nightly: deep simulation (5,000+ seeds) and deep property profile green | nightly artifacts |
| 4 | Money-mutant suite: 0 survivors on the release commit | `reports/mutants.txt` |
| 5 | Every invariant still verified by 2+ layers and the simulation | `docs/coverage-matrix.md`, guards |
| 6 | Contract changes reviewed; breaking ones versioned and announced | `contracts/` diff |
| 7 | Every ticket in the release has linked tests (`jira(...)`) that pass | `by-jira.csv` |
| 8 | No open defect touching funds, balances or compliance; P1s accepted in writing by the Team Lead | Jira |
| 9 | Reconciliation and invariant monitors are live in production for the changed flows | monitor links |

**GO** only if 1-8 hold. Otherwise **NO-GO**, listing the blocking items and owners. Any failure
touching funds after release is escalated to the CTO and Team Lead at once.
