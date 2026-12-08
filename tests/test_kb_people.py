import hashlib
import hmac

import pytest

from knowledge.auth import ADMIN_PERMISSIONS
from knowledge.auth import ApiError
from knowledge.auth import HELPER_PERMISSIONS
from knowledge.auth import parse_identity
from knowledge.auth import SpaceAccess
from knowledge.events import backoff_seconds
from knowledge.events import MAX_BACKOFF_SECONDS
from knowledge.events import sign


def test_parse_identity():
    assert parse_identity("slack:U0123") == ("slack", "U0123")
    assert parse_identity(" hca:abc-def ") == ("hca", "abc-def")
    # Only the first colon separates the provider
    assert parse_identity("discord:a:b") == ("discord", "a:b")


@pytest.mark.parametrize("raw", ["U0123", "slack:", ":U0123", "Slack:U1", "slack:a b"])
def test_parse_identity_rejects(raw):
    with pytest.raises(ApiError):
        parse_identity(raw)


def test_roles():
    assert HELPER_PERMISSIONS < ADMIN_PERMISSIONS
    assert "review" not in HELPER_PERMISSIONS
    assert {"propose", "read_internal"} <= HELPER_PERMISSIONS
    helper = SpaceAccess(1, "som", None, HELPER_PERMISSIONS, "helper")
    assert helper.can("propose") and not helper.can("write")


def test_signature_matches_documented_scheme():
    body = b'{"type":"proposal.created"}'
    header = sign("whsec_test", 1700000000, body)
    t, v1 = header.split(",")
    assert t == "t=1700000000"
    expected = hmac.new(
        b"whsec_test", b"1700000000." + body, hashlib.sha256
    ).hexdigest()
    assert v1 == f"v1={expected}"


def test_backoff_doubles_then_caps():
    assert [backoff_seconds(n) for n in (1, 2, 3)] == [10, 20, 40]
    assert backoff_seconds(30) == MAX_BACKOFF_SECONDS
