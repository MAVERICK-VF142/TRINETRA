"""What every request passes before anything else happens."""

import asyncio
from weakref import WeakKeyDictionary

from fastapi.responses import JSONResponse

LARGEST = 1_000_000
AT_ONCE = 40
PATIENCE = 15.0
# Uploads have limits of their own, which apply after the sender is known.
UPLOADS = ("/gateway/v1/",)


class Gate:
    """Limits the size of requests, and how many are handled at once.

    A request keeps its database connection while it queues for a worker thread. With more
    requests than connections, all threads can end up waiting for a connection, and all
    connections for a thread. So no more are let in than there are of each."""

    def __init__(self, app):
        self.app = app
        self._places: WeakKeyDictionary = WeakKeyDictionary()  # tests use many event loops

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        handled = path.startswith(("/api/", "/internal/", "/health/"))
        if scope["type"] != "http" or not handled or path.startswith(UPLOADS):
            return await self.app(scope, receive, send)
        if not path.endswith("/plans"):
            # Read first: somebody who sends slowly must not take up a place.
            body = await self._read(scope, receive)
            if body is None:
                return await self._refuse(413, "too_large", "The request is too large", scope, send)
            receive = self._replay(body, receive)

        places = self._places.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(AT_ONCE))
        try:
            await asyncio.wait_for(places.acquire(), PATIENCE)
        except TimeoutError:
            message = "The server is busy. Try again in a moment"
            return await self._refuse(503, "busy", message, scope, send)
        inside = True

        def leave():
            nonlocal inside
            if inside:
                inside = False
                places.release()

        async def watched(message):
            # Sending a file can take long, and needs neither a thread nor the database.
            if message["type"] == "http.response.start":
                kind = dict(message.get("headers", [])).get(b"content-type", b"")
                if kind.startswith(b"video/"):
                    leave()
            await send(message)

        try:
            await self.app(scope, receive, watched)
        finally:
            leave()

    @staticmethod
    async def _read(scope, receive) -> bytes | None:
        declared = dict(scope["headers"]).get(b"content-length", b"0")
        if not declared.isdigit() or int(declared) > LARGEST:
            return None
        body = bytearray()
        while True:
            message = await receive()
            body += message.get("body", b"")
            if len(body) > LARGEST:
                return None
            if not message.get("more_body"):  # also when the sender has gone
                return bytes(body)

    @staticmethod
    def _replay(body: bytes, receive):
        given = False

        async def again():
            nonlocal given
            if given:
                return await receive()
            given = True
            return {"type": "http.request", "body": body, "more_body": False}

        return again

    @staticmethod
    async def _refuse(status: int, code: str, message: str, scope, send) -> None:
        error = {"error": {"code": code, "message": message}}
        await JSONResponse(error, status)(scope, None, send)
