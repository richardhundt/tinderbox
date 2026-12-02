"""The knowledge service over HTTP, on FastAPI.

    app = create_app(lambda: KnowledgeService.open("deployment"))
    python -m tinderbox.rest deployment --port 8765

This is a surface.  It takes what a request sent, hands it to the service,
and answers with what the service gave: Pydantic models in and out, so the
OpenAPI document says what there is.  It decides nothing.  What is refused
is refused by the service, and ``errors`` says which status each refusal
is.

Signing in is what FastAPI's guide to security builds: OAuth2's password
form at ``POST /token``, and a bearer token on every other route
(``OAuth2PasswordBearer``).  ``docs/server.md`` has the routes and the
rules.

It imports the service, and of the pieces their data and their errors.
Nothing imports it.
"""

from tinderbox.rest.app import create_app

__all__ = ["create_app"]
