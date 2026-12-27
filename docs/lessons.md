# Lessons: every failure becomes a check

When something goes wrong (a product bug, a contract gap, a test that lied, a tooling mistake),
the fix is not finished until the class of mistake is blocked for good. Each row names the check
that now catches it; `tests/guards/test_lessons.py` fails if that check disappears. Prefer a test
or guard; write `rule:` only when no check can be automated.

| Date | What went wrong | Fix | Check that prevents it now |
|---|---|---|---|
| 2026-12-27 | The mutant runner counted a pytest usage error (unknown option) as a caught bug: 20/20 "killed" while nothing ran | Only pytest exit 1 is a kill; any other non-zero exit stops the run; a clean baseline must pass first | `scripts/mutants.py` |
| 2026-12-27 | A random Hypothesis health check fired on a busy machine and made a mutant look caught by an unrelated test | Property tests are derandomized in CI and for mutants; a separate "deep" random profile runs nightly | `tests/conftest.py` |
| 2026-12-27 | A payout stuck in "pending" with its event lost passed every invariant: the money was parked correctly, just forever | INV-11 at rest also fails on any open payout the bank is not working on | `src/qa/invariants.py`, mutant M17 in `src/qa/mutants.py` |
| 2026-12-27 | API fuzzing found four contract bugs: errors sent as problem+json but documented as JSON; a malformed body returned an undocumented 400; the schema allowed amount 0 and payouts without a destination; 405 without the required Allow header | Errors documented as problem+json; malformed bodies are 422; discriminated request schemas with amount >= 1; Allow kept on 405 | `tests/contract/test_api_fuzz.py::test_every_operation_conforms_and_never_errors` |
| 2026-12-27 | A header type declared inside a function broke OpenAPI generation; nothing failed until the docs were requested | The committed OpenAPI snapshot must equal the generated one | `tests/contract/test_api_contract.py::test_app_matches_the_committed_openapi_snapshot` |
| 2026-12-27 | Booking a settle callback for a payout already released (M20) was only caught indirectly, by the simulator's self-test | A direct component test for that exact scenario | `tests/component/test_payouts.py::test_settle_callback_for_a_payout_we_already_failed_is_ignored_and_flagged` |
| 2026-12-27 | A simulation that passes proves nothing unless it can fail | The simulator must find a planted money-losing bug within 30 seeds | `tests/simulation/test_simulation.py::test_simulation_catches_a_planted_money_bug` |
