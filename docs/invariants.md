# Money invariants

The oracle for every test layer. An invariant is a statement that must hold **after every
operation, under every fault**. If one breaks, money was created, lost, double-spent or
mis-reported. Each has an id; tests that verify it carry `@pytest.mark.invariant("INV-xx")`,
and `tests/guards/test_traceability.py` fails if an invariant is covered by fewer than two
layers or not checked by the simulation.

`qa.invariants.check_all(system)` evaluates all of them at once and is called by the
component, integration, property, simulation and e2e layers after their steps.

| Id | Invariant | Why it means money |
|---|---|---|
| INV-01 | **Every journal entry balances**: its postings sum to exactly 0 in one currency | An unbalanced entry creates or destroys money |
| INV-02 | **Conservation**: the sum of all account balances is 0 | Money only moves between accounts; the external bank is an account too |
| INV-03 | **Derived = recomputed**: every cached account balance equals the sum of its postings | A cache that disagrees with the journal shows customers money they do not have (or hides money they do) |
| INV-04 | **No overdraft**: no customer account's available balance is ever negative | A negative balance is money paid out that the customer never had |
| INV-05 | **Integer minor units**: every amount is an integer number of cents; no floats anywhere in the money path | Floats lose cents silently |
| INV-06 | **Exactly-once effect per idempotency key**: one key -> at most one transfer; same key + same body replays the same result; same key + different body is refused | Retries and duplicates must never move money twice |
| INV-07 | **No double payout**: the bank paid each payout at most once | The costliest bug in payments |
| INV-08 | **Ledger matches the bank** (reconciliation): every payout the bank paid is settled in the ledger with the same amount, and vice versa; the external-bank account equals the bank's net movements | Disagreement = money that left without a record, or a record without money |
| INV-09 | **Append-only, tamper-evident journal**: posted entries are never changed or deleted; corrections are new entries linked to the original; the hash chain verifies | Edited history destroys the audit trail and hides loss |
| INV-10 | **Postings match transfer state**: each transfer has exactly the entries its state requires (reserve; plus settle; plus return or release), each once | Double posting or a missing release |
| INV-11 | **No stuck funds at rest**: when the system is idle, the in-flight account holds exactly the reserves of payouts still awaiting the bank, and no payout is open without the bank working on it | Money parked forever in clearing is customer money lost to them |
| INV-12 | **Status is legal and monotonic**: transfers only move along documented transitions; client-facing views never go backwards, even when events arrive out of order | A "settled" that reverts to "pending" makes clients retry and pay twice |
| INV-13 | **Every state change is published once in effect**: each committed transfer change has an outbox event; consumers apply each event at most once (inbox) | Lost events leave downstream stale; replays must not re-apply |
| INV-14 | **Tenant isolation**: a client can never read or move another client's money | Data and fund leakage across clients |
| INV-15 | **Fees are exact**: fee = documented formula, allocations sum to the total (no penny created or lost), charged once, refunded exactly on return | Rounding drift across millions of payments is real money |

## Where each invariant is checked

The generated matrix (`docs/coverage-matrix.md`, from `scripts/coverage_matrix.py`) lists the
tests per invariant and layer. Rule of thumb: unit tests prove the rule in isolation, property
and simulation tests prove it under random operations and faults, e2e tests prove it through
the public API.
