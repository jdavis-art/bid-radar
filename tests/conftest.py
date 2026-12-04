import pathlib
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def root():
    return ROOT


@pytest.fixture
def fixtures():
    return FIXTURES


@pytest.fixture(autouse=True)
def no_stored_sign_in(monkeypatch, tmp_path):
    """No test may read the real stored sign-in, log in to a live site, or leave a
    rejection marker in the real user profile. A test that wants a sign-in patches
    bidnet.get_login itself."""
    from bid_radar.sources import bidnet
    monkeypatch.setattr(bidnet, "get_login", lambda prefix, target: None)
    monkeypatch.setattr(bidnet, "rejection_marker", lambda target: tmp_path / f".{target}-rejected")
    for name in ("BIDNET_USERNAME", "BIDNET_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
