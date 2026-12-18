"""Private Unix HTTP bridge to one configured OpenAI-compatible model."""
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler
import json
import math
import os
from pathlib import Path
from socketserver import ThreadingUnixStreamServer
import threading
import time
from urllib.parse import urlsplit


MODELS = "/v1/models"
CHAT = "/v1/chat/completions"
MAX_BODY = 16 * 1024 * 1024


def _target(base_url, key, model):
    url = urlsplit(base_url)
    if (url.scheme != "http" or not url.hostname or url.username is not None or
            url.path.rstrip("/") != "/v1" or url.query or url.fragment):
        raise ValueError("expected an internal HTTP model endpoint ending in /v1")
    if not model or not model.strip():
        raise ValueError("a served MODEL is required")
    if not key or not key.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise ValueError("a valid model service key is required")
    return url.hostname, url.port or 80, key, model


@contextmanager
def _upstream(target, body, timeout):
    """Connect directly. No client headers, redirects or environment HTTP proxies."""
    host, port, key, _ = target
    conn = HTTPConnection(host, port, timeout=timeout)
    try:
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        if body is None:
            conn.request("GET", MODELS, headers=headers)
        else:
            conn.request("POST", CHAT, body=json.dumps(body).encode(), headers=headers)
        with conn.getresponse() as response:
            yield response
    finally:
        conn.close()


def _verify_model(response, model):
    data = json.loads(response.read(MAX_BODY + 1))
    if not isinstance(data, dict) or not isinstance(data.get("data"), list) or not any(
            isinstance(item, dict) and item.get("id") == model for item in data["data"]):
        raise RuntimeError("configured model missing from /v1/models")


def probe(base_url, key, model, timeout=30):
    """Check model discovery and one complete streamed response with token counts."""
    target = _target(base_url, key, model)
    # The GPU launcher starts checking before cold CUDA compilation opens
    # the listening socket. Retry refusals within this discovery timeout.
    deadline = time.monotonic() + timeout
    while True:
        try:
            with _upstream(target, None, max(0.01, deadline - time.monotonic())) as response:
                if response.status != 200:
                    raise RuntimeError("model discovery returned HTTP %d" % response.status)
                _verify_model(response, model)
            break
        except ConnectionRefusedError:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not os.environ.get("BIND_HOST"):
                raise
            time.sleep(min(2, remaining))
    body = dict(model=model, messages=[dict(role="user", content="Reply with the word OK.")],
                temperature=0, max_tokens=8, stream=True, stream_options={"include_usage": True})
    content = False
    usage = {}
    with _upstream(target, body, timeout) as response:
        if response.status != 200:
            raise RuntimeError("chat probe returned HTTP %d" % response.status)
        for line in response:
            if not line.startswith(b"data:"):
                continue
            value = line[5:].strip()
            if value == b"[DONE]":
                break
            event = json.loads(value)
            if "error" in event:
                raise RuntimeError("chat probe returned a stream error")
            for choice in event.get("choices") or []:
                if (choice.get("delta") or {}).get("content"):
                    content = True
            usage = event.get("usage") or usage
        else:
            raise RuntimeError("chat probe ended without [DONE]")
    if not content:
        raise RuntimeError("chat probe returned no content")
    names = ("prompt_tokens", "completion_tokens")
    if not isinstance(usage, dict) or not all(type(usage.get(k)) is int and usage[k] > 0 for k in names):
        raise RuntimeError("chat probe missing token usage")
    return {"model": model, "usage": {k: usage[k] for k in names}}


def _allowed(body, model):
    """Only the text-only streaming schema used by agent.py."""
    allowed = {"model", "messages", "temperature", "max_tokens", "stream", "stream_options"}
    if not isinstance(body, dict) or body.keys() - allowed:
        return False
    if body.get("model") != model or body.get("stream") is not True:
        return False
    if "stream_options" in body and body["stream_options"] != {"include_usage": True}:
        return False
    if "max_tokens" in body and (type(body["max_tokens"]) is not int or body["max_tokens"] < 1):
        return False
    temperature = body.get("temperature", 0)
    if type(temperature) not in (float, int) or not 0 <= temperature < math.inf:
        return False
    messages = body.get("messages")
    return (isinstance(messages, list) and bool(messages)
            and all(isinstance(m, dict) and set(m) == {"role", "content"}
                    and m["role"] in ("system", "assistant", "user")
                    and isinstance(m["content"], str) for m in messages))


class _Handler(BaseHTTPRequestHandler):
    # HTTP/1.0 and one request per socket. The upstream HTTP layer removes
    # chunk framing, and closing this socket terminates the streamed body.
    timeout = 30

    def log_message(self, *args):
        pass

    def _json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self):
        route = MODELS if self.command == "GET" else CHAT
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") is not None or len(lengths) > 1:
            return self._json(400, {"error": "invalid request framing"})
        model = self.server.target[3]
        body = None
        try:
            length = int(lengths[0]) if lengths else 0
            if length < 0 or length > MAX_BODY or (route == MODELS and length):
                return self._json(400, {"error": "invalid content length"})
            # Drain a bounded POST before responding to avoid a broken pipe
            # when a client is still sending the request body.
            raw = self.rfile.read(length)
            # BaseHTTPRequestHandler normalizes a leading double slash.
            if self.path != route or self.requestline.split()[1] != route:
                return self._json(404, {"error": "unknown endpoint"})
            if route == CHAT:
                body = json.loads(raw)
                if not _allowed(body, model):
                    return self._json(400, {"error": "unsupported model or request"})
        except (ValueError, RecursionError):
            return self._json(400, {"error": "invalid request body"})

        started = False
        try:
            with _upstream(self.server.target, body, 30 if route == MODELS else 1800) as response:
                if response.status != 200:
                    code = response.status if 400 <= response.status < 600 else 502
                    return self._json(code, {"error": "upstream request failed"})
                if route == MODELS:
                    _verify_model(response, model)
                    return self._json(200, {"object": "list", "data": [{"id": model, "object": "model"}]})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                started = True
                while True:
                    # read1 returns available bytes without filling a large
                    # buffer. wfile is unbuffered, preserving time to first token.
                    chunk = response.read1(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except Exception:
            # Never copy an upstream error body or exception into worker logs.
            # A partial stream closes without [DONE] and agent.py rejects it.
            if not started:
                self._json(502, {"error": "upstream service unavailable"})

    do_GET = do_POST = _handle


class _Server(ThreadingUnixStreamServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # In particular, a client may exit during a stream. No request dump.
        pass


@contextmanager
def serve(path, base_url, key):
    """Serve one model until context exit. The caller supplies a private directory."""
    path = Path(path)
    target = _target(base_url, key, os.environ.get("MODEL"))
    with _Server(str(path), _Handler, bind_and_activate=False) as server:
        server.target = target
        server.server_bind()  # Never unlink an existing socket to take it over.
        try:
            path.chmod(0o600)
            server.server_activate()
            thread = threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True)
            thread.start()
            try:
                yield path
            finally:
                server.shutdown()
                thread.join()
        finally:
            path.unlink(missing_ok=True)
