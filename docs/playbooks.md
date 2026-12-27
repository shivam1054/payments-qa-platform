# Playbooks

## Add a test

1. Name the invariant(s) it protects and the failure mode it injects (`docs/invariants.md`,
   `docs/failure-modes.md`). If neither fits, the docs are missing a rule: add it first.
2. Pick the cheapest layer that can catch the bug (`docs/strategy.md`, "Layers").
3. Use the fixtures: `world` / `faulty_world` (component, integration), `driver` + `client` (e2e).
4. End with the oracle: `w.healthy()` or `assert_healthy(system, at_rest=True)` after `run_until_idle()`.
5. Mark it: `p0|p1|p2`, `invariant(...)`, `failure_mode(...)`, `jira(...)`.
6. Prove it can fail: break the rule (temporarily, or as a new mutant) and watch it go red.
7. `scripts/qa.sh mr`, then `scripts/qa.sh matrix`.

## A simulation seed failed

1. The report prints the violations, the last 25 operations and a replay command.
2. `scripts/qa.sh replay <seed>` reproduces it exactly (same faults, same operations).
3. Find the first operation after which an invariant broke; write a component or integration
   test for that exact sequence (it will fail), fix the code, watch both go green.
4. Add a `docs/lessons.md` row naming the new test.

## Add a money mutant

When you add money logic, add a bug for it to `src/qa/mutants.py` (a realistic one: what a
tired developer would write). `uv run python scripts/mutants.py <id>` must say KILLED, by the test
you meant. If it survives, the tests have a hole: write the test that kills it.

## Point the suite at a real platform (staging)

1. Write `StagingDriver` in `src/qa/drivers.py` with the methods of `PaymentsDriver`: HTTP to
   staging, deposits through the bank sandbox's simulator, `settle()` as polling with a timeout.
2. Give the oracle read access: either a read replica of the ledger, or the platform's
   statement/export endpoints plus the bank's statement for reconciliation.
3. `PAYSYS_TARGET=staging uv run pytest tests/e2e` runs the same journeys.
4. Component, integration, property and simulation layers stay on the reference system and
   are ported service by service, as testcontainers suites against the real code.
