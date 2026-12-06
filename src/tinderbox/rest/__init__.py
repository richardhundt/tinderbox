"""FastAPI HTTP surface for the Tinderbox knowledge service and runtime.

Quickstart::

    app = create_app(lambda: KnowledgeService.open("deployment"))
    # Or from the command line:
    # python -m tinderbox.rest deployment --port 8765

When assembled from plugins, the application includes authentication and the
route groups configured by the deployment: ``knowledge-routes`` for the
knowledge service, ``runtime-routes`` for the runtime, ``event-routes`` for
streaming the runtime log over Server-Sent Events (SSE), and
``trajectory-routes`` for agent trajectories. For browser clients, ``session``
provides cookie-based sign-in and ``cors`` configures allowed cross-origin
callers (see ``tinderbox.rest.browser``).

Architecture and boundaries:
    This package is a thin HTTP transport surface. It forwards request payloads
    to the underlying services and serializes results via Pydantic models so
    that every endpoint is described in the OpenAPI schema. It performs no
    domain or authorization decisions of its own (other than CSRF origin checks
    for session cookies); services raise domain errors and ``errors`` maps each
    exception to its HTTP status code.

    Authentication follows FastAPI's OAuth2 password flow: ``POST /token``
    issues a bearer token, and all other routes require it via
    ``OAuth2PasswordBearer``. See ``docs/server.md`` for route contracts and
    rules.

    Plugins register routes through ``RestApp`` (``plugin.py``). ``Rest``
    provides the ``RestApp`` instance, ``WebServer`` serves it, and
    ``Identity`` owns authentication regardless of which services are mounted.

    This package imports the knowledge and runtime services, the firebox
    kernel, and their domain models and exceptions. No other package imports
    ``tinderbox.rest``.
"""

from tinderbox.rest.app import app_over, create_app
from tinderbox.rest.browser import CrossSiteRequestError, InvalidOriginError, Origins, Sessions
from tinderbox.rest.plugin import (
    AppClosing,
    Cors,
    CorsConfig,
    DynamicAsgiApp,
    EventRoutes,
    GateConfig,
    GatePlugin,
    IdentityConfig,
    IdentityPlugin,
    InvalidMountPathError,
    KnowledgeRoutes,
    MountConfig,
    MountedGroup,
    MountPathConflictError,
    Rest,
    RestApp,
    RestConfig,
    RuntimeRoutes,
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
    "CrossSiteRequestError",
    "DynamicAsgiApp",
    "EventRoutes",
    "GateConfig",
    "GatePlugin",
    "IdentityConfig",
    "IdentityPlugin",
    "InvalidMountPathError",
    "InvalidOriginError",
    "KnowledgeRoutes",
    "MountConfig",
    "MountPathConflictError",
    "MountedGroup",
    "Origins",
    "Rest",
    "RestApp",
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
