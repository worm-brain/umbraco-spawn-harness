"""sign_in's choice between a cookie session (Umbraco 19+) and the PKCE flow (14-18), with the network faked."""
import json

import pytest

from umbraco_spawn_harness import web
from umbraco_spawn_harness.console import SpawnError
from umbraco_spawn_harness.web import ManagementApi, sign_in

HOST = "https://localhost:44800"


class FakeHttp:
    """Stands in for `web.Http`: answers each request from `routes` by the path it ends with, and records it."""

    routes = {}

    def __init__(self):
        self.sent = []

    def request(self, method, url, *, json_body=None, form=None, headers=None, timeout=60):
        self.sent.append((method, url, dict(headers or {})))
        path = url.split("/api/v1", 1)[1].split("?", 1)[0]
        return self.routes[(method, path)]


@pytest.fixture
def fake_http(monkeypatch):
    """Route `sign_in`'s HTTP calls to FakeHttp; tests set `FakeHttp.routes`."""
    monkeypatch.setattr(web, "Http", FakeHttp)
    return FakeHttp


def _pkce_routes(current_user_status):
    return {
        ("POST", "/security/back-office/login"): (200, {}, ""),
        ("GET", "/user/current"): (current_user_status, {}, ""),
        ("GET", "/security/back-office/authorize"): (302, {"Location": f"{HOST}/umbraco/oauth_complete?code=abc"}, ""),
        ("POST", "/security/back-office/token"): (200, {}, json.dumps({"access_token": "[redacted]"})),
    }


def test_sign_in_returns_a_cookie_session_when_cookies_alone_are_accepted(fake_http):
    fake_http.routes = _pkce_routes(current_user_status=200)

    api = sign_in(HOST, "admin@example.com", "pw")

    assert api.token is None


def test_sign_in_skips_the_pkce_flow_when_cookies_alone_are_accepted(fake_http):
    fake_http.routes = _pkce_routes(current_user_status=200)

    api = sign_in(HOST, "admin@example.com", "pw")

    assert not any("/authorize" in url for _, url, _ in api.http.sent)


def test_sign_in_falls_back_to_pkce_when_cookies_alone_get_401(fake_http):
    fake_http.routes = _pkce_routes(current_user_status=401)

    api = sign_in(HOST, "admin@example.com", "pw")

    assert api.token == "[redacted]"


def test_sign_in_raises_when_the_pkce_authorize_step_returns_no_code(fake_http):
    fake_http.routes = {**_pkce_routes(current_user_status=401),
                        ("GET", "/security/back-office/authorize"): (400, {}, "")}

    with pytest.raises(SpawnError, match="No authorization code returned"):
        sign_in(HOST, "admin@example.com", "pw")


def test_sign_in_raises_when_the_login_is_rejected(fake_http):
    fake_http.routes = {**_pkce_routes(current_user_status=401),
                        ("POST", "/security/back-office/login"): (401, {}, "")}

    with pytest.raises(SpawnError, match="Backoffice login as admin@example.com failed"):
        sign_in(HOST, "admin@example.com", "pw")


def test_cookie_session_sends_no_authorization_header():
    http = FakeHttp()
    http.routes = {("GET", "/user/current"): (200, {}, "{}")}

    ManagementApi(HOST, http, None).request("GET", "/user/current")

    assert "Authorization" not in http.sent[-1][2]


def test_token_session_sends_the_bearer_header():
    http = FakeHttp()
    http.routes = {("GET", "/user/current"): (200, {}, "{}")}

    ManagementApi(HOST, http, "t0k").request("GET", "/user/current")

    assert http.sent[-1][2]["Authorization"] == "Bearer t0k"
