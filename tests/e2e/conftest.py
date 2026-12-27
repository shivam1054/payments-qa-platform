from __future__ import annotations

import itertools

import pytest

from qa.drivers import make_driver
from qa.invariants import assert_healthy

_refs = itertools.count()


@pytest.fixture
def driver():
    d = make_driver()
    yield d
    if hasattr(d, "system"):  # local target: the oracle runs after every journey
        d.settle()
        assert_healthy(d.system, at_rest=True)


@pytest.fixture
def client(driver):
    """A new client with two accounts; the first funded with 100,000 cents."""
    key = driver.new_client()
    a = driver.open_account(key).json()["id"]
    b = driver.open_account(key).json()["id"]
    driver.deposit(a, 100_000, f"e2e-{next(_refs)}")
    driver.settle()
    return key, a, b
