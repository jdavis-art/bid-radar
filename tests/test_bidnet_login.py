"""The sign-in walk, against scripted pages. No network, no real account."""
import pytest

from bid_radar.sources import bidnet
from bid_radar.sources.base import NeedsCookie
from bid_radar.sources.bidnet import BidNetSource, SignInRejected, page_forms, sign_in

BASE = "https://bids.example"
IDP = "https://idp.example/profile/SAML2/POST/SSO"

SAML_REQUEST_PAGE = f"""<html><head><title>No javascript</title></head><body>
<form action="{IDP.replace(':', '&#x3a;').replace('/', '&#x2f;')}" method="post">
<input type="hidden" name="SAMLRequest" value="REQ123"/><input type="hidden" name="language" value="en"/>
<noscript><input type="submit" value="Continue"/></noscript></form></body></html>"""

LOGIN_PAGE = """<html><head><title>SSO Login</title></head><body>
<form id="loginForm" action="/profile/SAML2/POST/SSO?execution=e1s1" method="post">
<input name="j_username" type="text"/><input type="password" name="j_password"/>
<input type="hidden" name="serviceName" value="svc"/><input type="hidden" name="_eventId_proceed" value=""/>
<input type="checkbox" name="rememberMe" value="on"/>
</form></body></html>"""

SAML_RESPONSE_PAGE = f"""<html><body><form action="{BASE}/saml/acs" method="post">
<input type="hidden" name="SAMLResponse" value="RESP456"/><input type="hidden" name="RelayState" value="rs"/>
</form></body></html>"""

SEARCH_PAGE = """<html><body><select id="selectedSavedSearch"><option value="">-- pick --</option>
<option value="111">All Housing</option></select><p>1 - 1 of 1 results</p></body></html>"""

EXTRA_STEP_PAGE = "<html><body><h1>Enter the code we sent you</h1><form action='/otp'><input name='code'/></form></body></html>"


class Resp:
    def __init__(self, url, text, status=200):
        self.url, self.text, self.content, self.status_code = url, text, text.encode("utf-8"), status

    def raise_for_status(self):
        pass


