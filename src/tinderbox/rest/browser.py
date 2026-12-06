"""The app for a page in a browser: which origins may call the app, and a
session in a cookie.

    - id: cors
      name: cors
      config:
        origins: ["http://localhost:5173"]     # the pages that may call the app from another origin
    - id: session
      name: session                            # POST /session, DELETE /session, and the cookie

A page signs in at ``POST /session`` and receives the token of ``POST
/token`` in a cookie that the page cannot read.  The browser then sends the
cookie with each request, including the request of an ``EventSource``,
which cannot send a header.  A request with an ``Authorization`` header is
signed by the header, as before.

A browser sends a cookie with a request from any page, whoever wrote the
page.  So the app accepts a write that carries the cookie only from a page
of the app's own origin or of an origin that the deployment names
(``Sessions.trusted``).  This is the only refusal that the surface makes
itself rather than a service, because it concerns an HTTP header, and no
service knows about cookies.

This module does not define any route.  The module ``session`` has the two
routes, ``deps`` reads a request's token through this module, and
``plugin`` has the two plugins.
"""

from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.responses import Response

from tinderbox.identity import Token

COOKIE = "tinderbox_session"
"""The name of a session's cookie.  A browser keeps cookies by host and not
by port, so two deployments on one host must use two names."""

READS = frozenset({"GET", "HEAD", "OPTIONS"})
"""The methods that do not change anything.  The app does not check which
page sent a request with one of these methods, because another origin's
page cannot read the response."""


class NotAnOrigin(ValueError):
    """The text that was named is not an origin, which is a scheme, a host
    and a port."""


class CrossSite(PermissionError):
    """A write came with the cookie of a session from a page of an origin
    that the app does not trust."""


def origin(text: str) -> str:
    """Return *text* as an origin, in the form in which a browser sends
    one: ``http://localhost:5173``.  Raise ``NotAnOrigin`` for a path, a
    ``*`` or a text without a scheme, because a browser's ``Origin`` is
    never equal to one of them."""
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or parts.netloc == "" or parts.path or parts.query or parts.fragment or "*" in text:
        raise NotAnOrigin(f"'{text}' is not an origin: an origin is a scheme, a host and a port and nothing after, as 'http://localhost:5173' is")
    return f"{parts.scheme}://{parts.netloc}".lower()


class Origins:
    """The origins, besides the app's own, whose pages may call the app
    from a browser.  The plugin ``cors`` shares the origins in its settings
    with the app."""

    def __init__(self, origins: Iterable[str]) -> None:
        self.origins = tuple(origin(one) for one in origins)

    def __contains__(self, given: object) -> bool:
        return isinstance(given, str) and given.lower() in self.origins


class Sessions:
    """A browser's session: a principal's token in a cookie.

    A subclass can override a step.  ``trusted`` decides whether a write
    may come by cookie from the page that sent it, and ``keep`` writes the
    cookie.
    """

    def __init__(self, cookie: str = COOKIE) -> None:
        self.cookie = cookie

    def token(self, request: Request) -> str | None:
        """Return the token in the cookie of *request*, or ``None`` when the
        request has no cookie.  Raise ``CrossSite`` for a write from a page
        that is not trusted."""
        kept = request.cookies.get(self.cookie)
        if kept is None:
            return None
        self.check(request)
        return kept

    def check(self, request: Request) -> None:
        """Raise ``CrossSite`` for a write that came from a page that is
        not trusted."""
        if request.method not in READS and not self.trusted(request):
            raise CrossSite(f"a {request.method} with the cookie of a session came from a page of {request.headers.get('origin') or 'another site'}, which this deployment does not name")

    def trusted(self, request: Request) -> bool:
        """Return whether *request* came from a page of the app's own
        origin, from a page of an origin that the deployment names, or from
        no page at all.

        A browser states where a request comes from in ``Sec-Fetch-Site``.
        An older browser states it in ``Origin``, which this method compares
        with ``Host``.  A request with neither header was not sent by a
        browser, so only the request's own program chose to send the
        cookie."""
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

    def keep(self, response: Response, request: Request, token: Token, now: float) -> None:
        """Write the cookie of *token* into *response*.  A page cannot
        read the cookie, another site's page does not send it, and it
        expires when the token does.  When *request* came over HTTPS, the
        browser sends the cookie only over HTTPS.  The cookie's path is the
        path that the app is served under, so a browser sends it to this
        app and not to any app beside it."""
        response.set_cookie(
            self.cookie,
            token.text,
            max_age=max(0, round(token.expires - now)),
            path=self.path(request),
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )

    def forget(self, response: Response, request: Request) -> None:
        """Make the browser drop the cookie."""
        response.delete_cookie(self.cookie, path=self.path(request), httponly=True, samesite="strict", secure=request.url.scheme == "https")

    @staticmethod
    def path(request: Request) -> str:
        """Return the path that the app of *request* is served under:
        ``/`` for the app at the top, and ``/acme`` for an app that is
        mounted at ``/acme``."""
        return request.scope.get("root_path") or "/"
