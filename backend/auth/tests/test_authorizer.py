import time

import authorizer
import session


def _event(auth=None, header="authorization"):
    return {"version": "2.0", "headers": {header: auth} if auth else {}}


def _tok(secret, exp_delta=3600, sub="magic:abcd1234"):
    return session.sign({"sub": sub, "exp": int(time.time()) + exp_delta}, secret)


def test_allow(secret):
    res = authorizer.handler(_event(f"Bearer {_tok(secret)}"))
    assert res == {"isAuthorized": True, "context": {"sub": "magic:abcd1234"}}


def test_allow_case_insensitive_header_and_scheme(secret):
    assert authorizer.handler(_event(f"bearer {_tok(secret)}", header="Authorization"))[
        "isAuthorized"
    ]


def test_deny_missing_header(secret):
    assert authorizer.handler(_event()) == {"isAuthorized": False}


def test_deny_wrong_scheme(secret):
    assert not authorizer.handler(_event(f"Basic {_tok(secret)}"))["isAuthorized"]
    assert not authorizer.handler(_event(_tok(secret)))["isAuthorized"]


def test_deny_expired(secret):
    assert not authorizer.handler(_event(f"Bearer {_tok(secret, -10)}"))["isAuthorized"]


def test_deny_tampered(secret):
    p, s = _tok(secret).split(".")
    assert not authorizer.handler(_event(f"Bearer {p}.{s[::-1]}"))["isAuthorized"]


def test_deny_signed_with_other_secret(secret):
    assert not authorizer.handler(_event(f"Bearer {_tok(b'other-secret')}"))[
        "isAuthorized"
    ]


def test_fail_closed_when_secret_unavailable(monkeypatch):
    def boom(client=None):
        raise RuntimeError("secrets down")

    monkeypatch.setattr(session, "get_secret", boom)
    assert authorizer.handler(_event("Bearer a.b")) == {"isAuthorized": False}
