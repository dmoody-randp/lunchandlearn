import base64
import hashlib
import hmac
import json
from unittest import mock

import session

SECRET = b"s" * 64
NOW = 1_800_000_000


def test_roundtrip():
    tok = session.sign({"sub": "magic:abcd1234", "exp": NOW + 100}, SECRET)
    assert session.verify(tok, SECRET, now=NOW)["sub"] == "magic:abcd1234"


def test_format_is_hmac_sha256_base64url():
    payload = {"sub": "x", "exp": NOW + 1}
    tok = session.sign(payload, SECRET)
    p, s = tok.split(".")
    pad = lambda t: t + "=" * (-len(t) % 4)
    raw = base64.urlsafe_b64decode(pad(p))
    expected = hmac.new(SECRET, raw, hashlib.sha256).digest()
    assert base64.urlsafe_b64decode(pad(s)) == expected
    assert json.loads(raw) == payload
    assert "=" not in tok


def test_expired_rejected():
    tok = session.sign({"sub": "x", "exp": NOW - 1}, SECRET)
    assert session.verify(tok, SECRET, now=NOW) is None
    tok = session.sign({"sub": "x", "exp": NOW}, SECRET)
    assert session.verify(tok, SECRET, now=NOW) is None


def test_tampered_payload_rejected():
    tok = session.sign({"sub": "x", "exp": NOW + 100}, SECRET)
    _, sig = tok.split(".")
    forged = session.sign({"sub": "admin", "exp": NOW + 10**9}, SECRET).split(".")[0]
    assert session.verify(f"{forged}.{sig}", SECRET, now=NOW) is None


def test_tampered_signature_rejected():
    tok = session.sign({"sub": "x", "exp": NOW + 100}, SECRET)
    p, s = tok.split(".")
    bad = s[:-2] + ("AA" if not s.endswith("AA") else "BB")
    assert session.verify(f"{p}.{bad}", SECRET, now=NOW) is None


def test_wrong_secret_rejected():
    tok = session.sign({"sub": "x", "exp": NOW + 100}, SECRET)
    assert session.verify(tok, b"o" * 64, now=NOW) is None


def test_malformed_rejected():
    for bad in ["", "abc", "a.b.c", ".", "é.é", None, 5, "e30.e30"]:
        assert session.verify(bad, SECRET, now=NOW) is None


def test_missing_or_bad_exp_rejected():
    for payload in (
        {"sub": "x"},
        {"sub": "x", "exp": "9999999999"},
        {"sub": "x", "exp": True},
    ):
        assert session.verify(session.sign(payload, SECRET), SECRET, now=NOW) is None


def test_constant_time_compare_used():
    tok = session.sign({"sub": "x", "exp": NOW + 100}, SECRET)
    with mock.patch.object(
        session.hmac, "compare_digest", wraps=hmac.compare_digest
    ) as cd:
        session.verify(tok, SECRET, now=NOW)
    assert cd.called


def test_issue_session_is_7_days_and_sub_prefix():
    tok, exp = session.issue_session("deadbeefcafef00d" * 4, SECRET, now=NOW)
    assert exp == NOW + 7 * 24 * 3600
    assert session.verify(tok, SECRET, now=NOW)["sub"] == "magic:deadbeef"


def test_secret_loaded_once_and_cached():
    client = mock.Mock()
    client.get_secret_value.return_value = {"SecretString": "hunter2"}
    assert session.get_secret(client) == b"hunter2"
    assert session.get_secret(client) == b"hunter2"
    client.get_secret_value.assert_called_once_with(SecretId="llm-arena/session-hmac")
