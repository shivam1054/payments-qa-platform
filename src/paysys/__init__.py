"""Reference payment system: the system under test for payments-qa-platform.

Shaped like a real core-banking platform so every test layer can run for real: a double-entry,
append-only ledger, accounts, internal transfers, payouts accepted with 202 and a transactional
outbox, an at-least-once event broker, idempotent consumers, a simulated bank with real failure
behaviour, signed bank callbacks, reconciliation and an HTTP API. It is deliberately small and
readable; correctness rules are commented where they live.
"""
