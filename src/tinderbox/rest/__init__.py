"""Tinderbox over HTTP, on FastAPI: the knowledge service, and the runtime.

    app = create_app(lambda: KnowledgeService.open("deployment"))     # a knowledge server from a directory
    python -m tinderbox.rest deployment --port 8765

As plugins, the app has sign-in and the routes of whichever of the two a
deployment names: ``knowledge-routes`` over the knowledge service,
``runtime-routes`` over the runtime, ``event-routes`` for the runtime's log
as a stream of server-sent events.  For a page in a browser, ``session``
signs in to a cookie and ``cors`` names the origins that may call the app
(``browser``).

This is a surface.  It takes what a request sent, hands it to the service,
and answers with what the service gave: Pydantic models in and out, so the
OpenAPI document says what there is.  It decides nothing.  What is refused
is refused by the service, and ``errors`` says which status each refusal
is.

Signing in is what FastAPI's guide to security builds: OAuth2's password
form at ``POST /token``, and a bearer token on every other route
(``OAuth2PasswordBearer``).  ``docs/server.md`` has the routes and the
rules.

A plugin adds routes of its own through ``RestApp`` (``plugin.py``): ``Rest``
provides it, and ``WebServer`` serves the app with every plugin's routes.
Signing in is identity's, whatever the routes are over.

It imports the two services, the kernel, and of the pieces their data and
their errors.  Nothing imports it.
"""

from tinderbox.rest.app import app_over, create_app
from tinderbox.rest.browser import CrossSite, NotAnOrigin, Origins, Sessions
from tinderbox.rest.plugin import (
    AppClosing,
    Cors,
    CorsConfig,
    EventRoutes,
    GateConfig,
    GateOf,
    IdentityConfig,
    IdentityOf,
    KnowledgeRoutes,
    MountConfig,
    MountedGroup,
    NotAPath,
    PathTaken,
    Rest,
    RestApp,
    RestConfig,
    RuntimeRoutes,
    Served,
    SessionConfig,
    SessionRoutes,
    TrajectoryRoutes,
    WebServer,
    WebServerConfig,
)

__all__ = [
    "AppClosing",
    "Cors",
    "CorsConfig",
    "CrossSite",
    "EventRoutes",
    "GateConfig",
    "GateOf",
    "IdentityConfig",
    "IdentityOf",
    "KnowledgeRoutes",
    "MountConfig",
    "MountedGroup",
    "NotAPath",
    "NotAnOrigin",
    "PathTaken",
    "Origins",
    "Rest",
    "RestApp",
    "Served",
    "RestConfig",
    "RuntimeRoutes",
    "SessionConfig",
    "SessionRoutes",
    "Sessions",
    "TrajectoryRoutes",
    "WebServer",
    "WebServerConfig",
    "app_over",
    "create_app",
]
