"""uvicorn runs nothing that follows a request with "Connection: close".

The page server sends every request that way. A body over HTTP/2 needs no length, so
its bytes can get here right behind a request that has none. Run as a request, they
would be one that proxyBypass has not checked (frontend/src/lib/proxyOneRequest.test.js).
"""

import socket
import threading
import time

import pytest
import uvicorn

REQUEST = b"POST /api/hooks/agent-stop HTTP/1.1\r\nHost: localhost\r\nContent-Length: 2\r\n\r\n{}"
HANDSHAKE = (b"GET /ws/status HTTP/1.1\r\nHost: localhost\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
             b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: MDEyMzQ1Njc4OWFiY2RlZg==\r\n\r\n")


@pytest.fixture
def backend():
    """uvicorn as it runs in production, with an app that notes the paths: (port, paths)."""
    paths = []

    async def app(scope, receive, send):
        paths.append(scope["path"])
        await receive()
        if scope["type"] == "websocket":
            await send({"type": "websocket.close"})
            return
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"0")]})
        await send({"type": "http.response.body", "body": b""})

    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_config=None))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
    thread.start()
    yield listener.getsockname()[1], paths
    server.should_exit = True
    thread.join(10)


def _send(port, connection, rest, pause):
    with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
        client.sendall(b"GET /api/health HTTP/1.1\r\nHost: localhost\r\nConnection: %s\r\n\r\n" % connection
                       + (b"" if pause else rest))
        if pause:
            time.sleep(0.1)
            try:
                client.sendall(rest)
            except OSError:
                return  # already closed
        time.sleep(0.3)


@pytest.mark.parametrize("pause", [False, True], ids=["together", "later"])
@pytest.mark.parametrize("rest", [REQUEST, HANDSHAKE], ids=["request", "handshake"])
def test_nothing_is_run_after_a_request_that_closes(backend, rest, pause):
    port, paths = backend
    _send(port, b"close", rest, pause)
    assert paths == ["/api/health"]


def test_a_connection_that_stays_open_takes_the_next_request(backend):
    """So the test above would see it."""
    port, paths = backend
    _send(port, b"keep-alive", REQUEST, False)
    assert paths == ["/api/health", "/api/hooks/agent-stop"]
