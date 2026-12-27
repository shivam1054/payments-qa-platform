# Test strategy: zero money loss

**Goal.** No defect that can create, lose, double-spend or mis-report money reaches production
undetected. "Zero money loss" cannot be proven by tests; it is approached by four lines of
defence, each catching what the one before misses:

1. **Prevent**: the money rules are written down as invariants (`docs/invariants.md`) and
   every layer checks them, not just the scenario it set up.
2. **Explore**: property-based, stateful and deterministic-simulation tests generate the
   operation orders and fault combinations nobody thought to write, and shrink a failure to
   the smallest replayable case.
3. **Prove the tests**: a catalogue of real money bugs (`qa/mutants.py`) is injected into the
   system one at a time; the suite must catch every one. A suite that cannot fail protects nothing.
4. **Detect in production**: reconciliation against the bank and the invariant checks are
   built to run as monitors, so a miss is found in hours, not at month end.

## System under test

`src/paysys/` is a reference payment system shaped like a real core-banking platform:
double-entry ledger (append-only, hash-chained), accounts, internal transfers, payouts with
202 Accepted + transactional outbox, an event broker with at-least-once delivery, idempotent
consumers (inbox), a simulated bank with real failure behaviour (timeouts, rejects, returns,
duplicate callbacks), signed bank callbacks, reconciliation, and an HTTP API. It exists so every
test layer runs for real today. The tests talk to it through drivers (`src/qa/drivers.py`); to
test a real platform, add a driver for its staging environment and keep the tests.

## Layers

| Layer | Folder | What it proves | Speed | Runs |
|---|---|---|---|---|
| Unit | `tests/unit` | Money parsing and arithmetic, fee formula, allocation, posting rules, state graph | ms | every commit |
| Component | `tests/component` | One service with its real collaborators replaced by controllable fakes (bank faults, clock): payout lifecycle, retries, returns, callbacks | ms | every commit |
| Integration | `tests/integration` | Real persistence (SQLite transactions), outbox -> broker -> consumer -> ledger, crash/restart recovery, concurrency races, reconciliation breaks | s | every MR |
| Contract | `tests/contract` | HTTP API vs the committed OpenAPI snapshot (breaking-change detection), Schemathesis fuzzing incl. stateful chains; event payloads vs versioned JSON Schemas (producer and consumer sides) | s | every MR |
| Property | `tests/property` | Hypothesis: invariants hold for random inputs; stateful model-based test (random API operations vs a simple reference model of balances) | s-min | every MR (bounded), nightly (deep) |
| Simulation | `tests/simulation` | Deterministic simulation: thousands of seeded operation sequences with injected faults (FM-xx), all invariants after every step; any failure replays from its seed | s-hours | every MR (50 seeds), nightly (thousands) |
| End-to-end | `tests/e2e` | Business journeys through the public API only: fund, pay out, settle, return, reconcile | s | every MR |
| Security | `tests/security` | Auth, tenant isolation, signed callbacks, input abuse on money fields | s | every MR |
| Performance | `tests/performance` | Concurrency correctness under load (no overdraft, no duplicate) and a throughput floor | s | every MR (smoke), nightly |
| Mutation | `scripts/mutants.py` | Every catalogued money bug is caught by the suite | min | nightly + before release |
| Guards | `tests/guards` | Traceability (every invariant in 2+ layers, every failure mode injected), no silently disabled test, lessons keep their checks | ms | every commit |

**Why this shape.** Most money bugs are not in one function; they are in *orders* of events
(retry after timeout, callback before response, crash between commit and publish). Example
tests find the orders someone imagined; property and simulation tests find the rest. The
cheap layers (unit, component) carry the volume; the expensive ones (e2e) stay few and prove
the wiring.

## Oracles

- **Invariants** (`qa.invariants.check_all`) after every step, in every layer that changes money.
- **A reference model** in the stateful property test: a few lines of plain Python that know
  what each balance should be; the system must agree after every operation.
- **The bank's own record**: the simulated bank keeps what it actually paid; reconciliation and
  INV-07/08 compare the ledger with that external truth, not with itself.
- **The spec**: the committed OpenAPI snapshot and event schemas.

## Test data and determinism

- Every test builds its own tenant and accounts; no shared mutable state; safe under `-n auto`
  and random order (`pytest-randomly`).
- Time is a controllable clock; randomness comes from a seed printed on failure. A failing
  simulation prints `pytest tests/simulation --seed <n>`, which replays it exactly.
- No production data, ever. Amounts are integer cents.

## Gates

| Trigger | Runs | Blocks |
|---|---|---|
| Every commit / MR | lint, types, unit, component, guards, integration, contract, property (bounded), simulation (50 seeds), e2e, security, performance smoke | merge |
| Nightly | property (deep), simulation (thousands of seeds, long sequences), mutation suite | report + ticket per failure |
| Release | everything above from a committed, clean tree; evidence bundle signed off (`docs/release-go-no-go.md`) | release |

Any failure that could touch funds, balances or compliance is escalated to the Team Lead and
CTO at once. A flaky test is a bug: fixed or ticketed (strict xfail citing the ticket) within a
day, never retried silently, never disabled without Team Lead approval.

## Techniques adopted and where from

| Technique | Source of the idea | Here |
|---|---|---|
| Deterministic simulation with fault injection and seed replay | TigerBeetle's simulator, FoundationDB | `src/qa/simulation.py`, `tests/simulation` |
| Property-based and stateful model-based testing | Hypothesis, QuickCheck | `tests/property` |
| Stateful API fuzzing from the OpenAPI schema | Schemathesis | `tests/contract/test_api_fuzz.py` |
| Cached balance must equal recomputation from the journal | open-source ledgers | INV-03 |
| Mock is for speed, never evidence | stripe-mock's own guidance | drivers: same tests run against staging |
| Every failure becomes a permanent check | build-in-public agent factories | `docs/lessons.md`, `tests/guards` |
| Human-only decisions, sign-off only from committed code | same | `AGENTS.md`, `scripts/evidence.py --require-clean` |
| Mutation testing of the suite | mutation testing practice | `scripts/mutants.py` |
