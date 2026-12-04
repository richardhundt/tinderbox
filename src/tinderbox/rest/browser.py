"""The app for a page in a browser: which origins may call it, and a
session in a cookie.

    - id: cors
      name: cors
      config:
        origins: ["http://localhost:5173"]     # the pages that may call the app from another origin
    - id: session
      name: session                            # POST /session, DELETE /session, and the cookie

A page signs in at ``POST /session`` and gets the token of ``POST /token``
in a cookie that it cannot read.  The browser then sends the cookie with
each request, also with the one of an ``EventSource``, which can send no
header.  A request with an ``Authorization`` header is signed by the
header, as before.

A browser sends a cookie whoever wrote the page, so a write by cookie is
taken only from a page of the app's own origin or of an origin that the
deployment names (``Sessions.trusted``).  This is the one thing that is
refused here and not by a service: it is about a header of HTTP, and no
service knows of a cookie.

Nothing here knows a route.  ``session`` has the two routes, ``deps`` reads
the token of a request through this, and ``plugin`` has the two plugins.
"""

from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.responses import Response

from tinderbox.identity import Token

COOKIE = "tinderbox_session"
"""The name of the cookie of a session.  A browser keeps cookies by host
and not by port: two deployments on one host take two names."""

READS = frozenset({"GET", "HEAD", "OPTIONS"})
"""The methods that change nothing.  A request of one is not asked where
its page is from: what it answers, another origin's page cannot read."""


class NotAnOrigin(ValueError):
    """What was named is not an origin: a scheme, a host and a port."""


class CrossSite(PermissionError):
    """A write came with the cookie of a session from a page of an origin
    that the app does not trust."""


def origin(text: str) -> str:
    """*text* as an origin, in the form that a browser sends one in:
    ``http://localhost:5173``.  A path, a ``*`` and what has no scheme are
    refused: a browser's ``Origin`` is never equal to one of them."""
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or parts.netloc == "" or parts.path or parts.query or parts.fragment or "*" in text:
        raise NotAnOrigin(f"'{text}' is not an origin: an origin is a scheme, a host and a port and nothing after, as 'http://localhost:5173' is")
    return f"{parts.scheme}://{parts.netloc}".lower()


class Origins:
    """The origins whose pages may call the app from a browser, besides
    its own.  ``cors`` shares the ones of its settings with the app."""

    def __init__(self, origins: Iterable[str]) -> None:
        self.origins = tuple(origin(one) for one in origins)

    def __contains__(self, given: object) -> bool:
        return isinstance(given, str) and given.lower() in self.origins


class Sessions:
    """The session of a browser: the token of a principal in a cookie.

    A subclass can change a step: ``trusted`` says whether a write may
    come by cookie from where it came, and ``keep`` writes the cookie.
    """

    def __init__(self, cookie: str = COOKIE) -> None:
        self.cookie = cookie

    def token(self, request: Request) -> str | None:
        """The token in the cookie of *request*, or ``None`` when it has
        no cookie.  A write from a page that is not trusted is
        ``CrossSite``."""
        kept = request.cookies.get(self.cookie)
        if kept is None:
            return None
        self.check(request)
        return kept

    def check(self, request: Request) -> None:
        """Refuse a write that came from a page which is not trusted."""
        if request.method not in READS and not self.trusted(request):
            raise CrossSite(f"a {request.method} with the cookie of a session came from a page of {request.headers.get('origin') or 'another site'}, which this deployment does not name")

    def trusted(self, request: Request) -> bool:
        """Whether *request* came from a page of the app's own origin, or
        of an origin that the deployment names, or from no page at all.

        A browser says where a request is from in ``Sec-Fetch-Site``, and
        an older one in ``Origin``, which is held against ``Host``.  A
        request with neither was not sent by a browser: nothing made it
        send the cookie but its own program."""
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
        read it, another site's page does not send it, it ends when the
        token does, and it goes over HTTPS only when it came over HTTPS.
        It is a cookie of the path that the app is served under, so that
        a browser sends it to this app and to no app beside it."""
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
        """Have the browser drop the cookie."""
        response.delete_cookie(self.cookie, path=self.path(request), httponly=True, samesite="strict", secure=request.url.scheme == "https")

    @staticmethod
    def path(request: Request) -> str:
        """The path that the app of *request* is served under: ``/`` at
        the top, and ``/acme`` for an app that is mounted there."""
        return request.scope.get("root_path") or "/"
