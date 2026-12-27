# AGENTS.md

Rules for AI coding assistants in this repo (open AGENTS.md format). People: start with
`README.md` and `docs/strategy.md`.

## Read first

1. `docs/strategy.md`, then `docs/invariants.md` and `docs/failure-modes.md`.
2. `docs/playbooks.md` for the task at hand.

## Hard rules

1. **Money is integer cents.** No floats anywhere in the money path, in code or tests.
2. **Never weaken the oracle or a test to get green**: no deleting or loosening assertions or
   invariants, no skip, no xfail without a ticket (`tests/guards` enforces the last two).
3. **Every money-moving test ends with the oracle**: `assert_healthy(system)` (and
   `at_rest=True` once idle). A test that moves money without it is incomplete.
4. **Every test is traceable**: `p0|p1|p2`, and `invariant(...)` / `failure_mode(...)` for what
   it verifies or injects, using ids from the docs.
5. **Determinism**: no wall clock, no unseeded randomness, no sleeps. Use the system's clock,
   seeds and `run_until_idle()`.
6. **A new check proves it can fail**: run it against a planted bug (a mutant) before you trust it.
7. **Contract changes are deliberate**: update `contracts/` with `scripts/update_contracts.py`
   and say whether the change is breaking.
8. **Stop and ask** after three attempts at the same problem, or when the correct money
   behaviour is not written down.

## Human-only decisions

An assistant may prepare and recommend, never record: release GO/NO-GO, closing a defect,
removing an xfail, accepting a P1 risk for release, and accepting a lesson (by merging it).

## Definition of done

- [ ] `scripts/qa.sh mr` green; `scripts/qa.sh matrix` run if tests changed.
- [ ] New money logic has a mutant in `src/qa/mutants.py`, and `scripts/mutants.py <id>` kills it.
- [ ] A fixed failure or mistake has a row in `docs/lessons.md` naming the check that prevents it.
- [ ] The report back says what ran, with results, and what did not run.
