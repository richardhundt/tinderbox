"""Browser client support: CORS origin allowlists and HttpOnly cookie sessions.

Plugin configuration example::

    - id: cors
      name: cors
      config:
        origins: ["http://localhost:5173"]     # allowed cross-origin browser frontends
    - id: session
      name: session                            # POST /session, DELETE /session, and cookie auth

A browser frontend signs in at ``POST /session`` and receives the bearer token
in an ``HttpOnly`` cookie inaccessible to JavaScript. The browser attaches the
cookie automatically to subsequent requests—including ``EventSource`` streams,
which cannot send custom headers. Requests with an ``Authorization`` header
continue to authenticate via that header.

Because browsers attach cookies to cross-site requests, cookie-authenticated
writes are accepted only from the app's own origin or from origins configured
in ``Origins`` (``Sessions.is_trusted_origin``). This CSRF check is the only refusal
enforced by the HTTP surface itself, as backend services have no knowledge of
cookies or HTTP headers.

Routes live in ``session``, token extraction runs through ``deps``, and the
``cors`` and ``session`` plugins are defined in ``plugin``.
"""

from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.responses import Response

from tinderbox.identity import Token

COOKIE = "tinderbox_session"
"""Default session cookie name.

Browsers scope cookies by host rather than port, so multiple deployments on
the same host must configure distinct cookie names.
"""

READS = frozenset({"GET", "HEAD", "OPTIONS"})
"""Safe HTTP methods exempt from cross-site origin checks.

Cross-origin pages cannot read responses to these methods without CORS
permission.
"""


class InvalidOriginError(ValueError):
    """Raised when a configured origin is not a bare ``scheme://host[:port]``."""


class CrossSiteRequestError(PermissionError):
    """Raised when a cookie-authenticated write arrives from an untrusted origin."""


def origin(text: str) -> str:
    """Validate and normalize an origin string to browser ``Origin`` format.

    Args:
        text: Candidate origin such as ``http://localhost:5173``.

    Returns:
        Normalized lowercase ``scheme://netloc`` string.

    Raises:
        InvalidOriginError: If ``text`` lacks an ``http``/``https`` scheme or host,
            contains a wildcard ``*``, or includes a path, query, or fragment.
    """
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or parts.netloc == "" or parts.path or parts.query or parts.fragment or "*" in text:
        raise InvalidOriginError(f"'{text}' is not an origin: an origin is a scheme, a host and a port and nothing after, as 'http://localhost:5173' is")
    return f"{parts.scheme}://{parts.netloc}".lower()


class Origins:
    """Allowlist of cross-origin browser frontends permitted to call the app.

    Populated and shared on app state by the ``cors`` plugin.

    Args:
        origins: Iterable of origin strings validated via :func:`origin`.
    """

    def __init__(self, origins: Iterable[str]) -> None:
        self.origins = tuple(origin(one) for one in origins)

    def __contains__(self, value: object) -> bool:
        return isinstance(value, str) and value.lower() in self.origins


class Sessions:
    """Browser session cookie manager storing a principal's bearer token.

    Args:
        cookie: Cookie name used for storing the session token.

    Subclass hooks:
        * :meth:`is_trusted_origin`: Override to customize CSRF origin verification.
        * :meth:`set_cookie`: Override to customize cookie attributes when signing in.
    """

    def __init__(self, cookie: str = COOKIE) -> None:
        self.cookie = cookie

    def token(self, request: Request) -> str | None:
        """Extract the session token from ``request``'s cookies, if present.

        Args:
            request: Incoming HTTP request.

        Returns:
            The token string, or ``None`` if the session cookie is absent.

        Raises:
            CrossSiteRequestError: If ``request`` is a state-changing method from an
                untrusted origin.
        """
        kept = request.cookies.get(self.cookie)
        if kept is None:
            return None
        self.require_trusted_origin(request)
        return kept

    def require_trusted_origin(self, request: Request) -> None:
        """Verify that a state-changing request originates from a trusted site.

        Raises:
            CrossSiteRequestError: If ``request.method`` is not in ``READS`` and
                :meth:`is_trusted_origin` returns ``False``.
        """
        if request.method not in READS and not self.is_trusted_origin(request):
            raise CrossSiteRequestError(f"a {request.method} with the cookie of a session came from a page of {request.headers.get('origin') or 'another site'}, which this deployment does not name")

    def is_trusted_origin(self, request: Request) -> bool:
        """Return whether ``request`` comes from a trusted origin or non-browser client.

        Checks the configured ``Origins`` allowlist first, then
        ``Sec-Fetch-Site`` (accepting ``same-origin`` and ``none``), and falls
        back to comparing ``Origin``'s host against ``Host`` for older browsers.
        Requests lacking both ``Sec-Fetch-Site`` and ``Origin`` are treated as
        non-browser clients and allowed.
        """
        said = request.headers.get("origin")
        named = request.app.state.services.get(Origins)
        if said is not None and named is not None and said in named:
            return True
        site = request.headers.get("sec-fetch-site")
        if site is not None:
            return site in ("same-origin", "none")
        if said is not None:
            return urlsplit(said).netloc == request.headers.get("host")
        return True

    def set_cookie(self, response: Response, request: Request, token: Token, now: float) -> None:
        """Set the ``HttpOnly``, ``SameSite=strict`` session cookie on ``response``.

        Sets ``max_age`` from ``token.expires - now``, marks the cookie
        ``Secure`` if ``request`` arrived over HTTPS, and scopes ``path`` to
        the app's mount path so sibling mounted apps do not receive it.
        """
        response.set_cookie(
            self.cookie,
            token.text,
            max_age=max(0, round(token.expires - now)),
            path=self.path(request),
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )

    def clear_cookie(self, response: Response, request: Request) -> None:
        """Instruct the browser to delete the session cookie."""
        response.delete_cookie(self.cookie, path=self.path(request), httponly=True, samesite="strict", secure=request.url.scheme == "https")

    @staticmethod
    def path(request: Request) -> str:
        """Return the app's mount path for cookie scoping (``/`` at root, or e.g. ``/acme``)."""
        return request.scope.get("root_path") or "/"
