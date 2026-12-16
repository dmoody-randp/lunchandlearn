import base64
import hashlib
import hmac
import json
from unittest import mock

import pytest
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

    def pad(t):
        return t + "=" * (-len(t) % 4)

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


def _secret_client(*values):
    client = mock.Mock()
    client.get_secret_value.side_effect = [{"SecretString": v} for v in values]
    return client


def test_empty_secret_raises_and_is_not_cached():
    client = _secret_client("", "real-secret")
    with pytest.raises(ValueError):
        session.get_secret(client)
    # Not cached: the next call goes back to Secrets Manager and succeeds.
    assert session.get_secret(client) == b"real-secret"
    assert client.get_secret_value.call_count == 2


def test_empty_secret_on_refresh_drops_stale_cache():
    client = _secret_client("old", "")
    with mock.patch.object(session.time, "monotonic", return_value=1000.0):
        assert session.get_secret(client) == b"old"
    after_ttl = 1000.0 + session.SECRET_CACHE_TTL_SECONDS
    with mock.patch.object(session.time, "monotonic", return_value=after_ttl):
        with pytest.raises(ValueError):
            session.get_secret(client)
    with mock.patch.object(session.time, "monotonic", return_value=after_ttl + 1):
        client.get_secret_value.side_effect = [{"SecretString": "new"}]
        assert session.get_secret(client) == b"new"


def test_secret_cache_ttl_is_300_seconds():
    assert session.SECRET_CACHE_TTL_SECONDS == 300


def test_secret_cached_within_ttl_and_refreshed_after_rotation():
    client = _secret_client("old", "rotated")
    with mock.patch.object(session.time, "monotonic") as clock:
        clock.return_value = 5000.0
        assert session.get_secret(client) == b"old"
        clock.return_value = 5000.0 + 299
        assert session.get_secret(client) == b"old"
        assert client.get_secret_value.call_count == 1
        clock.return_value = 5000.0 + 300
        assert session.get_secret(client) == b"rotated"
        assert client.get_secret_value.call_count == 2
        clock.return_value = 5000.0 + 300 + 299
        assert session.get_secret(client) == b"rotated"
        assert client.get_secret_value.call_count == 2


def test_rotated_secret_invalidates_old_sessions():
    old_tok = session.sign({"sub": "x", "exp": NOW + 100}, b"old")
    assert session.verify(old_tok, b"old", now=NOW)
    assert session.verify(old_tok, b"rotated", now=NOW) is None


def test_clear_secret_cache_forces_reload():
    client = _secret_client("a", "b")
    assert session.get_secret(client) == b"a"
    session.clear_secret_cache()
    assert session.get_secret(client) == b"b"


@pytest.mark.parametrize("text", ["!!!!", "ab!d", "ab cd", "ab\ncd", "ab=", "a+b/", "é", "ab\u00e9d"])
def test_b64d_rejects_non_alphabet_characters(text):
    with pytest.raises(ValueError):
        session._b64d(text)


def test_b64d_rejects_non_canonical_trailing_bits():
    # "QQ" is the canonical encoding of b"A"; "QR" has the same decode via stdlib
    assert session._b64d("QQ") == b"A"
    with pytest.raises(ValueError):
        session._b64d("QR")


def test_b64d_rejects_impossible_length():
    with pytest.raises(ValueError):
        session._b64d("Q")


def test_b64d_rejects_non_str():
    with pytest.raises(ValueError):
        session._b64d(b"QQ")


def test_b64d_roundtrips_all_byte_values():
    raw = bytes(range(256))
    assert session._b64d(session._b64e(raw)) == raw


def test_verify_rejects_alternate_encoding_of_valid_signature():
    tok = session.sign({"sub": "x", "exp": NOW + 100}, SECRET)
    p, s = tok.split(".")
    assert session.verify(tok, SECRET, now=NOW)
    # injected garbage characters (ignored by the stdlib decoder) must not verify
    assert session.verify(f"{p}.{s[:4]}!!!!{s[4:]}", SECRET, now=NOW) is None
    assert session.verify(f"{p}!!!!.{s}", SECRET, now=NOW) is None
    # padded variants are a second encoding of the same bytes
    assert session.verify(f"{p}.{s}=", SECRET, now=NOW) is None
