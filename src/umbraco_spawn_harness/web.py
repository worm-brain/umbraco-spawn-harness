"""HTTPS with cookies and no automatic redirects (no `curl`), and an admin Management API session."""
import base64
import hashlib
import http.cookiejar
import json
import secrets
import ssl
import urllib.error
import urllib.parse
import urllib.request

from .console import SpawnError

# Spawned sites use the ASP.NET Core dev certificate; skip verification rather than depend on the trust store.
INSECURE = ssl._create_unverified_context()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # surface 3xx to the caller, who needs the Location header


class Http:
    """A tiny cookie-keeping HTTPS client (a replacement for `curl -k -c jar -b jar`).

    Redirects are not followed, so the caller can read `Location` (the OAuth authorize step needs it).
    """

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar),
                                                  urllib.request.HTTPSHandler(context=INSECURE), _NoRedirect())

    def request(self, method, url, *, json_body=None, form=None, headers=None, timeout=60):
        """Send a request and return `(status, headers, body text)`. HTTP error statuses are returned, not raised.

        :param method: the HTTP method.
        :param url: the absolute URL.
        :param json_body: an object to send as JSON.
        :param form: a dict to send as `application/x-www-form-urlencoded`.
        :param headers: extra request headers.
        :param timeout: seconds before giving up.
        :returns: a tuple of the status code, the response headers and the decoded body.
        :raises urllib.error.URLError: when the server can't be reached.
        """
        data, hdrs = None, dict(headers or {})
        if json_body is not None:
            data, hdrs["Content-Type"] = json.dumps(json_body).encode(), "application/json"
        elif form is not None:
            data, hdrs["Content-Type"] = urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with self.opener.open(req, timeout=timeout) as r:
                return r.status, r.headers, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read().decode("utf-8", "replace")


def get_text(url, timeout=30):
    """GET a URL (TLS unverified) and return `(status, body)`; HTTP errors are returned, not raised.

    :param url: the absolute URL.
    :param timeout: seconds before giving up.
    :returns: the status code and the decoded body.
    :raises urllib.error.URLError: when the server can't be reached.
    """
    status, _, body = Http().request("GET", url, timeout=timeout)
    return status, body


def pkce_pair():
    """Make an OAuth PKCE verifier and its S256 challenge.

    :returns: `(verifier, challenge)`.
    """
    verifier = secrets.token_hex(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class ManagementApi:
    """The Management API (`/umbraco/management/api/v1`) of one site, signed in as a backoffice user.

    Create one with `sign_in` (or `Site.admin_session()`). Paths are relative to the API root, e.g. `/user/current`.

    :param host: the site's base URL, e.g. `https://localhost:44800`.
    :param http: the `Http` client holding the session cookies.
    :param token: the bearer access token, or None for a cookie session (Umbraco 19+), where the session
        cookies alone authenticate and no Authorization header is sent.
    """

    def __init__(self, host, http, token):
        self.host = host
        self.base = f"{host}/umbraco/management/api/v1"
        self.http = http
        self.token = token

    def request(self, method, path, *, json_body=None, form=None, headers=None, timeout=60):
        """Send an authenticated request and return `(status, headers, body text)`, as `Http.request` does.

        :param method: the HTTP method.
        :param path: the path below the API root, e.g. `/user-group?take=100`.
        :param json_body: an object to send as JSON.
        :param form: a dict to send form-encoded.
        :param headers: extra request headers.
        :param timeout: seconds before giving up.
        :returns: a tuple of the status code, the response headers and the decoded body.
        :raises urllib.error.URLError: when the server can't be reached.
        """
        # A cookie session (token None) must not send a Bearer header; the cookie jar authenticates it.
        hdrs = {"Authorization": f"Bearer {self.token}"} if self.token is not None else {}
        hdrs.update(headers or {})
        return self.http.request(method, self.base + path, json_body=json_body, form=form, headers=hdrs, timeout=timeout)

    def json(self, method, path, **kw):
        """Send an authenticated request and return the parsed JSON body (None for an empty body).

        :param method: the HTTP method.
        :param path: the path below the API root.
        :param kw: `json_body`, `form`, `headers` or `timeout`, as for `request`.
        :returns: the parsed body.
        :raises SpawnError: when the response status is 400 or above.
        """
        status, _, body = self.request(method, path, **kw)
        if status >= 400:
            raise SpawnError(f"{method} {path} failed (HTTP {status}): {body[:300]}")
        return json.loads(body) if body.strip() else None


def sign_in(host, email, password):
    """Sign in to a site's backoffice and return a Management API session for that user.

    Logs in with the backoffice login endpoint, then probes `GET /user/current` with cookies only:

    - 200 (Umbraco 19+): the login cookie is already a Management API session, so the result is a
      cookie session (`token` None, no Authorization header). The PKCE authorize step returns 400 there.
    - anything else (Umbraco 14-18): runs the backoffice's own authorization-code + PKCE flow (client
      `umbraco-back-office`). From v17 the code and tokens are kept in secure cookies and the JSON carries
      "[redacted]" placeholders, so whatever is returned is passed straight back as the Bearer token and
      the cookie jar does the rest (older versions get real values).

    Needs Umbraco 14+ (the Management API).

    :param host: the site's base URL.
    :param email: the user's login (email).
    :param password: the user's password.
    :returns: a signed-in `ManagementApi` (a cookie session on 19+, a Bearer one before).
    :raises SpawnError: when any step of the sign-in fails.
    """
    api = f"{host}/umbraco/management/api/v1"
    web = Http()

    status, _, _ = web.request("POST", f"{api}/security/back-office/login",
                               json_body={"username": email, "password": password})
    if status >= 400:
        raise SpawnError(f"Backoffice login as {email} failed (HTTP {status}).")

    # Umbraco 19+ accepts the login cookie on the Management API directly; earlier versions answer 401.
    status, _, _ = web.request("GET", f"{api}/user/current")
    if status == 200:
        return ManagementApi(host, web, None)

    verifier, challenge = pkce_pair()
    redirect = f"{host}/umbraco/oauth_complete"
    query = urllib.parse.urlencode({"client_id": "umbraco-back-office", "response_type": "code", "redirect_uri": redirect,
                                    "code_challenge": challenge, "code_challenge_method": "S256", "scope": "offline_access"})
    status, headers, _ = web.request("GET", f"{api}/security/back-office/authorize?{query}")
    location = headers.get("Location") or ""
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query).get("code", [""])[0]
    if not code:
        raise SpawnError(f"No authorization code returned (HTTP {status}, redirect: {location or 'none'}).")

    status, _, body = web.request("POST", f"{api}/security/back-office/token", form={
        "grant_type": "authorization_code", "client_id": "umbraco-back-office", "redirect_uri": redirect,
        "code": code, "code_verifier": verifier})
    token = json.loads(body).get("access_token") if status == 200 else None
    if not token:
        raise SpawnError(f"Token exchange failed (HTTP {status}).")
    return ManagementApi(host, web, token)
