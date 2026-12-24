"""A Garmin outage during login must not look like wrong credentials.

The login flow is undocumented, so these tests also pin that an outage stops
the login where an authentication error did: no further strategy may submit
the password, or request an MFA code, again. Everything is faked in-process.
"""

from unittest.mock import patch

import pytest
import requests

import garminconnect
from garminconnect import client as client_mod
from garminconnect.exceptions import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

_STRATEGIES = (
    "_mobile_login_cffi",
    "_mobile_login_requests",
    "_widget_web_login",
    "_portal_web_login_cffi",
    "_portal_web_login_requests",
)
_WRONG_CODE = {"responseStatus": {"type": "MFA_CODE_INVALID"}}
_DOWN = requests.ConnectionError("<HTTPSConnection at 0x7f4294010>")


class _Resp:
    def __init__(self, status, body=None, text=""):
        self.status_code = status
        self.ok = status < 400
        self.text = text
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("not JSON")
        return self._body


class _Session:
    """Answers POSTs from a list; an exception in it is raised."""

    def __init__(self, *posts):
        self.posts = list(posts)
        self.cookies = []

    def get(self, *args, **kwargs):
        return _Resp(200)

    def post(self, *args, **kwargs):
        answer = self.posts.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _pending(flow, *posts):
    """A client waiting for an MFA code, whose session answers with posts."""
    c = client_mod.Client(verify_login=False)
    c._mfa_flow = flow
    c._mfa_session = _Session(*posts)
    c._mfa_login_params = {}
    c._mfa_post_headers = {}
    c._widget_csrf_token = "csrf"
    c._mfa_pending = True
    return c


@pytest.mark.parametrize(
    "answers",
    [
        (_DOWN, _DOWN),
        (_Resp(403), _Resp(200)),  # block pages, not JSON
        (_Resp(503, {"error": {"status-code": "503"}}), _DOWN),
        (_Resp(429), _DOWN),
    ],
    ids=["down", "block-page", "5xx", "429-and-down"],
)
def test_outage_while_checking_the_mfa_code(answers):
    c = _pending("ios", *answers)
    with pytest.raises(GarminConnectConnectionError) as exc_info:
        c.resume_login({}, "123456")
    assert "0x7f" not in str(exc_info.value)
    assert c._mfa_pending is True  # the same code can be tried again


@pytest.mark.parametrize(
    "answers",
    [
        (_Resp(200, _WRONG_CODE), _DOWN),
        (_DOWN, _Resp(200, _WRONG_CODE)),
        (_Resp(500, _WRONG_CODE), _Resp(500, _WRONG_CODE)),
        (_Resp(401, {"error": {"status-code": "401"}}), _DOWN),
        (_Resp(200, {"new": "format"}), _DOWN),
    ],
    ids=["refused-first", "refused-second", "refused-as-500", "401", "unknown"],
)
def test_refused_or_unknown_answer_is_still_an_auth_error(answers):
    c = _pending("ios", *answers)
    with pytest.raises(GarminConnectAuthenticationError):
        c.resume_login({}, "123456")


@pytest.mark.parametrize(
    ("status", "title", "error"),
    [
        (503, "Service Unavailable", GarminConnectConnectionError),
        (500, "Enter MFA code for login", GarminConnectAuthenticationError),
        (
            500,
            "GARMIN Authentication Application",
            GarminConnectAuthenticationError,
        ),
        (200, "Enter MFA code for login", GarminConnectAuthenticationError),
    ],
)
def test_widget_mfa_answer(status, title, error):
    page = f"<title>{title}</title>"
    c = _pending("widget", _Resp(status, text=page))
    with pytest.raises(error):
        c.resume_login({}, "123456")


def _login_reaching_token_service(token_answer, *, mfa=False):
    """Run Garmin.login() where the password is accepted; return error, tries."""
    g = garminconnect.Garmin("e@x.com", "pw", prompt_mfa=lambda: "123456")
    c = g.client
    tried = []
    ok = {"responseStatus": {"type": "SUCCESSFUL"}, "serviceTicketId": "ST-1"}

    def strategy(name):
        def run(*_args):
            tried.append(name)
            if mfa:
                c._mfa_flow = "ios"
                c._mfa_session = _Session(_Resp(200, ok))
                raise client_mod._MFARequired()
            c._establish_session("ST-1", sess=_Session())

        return run

    token = {
        "side_effect"
        if isinstance(token_answer, Exception)
        else "return_value": token_answer
    }
    with (
        patch.multiple(c, **{name: strategy(name) for name in _STRATEGIES}),
        patch.object(c, "_http_post", **token),
        pytest.raises(Exception) as exc_info,  # noqa: PT011
    ):
        g.login()
    return exc_info.value, tried


@pytest.mark.parametrize("mfa", [False, True], ids=["password", "mfa"])
@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (_Resp(503), GarminConnectConnectionError),
        (_Resp(200), GarminConnectConnectionError),
        (_DOWN, GarminConnectConnectionError),
        (_Resp(429), GarminConnectTooManyRequestsError),
        (_Resp(400), GarminConnectAuthenticationError),
    ],
    ids=["503", "unreadable", "down", "429", "refused"],
)
def test_token_service_failure_stops_the_login(answer, error, mfa):
    """One login attempt only, whatever the reason the token wasn't issued."""
    raised, tried = _login_reaching_token_service(answer, mfa=mfa)
    assert type(raised) is error
    assert tried == ["_mobile_login_cffi"]


def test_token_service_outage_stops_the_fingerprint_rotation():
    """Each TLS fingerprint would submit the password again."""
    c = client_mod.Client(verify_login=False)
    logins = []

    def do_login(sess, _email, _password):
        logins.append(sess)
        c._establish_session("ST-1", sess=_Session())

    with (
        patch.object(client_mod, "HAS_CFFI", True),
        patch.object(client_mod, "cffi_requests", create=True),
        patch.object(c, "_http_post", return_value=_Resp(503)),
        pytest.raises(GarminConnectConnectionError),
    ):
        c._login_with_impersonations("x", ("a", "b", "c"), do_login, "e", "p")
    assert len(logins) == 1


def test_widget_mfa_connection_error():
    c = _pending("widget", _DOWN)
    with pytest.raises(GarminConnectConnectionError, match="could not check") as exc:
        c.resume_login({}, "123456")
    assert "0x7f" not in str(exc.value)


def test_block_page_with_401_is_not_a_refused_login():
    """login() searches messages for status codes; an outage must survive that."""
    g = garminconnect.Garmin("e@x.com", "pw", prompt_mfa=lambda: "123456")
    c = g.client

    def strategy(*_args):
        c._mfa_flow = "ios"
        c._mfa_session = _Session(_Resp(401), _DOWN)
        raise client_mod._MFARequired()

    with (
        patch.object(c, "_mobile_login_cffi", strategy),
        pytest.raises(GarminConnectConnectionError, match="HTTP 401 non-JSON"),
    ):
        g.login()


def test_token_service_and_fallback_down_submit_the_password_once():
    g = garminconnect.Garmin("e@x.com", "pw")
    c = g.client
    tried = []

    class Down(_Session):
        def get(self, *args, **kwargs):
            raise requests.ConnectionError("down")

    def strategy(*_args):
        tried.append(1)
        c._establish_session("ST-1", sess=Down())

    with (
        patch.multiple(c, **dict.fromkeys(_STRATEGIES, strategy)),
        patch.object(c, "_http_post", return_value=_Resp(503)),
        pytest.raises(GarminConnectConnectionError),
    ):
        g.login()
    assert len(tried) == 1
