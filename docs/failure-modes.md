# Failure modes

What goes wrong in real payment systems, and what the system must do. Every failure mode has
at least one test that injects it (`@pytest.mark.failure_mode("FM-xx")`); the deterministic
simulation injects all of the ones marked *sim* at random, with a seed that replays exactly.

| Id | Failure | Required behaviour | Injected in |
|---|---|---|---|
| FM-01 | Client retries after a timeout (response lost) | Same Idempotency-Key replays the original result; no second transfer | e2e, component, sim |
| FM-02 | Same key sent concurrently | One wins; the other gets `409 idempotency_in_progress` or the replay; never two transfers | integration, perf |
| FM-03 | Same key, different body | `422 idempotency_key_reused`; nothing moves | contract, component |
| FM-04 | Two payouts race for one balance | At most the balance is reserved; never overdraft | integration, perf, sim |
| FM-05 | Crash after DB commit, before the event is published | Outbox relay publishes it after restart; nothing lost | integration, sim |
| FM-06 | Event published twice (relay crash before marking) | Consumer dedups via inbox; effect once | integration, sim |
| FM-07 | Events delivered out of order | Client view uses versions; never goes backwards | component, sim |
| FM-08 | Consumer crashes mid-processing (no ack) | Redelivered; processing is idempotent | integration, sim |
| FM-09 | Bank call times out, request **not** received | Retried with the same payment id; paid once | component, sim |
| FM-10 | Bank call times out, request **received** (response lost) | Retry is deduplicated by the bank via payment id; never treated as failed (that would release funds that were paid) | component, sim |
| FM-11 | Bank rejects the payment | Reserve released by a correcting entry; transfer `failed`; fee not charged | component, e2e, sim |
| FM-12 | Bank returns a settled payment (ACH return) | Correcting entries credit the customer amount + fee; transfer `returned` | component, e2e, sim |
| FM-13 | Bank sends a callback twice | Second callback has no effect | component, sim |
| FM-14 | Forged or tampered bank callback | Signature check refuses it; nothing moves | security |
| FM-15 | Deposit notified twice by the bank | Credited once (dedup on bank reference) | component, sim |
| FM-16 | Reconciliation finds a break (bank and ledger disagree) | Break reported with type and amounts; never auto-"fixed" by editing entries | integration |
| FM-17 | Malformed money input (floats, negatives, huge, unicode digits) | `422`; nothing moves | security, contract, property |
| FM-18 | A client tries another tenant's account | `404` (not 403: do not leak existence); nothing moves | security, e2e |