class Session:
    """Answers each request from a script and records what was sent."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.headers = {}

    def _next(self, method, url, data=None):
        self.calls.append((method, url, dict(data or {})))
        return self.script.pop(0)

    def get(self, url, **kw):
        return self._next("GET", url)

    def post(self, url, data=None, **kw):
        return self._next("POST", url, data)


def happy_script():
    return [Resp(BASE + bidnet.SEARCH_PATH, SAML_REQUEST_PAGE), Resp(IDP, LOGIN_PAGE),
            Resp(IDP + "?execution=e1s1", SAML_RESPONSE_PAGE), Resp(BASE + bidnet.SEARCH_PATH, SEARCH_PAGE)]


def test_page_forms_unescapes_the_action_and_skips_unchecked_boxes():
    forms = page_forms(Resp(BASE + "/x", SAML_REQUEST_PAGE))
    assert forms == [(IDP, {"SAMLRequest": "REQ123", "language": "en"})]
    login = page_forms(Resp(IDP, LOGIN_PAGE))[0]
    assert login[0] == "https://idp.example/profile/SAML2/POST/SSO?execution=e1s1"
    assert "rememberMe" not in login[1] and login[1]["serviceName"] == "svc"


def test_sign_in_walks_request_login_response():
    s = Session(happy_script())
    last = sign_in(s, BASE, "user@example.org", "s3cret")
    assert "selectedSavedSearch" in last.text
    assert [c[0] for c in s.calls] == ["GET", "POST", "POST", "POST"]
    assert s.calls[1][1] == IDP and s.calls[1][2]["SAMLRequest"] == "REQ123"
    sent = s.calls[2][2]
    assert sent["j_username"] == "user@example.org" and sent["j_password"] == "s3cret"
    assert sent["serviceName"] == "svc" and "_eventId_proceed" in sent
    assert s.calls[3][1] == BASE + "/saml/acs" and s.calls[3][2]["SAMLResponse"] == "RESP456"


REJECTED_PAGE = LOGIN_PAGE.replace(
    "<body>", '<body><div class="message-panel-container error"><p>The username user@example.org or '
              "password you entered is incorrect.</p></div>")


def rejected_script():
    return [Resp(BASE + bidnet.SEARCH_PATH, SAML_REQUEST_PAGE), Resp(IDP, LOGIN_PAGE), Resp(IDP, REJECTED_PAGE)]


def test_rejected_sign_in_carries_the_sites_notice_without_leaking_the_sign_in():
    s = Session(rejected_script())
    with pytest.raises(SignInRejected) as e:
        sign_in(s, BASE, "user@example.org", "s3cret")
    assert isinstance(e.value, NeedsCookie)                  # the sweep still reports needs_cookie
    assert "rejected" in str(e.value) and "password you entered is incorrect" in e.value.notice
    assert "s3cret" not in str(e.value) and "user@example.org" not in str(e.value)   # even when the site echoes it
    assert len(s.calls) == 3      # the credentials are posted once, never retried


def test_a_rejected_stored_sign_in_is_not_posted_again(monkeypatch, tmp_path):
    sessions = []

    def new_session():
        sessions.append(Session(rejected_script()))
        return sessions[-1]

    monkeypatch.setattr(bidnet, "get_login", lambda prefix, target: ("user@example.org", "s3cret"))
    monkeypatch.setattr(bidnet.requests, "Session", new_session)
    cfg = {"base_url": BASE, "cookie_file": str(tmp_path / "missing.txt"), "pause_seconds": 0}
    with pytest.raises(SignInRejected):
        BidNetSource(cfg)._s()
    marker = bidnet.rejection_marker(bidnet.DEFAULT_CREDENTIAL_TARGET)
    assert marker.exists() and "s3cret" not in marker.read_text(encoding="utf-8")
    with pytest.raises(NeedsCookie) as e:                    # the next run: no request leaves at all
        BidNetSource(cfg)._s()
    assert "not being retried" in str(e.value) and sessions[1].calls == []
    marker.unlink()                                          # what a successful `login` does
    with pytest.raises(SignInRejected):
        BidNetSource(cfg)._s()
    assert len(sessions[2].calls) == 3


def test_a_sign_in_passed_in_is_tried_as_given_and_leaves_no_marker(monkeypatch, tmp_path):
    """`bid-radar login` tests what was typed: the store is not read and a failure writes no marker."""
    s = Session(rejected_script())
    monkeypatch.setattr(bidnet, "get_login", lambda prefix, target: (_ for _ in ()).throw(AssertionError("store read")))
    monkeypatch.setattr(bidnet.requests, "Session", lambda: s)
    cfg = {"base_url": BASE, "cookie_file": str(tmp_path / "missing.txt"), "pause_seconds": 0}
    with pytest.raises(SignInRejected):
        BidNetSource(cfg, login=("user@example.org", "s3cret"))._s()
    assert s.calls[2][2]["j_password"] == "s3cret"
    assert not bidnet.rejection_marker(bidnet.DEFAULT_CREDENTIAL_TARGET).exists()


def test_source_prefers_the_stored_sign_in(monkeypatch, tmp_path):
    s = Session(happy_script() + [Resp(BASE + bidnet.SEARCH_PATH, SEARCH_PAGE)])
    monkeypatch.setattr(bidnet, "get_login", lambda prefix, target: ("user@example.org", "s3cret"))
    monkeypatch.setattr(bidnet.requests, "Session", lambda: s)
    src = BidNetSource({"base_url": BASE, "cookie_file": str(tmp_path / "missing.txt"), "pause_seconds": 0})
    assert src.healthcheck() == "ok"
    assert src.auth == "sign-in" and "Cookie" not in s.headers


def test_source_reports_an_extra_step_after_sign_in(monkeypatch, tmp_path):
    def extra_step_session():
        return Session(happy_script()[:3] + [Resp(BASE + "/otp", EXTRA_STEP_PAGE)])

    monkeypatch.setattr(bidnet, "get_login", lambda prefix, target: ("user@example.org", "s3cret"))
    monkeypatch.setattr(bidnet.requests, "Session", extra_step_session)
    cfg = {"base_url": BASE, "cookie_file": str(tmp_path / "missing.txt"), "pause_seconds": 0}
    assert BidNetSource(cfg).healthcheck() == "needs_cookie"
    with pytest.raises(NeedsCookie) as e:
        BidNetSource(cfg)._s()
    assert "extra step" in str(e.value)
    assert "s3cret" not in str(e.value) and "user@example.org" not in str(e.value)


def test_source_falls_back_to_the_cookie_file(monkeypatch, tmp_path):
    cookie = tmp_path / "curl.txt"
    cookie.write_text("curl 'https://bids.example/x' -H 'cookie: JSESSIONID=abc; other=def'", encoding="utf-8")
    monkeypatch.setattr(bidnet, "get_login", lambda prefix, target: None)
    src = BidNetSource({"base_url": BASE, "cookie_file": str(cookie), "pause_seconds": 0})
    assert src._s().headers["Cookie"] == "JSESSIONID=abc; other=def"
    assert src.auth == "cookie"


def test_no_sign_in_and_no_cookie_names_the_fix(monkeypatch, tmp_path):
    monkeypatch.setattr(bidnet, "get_login", lambda prefix, target: None)
    src = BidNetSource({"base_url": BASE, "cookie_file": str(tmp_path / "missing.txt"), "pause_seconds": 0})
    assert src.healthcheck() == "needs_cookie"
    with pytest.raises(NeedsCookie) as e:
        src._s()
    assert "bid-radar login bidnet" in str(e.value)
