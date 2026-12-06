"""Tinderbox over HTTP, on FastAPI: the knowledge service, and the runtime.

    app = create_app(lambda: KnowledgeService.open("deployment"))     # a knowledge server from a directory
    python -m tinderbox.rest deployment --port 8765

When the app is built from plugins, it has sign-in and the routes of
whichever of the two services a deployment names: ``knowledge-routes`` over
the knowledge service, ``runtime-routes`` over the runtime, and
``event-routes`` for the runtime's log as a stream of server-sent events.
For a page in a browser, ``session`` signs in to a cookie, and ``cors``
names the origins that may call the app (module ``browser``).

This package is a surface.  It passes what a request sent to the service
and returns the service's result as the response.  Requests and responses
are Pydantic models, so the OpenAPI document describes every route.  The
surface does not decide anything.  The service refuses what is refused, and
the module ``errors`` maps each refusal to its HTTP status.

Sign-in is what FastAPI's guide to security builds: OAuth2's password form
at ``POST /token``, and a bearer token on every other route
(``OAuth2PasswordBearer``).  ``docs/server.md`` has the routes and the
rules.

A plugin adds its own routes through ``RestApp`` (``plugin.py``).  ``Rest``
provides the ``RestApp``, and ``WebServer`` serves the app with every
plugin's routes.  Identity owns sign-in, whichever service the routes are
over.

This package imports the two services, the kernel, and the pieces' data and
errors.  No other package imports it.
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
