# payments-qa-platform

A QA platform for a payment system where real money moves. It holds two things:

- **`src/paysys/`**, a reference payment system shaped like a real core-banking platform
  (double-entry hash-chained ledger, transfers, payouts with 202 + transactional outbox,
  at-least-once event broker, idempotent consumers, a simulated bank that times out, rejects,
  returns and repeats itself, signed callbacks, reconciliation, HTTP API), so every test layer
  runs for real today;
- **`tests/` and `src/qa/`**, the test platform: every layer a QA team owns, built around one
  goal, **zero money loss**, and around one oracle, the money invariants.

Read `docs/strategy.md` first.

## Quick start

```bash
uv sync
scripts/qa.sh fast          # lint, types, unit, component, guards: seconds
scripts/qa.sh mr            # everything a merge request must pass: about a minute
scripts/qa.sh sim 500       # 500 deterministic simulation seeds
scripts/qa.sh replay 4242   # replay one seed exactly
scripts/qa.sh mutants       # inject 20 real money bugs; every one must be caught
scripts/qa.sh deep          # nightly: 5,000 seeds x 300 ops + deep property profile
```

## Status (2026-12-27)

| | |
|---|---|
| Tests | 204, all passing: unit 56, component 23, integration 7, contract 18, property 6, simulation 52 (50 seeds per MR), e2e 6, security 25, performance 2, guards 9 |
| Invariants | 15, each verified by 3-7 layers and by every simulation step (`docs/coverage-matrix.md`) |
| Failure modes | 18, each injected by at least one test |
| Money mutants | 20 of 20 caught, each by the test written for it (`scripts/mutants.py`) |
| Simulation | 200 seeds x 120 operations with all faults: 0 violations (about 12,000 client operations, 340 restarts); the simulator finds a planted money-losing bug within 30 seeds |
| API fuzzing | Schemathesis, stateless and stateful; found 4 real contract bugs in the reference system on its first run (`docs/lessons.md`) |

## Layout

| Path | What |
|---|---|
| `docs/strategy.md` | The strategy: four lines of defence, layers, oracles, gates, techniques and their sources |
| `docs/invariants.md` | The 15 money invariants: the oracle every layer checks |
| `docs/failure-modes.md` | The 18 failure modes and the behaviour each requires |
| `docs/coverage-matrix.md` | Generated: tests per invariant and failure mode, per layer |
| `docs/release-go-no-go.md` | Release sign-off checklist |
| `docs/playbooks.md` | Add a test, replay a simulation failure, add a mutant, point the suite at staging |
| `docs/lessons.md` | Each failure found so far and the check that now prevents it |
| `src/paysys/` | The reference system under test |
| `src/qa/invariants.py` | The invariant oracle (`check_all`) |
| `src/qa/simulation.py` | Deterministic simulator with fault injection and seed replay |
| `src/qa/drivers.py` | How e2e tests reach the system (local today; add a staging driver) |
| `src/qa/mutants.py` | The money-mutant catalogue |
| `contracts/` | Committed OpenAPI snapshot and versioned event schemas |
| `tests/<layer>/` | unit, component, integration, contract, property, simulation, e2e, security, performance, guards |
| `scripts/` | Runner, mutants, coverage matrix, contract update, evidence bundle, JUnit guard |
| `.gitlab-ci.yml`, `.github/workflows/ci.yml` | The same gates for GitLab and GitHub |
| `AGENTS.md` | Rules for AI coding assistants working here |

## What this does not cover yet

- A real platform: the tests run against the reference system. Pointing them at staging means
  writing one driver (`docs/playbooks.md`); the invariant oracle then needs read access to the
  platform's ledger and bank statements (or their reports) to run the at-rest checks.
- Real infrastructure: SQLite stands in for Postgres and an in-memory log for Kafka. The
  failure behaviour (transactions, at-least-once, redelivery, reordering) is modelled, but
  broker partitions, consumer-group rebalancing and database failover need testcontainers
  against the real stack.
- Load at production scale, a UI, KYC/KYB and screening vendors, and multi-currency.
