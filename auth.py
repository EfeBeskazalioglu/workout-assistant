import base64
import binascii
from secrets import compare_digest

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse

USERNAME = "efe"
# Render checks this path without credentials
PUBLIC_PATHS = {"/health"}


class BasicAuthMiddleware:
    """Ask for one username and password in front of the whole app, /ui included."""

    def __init__(self, app, password: str):
        self.app = app
        self.expected = f"{USERNAME}:{password}".encode()

    def is_allowed(self, scope) -> bool:
        scheme, _, token = Headers(scope=scope).get("Authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return False
        try:
            given = base64.b64decode(token)
        except (binascii.Error, ValueError):
            return False
        # compare_digest takes the same time wherever the first wrong character is
        return compare_digest(given, self.expected)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan" or scope["path"] in PUBLIC_PATHS or self.is_allowed(scope):
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            response = PlainTextResponse(
                "Unauthorized", status_code=401, headers={"WWW-Authenticate": 'Basic realm="Workout Assistant"'}
            )
            await response(scope, receive, send)
