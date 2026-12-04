import sys
import uuid

import pytest

from bid_radar import credentials
from bid_radar.credentials import delete_credential, get_login, read_credential, write_credential


def test_environment_wins(monkeypatch):
    monkeypatch.setenv("DEMO_USERNAME", "user@example.org")
    monkeypatch.setenv("DEMO_PASSWORD", "from-env")
    monkeypatch.setattr(credentials, "read_credential", lambda target: ("other", "from-store"))
    assert get_login("DEMO", "any-target") == ("user@example.org", "from-env")


def test_falls_back_to_the_store(monkeypatch):
    monkeypatch.delenv("DEMO_USERNAME", raising=False)
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    monkeypatch.setattr(credentials, "read_credential", lambda target: ("stored-user", "stored-pass"))
    assert get_login("DEMO", "any-target") == ("stored-user", "stored-pass")


def test_nothing_stored_is_none(monkeypatch):
    monkeypatch.delenv("DEMO_USERNAME", raising=False)
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    monkeypatch.setattr(credentials, "read_credential", lambda target: None)
    assert get_login("DEMO", "any-target") is None
    monkeypatch.setattr(credentials, "read_credential", lambda target: ("user-without-password", ""))
    assert get_login("DEMO", "any-target") is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager only")
def test_windows_round_trip():
    target = f"bid-radar-test-{uuid.uuid4().hex}"
    assert read_credential(target) is None
    try:
        write_credential(target, "user@example.org", "p@ss wörd 123")
        assert read_credential(target) == ("user@example.org", "p@ss wörd 123")
        write_credential(target, "user@example.org", "changed")        # overwrite in place
        assert read_credential(target) == ("user@example.org", "changed")
    finally:
        assert delete_credential(target) is True
    assert read_credential(target) is None
    assert delete_credential(target) is False
