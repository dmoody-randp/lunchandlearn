import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import session

SECRET = b"unit-test-secret-" + b"x" * 48


@pytest.fixture(autouse=True)
def _reset_secret_cache():
    session.clear_secret_cache()
    yield
    session.clear_secret_cache()


@pytest.fixture
def secret(monkeypatch):
    monkeypatch.setattr(session, "get_secret", lambda client=None: SECRET)
    return SECRET
