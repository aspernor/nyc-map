"""HTTP transports for map-mcp (Streamable HTTP at /mcp, or SSE at /sse), for remote clients such as Grok that
reach the server through a tunnel (ngrok). The server can write files and run processes, so every HTTP request must
carry the access key: `Authorization: Bearer <key>`, `X-API-Key: <key>`, or `?key=<key>` in the URL.

The key lives in D:\\nyc-map-build\\tmp\\mcp\\mcp_http_secret.txt (created on first start; map-mcp's own file tools
refuse to read it because of the name). Override with the MAP_MCP_KEY environment variable.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qs

from tools.mcp_pipeline.config import MCP_TMP

KEY_FILE = MCP_TMP / "mcp_http_secret.txt"
NL = chr(10)


def access_key(rotate: bool = False) -> str:
    env = os.environ.get("MAP_MCP_KEY", "").strip()
    if env and not rotate:
        return env
    if KEY_FILE.is_file() and not rotate:
        k = KEY_FILE.read_text(encoding="utf-8").strip()
        if k:
            return k
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    k = secrets.token_urlsafe(32)
    KEY_FILE.write_text(k, encoding="utf-8")
    return k


class KeyAuth:
    """Pure-ASGI gate. A request is let through when it carries the key as
      - a path prefix:  /<key>/mcp   (link-only clients such as Grok: the whole URL is the secret), or
      - a header:       Authorization: Bearer <key>  /  X-API-Key: <key>, or
      - a query:        /mcp?key=<key>.
    The prefix is stripped and set as root_path (so SSE message URLs keep it). /.well-known/* answers 404, so
    clients that probe for OAuth learn that none is needed. Everything else gets 401."""

    def __init__(self, app, key: str | None, probe_400: bool = False, stateless: bool = False):
        self.app = app
        self.stateless = stateless      # no server sessions: DELETE always succeeds, GET streams are not offered
        self.key = key.encode() if key else None
        self.prefix = f"/{key}" if key else None
        self.probe_400 = probe_400      # Streamable HTTP: answer session-less HEAD / GET like server-everything

    async def _inner(self, scope, receive, send):
        """Authorized request. Clients such as Grok probe the endpoint with HEAD and a plain GET before they POST
        initialize; the Python SDK answers those 405 / 406 and Grok gives up. The TypeScript reference server
        (server-everything) answers 400 + a JSON-RPC error, after which Grok proceeds, so do the same."""
        method = scope.get("method") if scope["type"] == "http" else None
        has_session = any(n.lower() == b"mcp-session-id" for n, _ in scope.get("headers") or [])
        if self.stateless and method == "DELETE":
            # A client closing its session (end of a chat). Nothing to close in stateless mode: always succeed, so
            # the client never sees its close rejected (it used to get 401 / 404 here and could hang).
            return await self._send(send, 200, {}, head=False)
        if self.stateless and method in ("HEAD", "GET") and has_session:
            # Standalone notification stream: not offered (spec: 405), instead of a stream that never ends.
            return await self._send(send, 405, {"error": "no server-initiated stream; POST requests only"},
                                    head=method == "HEAD")
        if self.probe_400 and method in ("HEAD", "GET"):
            if not has_session:
                body = {"jsonrpc": "2.0", "error": {"code": -32000,
                                                    "message": "Bad Request: No valid session ID provided"}, "id": None}
                return await self._send(send, 400, body, head=scope.get("method") == "HEAD")
        return await self.app(scope, receive, send)

    def _ok(self, scope) -> bool:
        if self.key is None:
            return True
        cands = []
        for name, val in scope.get("headers") or []:
            n = name.decode("latin-1").lower()
            v = val.decode("latin-1").strip()
            if n == "authorization":
                cands.append(v[7:].strip() if v.lower().startswith("bearer ") else v)
            elif n in ("x-api-key", "x-mcp-key"):
                cands.append(v)
        q = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
        for k in ("key", "token", "api_key"):
            cands += q.get(k, [])
        return any(hmac.compare_digest(c.encode(), self.key) for c in cands)

    def _strip_prefix(self, scope):
        """Scope with the /<key> prefix removed, or None if the path does not start with it."""
        if not self.prefix:
            return None
        path = scope.get("path", "")
        head, _, rest = path[1:].partition("/")
        if not hmac.compare_digest(head.encode(), self.key):
            return None
        s = dict(scope)
        s["path"] = "/" + rest if rest else "/"
        s["raw_path"] = s["path"].encode()
        s["root_path"] = scope.get("root_path", "") + self.prefix
        return s

    async def _send(self, send, status, body, head: bool = False):
        data = json.dumps(body).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]})
        await send({"type": "http.response.body", "body": b"" if head else data})

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        if scope.get("path", "").startswith("/.well-known/"):
            return await self._send(send, 404, {"error": "no OAuth: use the link with the key in it"})
        if self.stateless and scope["type"] == "http" and scope.get("method") == "DELETE":
            # Session close, with or without the key (old clients of an earlier server on the same tunnel send
            # none): a no-op here, so always 200 rather than a 401 / 404 the client may hang on.
            return await self._send(send, 200, {})
        inner = self._strip_prefix(scope)
        if inner is not None:
            return await self._inner(inner, receive, send)
        if self._ok(scope):
            return await self._inner(scope, receive, send)
        return await self._send(send, 401, {"error": "unauthorized: use https://<host>/<key>/mcp, "
                                                     "or Authorization: Bearer <key>, or ?key=<key>"})


def ngrok_url(port: int) -> str | None:
    """Public URL of a running ngrok tunnel to this port (ngrok's local API, ports 4040-4045)."""
    import urllib.request

    for api in range(4040, 4046):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{api}/api/tunnels", timeout=1.5) as r:
                data = json.loads(r.read().decode())
        except Exception:  # noqa: BLE001
            continue
        for t in data.get("tunnels", []):
            addr = str(t.get("config", {}).get("addr", ""))
            if addr.rstrip("/").endswith(f":{port}") and str(t.get("public_url", "")).startswith("https"):
                return t["public_url"].rstrip("/")
    return None


def link(port: int = 3002, path: str = "/mcp", transport: str = "http") -> str:
    """The ready-to-paste client link: https://<ngrok-host>/<key>/mcp (or the local one if no tunnel runs)."""
    ep = "/sse" if transport == "sse" else path
    base = ngrok_url(port) or f"http://127.0.0.1:{port}"
    return f"{base}/{access_key()}{ep}"


def build_app(mcp, transport: str = "http", host: str = "127.0.0.1", path: str = "/mcp", key: str | None = None):
    from mcp.server.transport_security import TransportSecuritySettings

    # A tunnel forwards a public Host header (xxx.ngrok-free.app); the SDK's localhost-only DNS-rebinding check
    # would reject it. The access key is the protection instead (a rebinding page cannot know it).
    ts = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    if transport == "sse":
        app = mcp.sse_app(transport_security=ts, host=host)
    else:
        # Stateless + plain JSON replies: no server-side sessions, so a server restart (or an idle timeout) never
        # leaves a client holding a dead session id (404 "session not found", which made Gemini chats hang), and
        # no long-lived SSE streams for the tunnel to cut.
        app = mcp.streamable_http_app(streamable_http_path=path, transport_security=ts, host=host,
                                      stateless_http=True, json_response=True)
    return KeyAuth(app, key, probe_400=(transport != "sse"), stateless=(transport != "sse"))


def serve(mcp, transport: str = "http", host: str = "127.0.0.1", port: int = 3002, path: str = "/mcp",
          no_auth: bool = False, rotate_key: bool = False, show_key: bool = False) -> None:
    import threading
    import time

    import uvicorn

    if no_auth and host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("--no-auth is only allowed when bound to localhost")
    key = None if no_auth else access_key(rotate_key)
    app = build_app(mcp, transport, host, path, key)
    ep = "/sse" if transport == "sse" else path
    kind = "Streamable HTTP" if transport != "sse" else "SSE"
    msg = [f"map-mcp {kind} listening on http://{host}:{port}  (endpoint {ep})"]
    if key:
        shown = key if show_key else "<key>"
        msg.append(f"key file: {KEY_FILE}" + ("" if show_key else "   (run with --show-key to print full links)"))
        msg.append(f"local link:  http://{host}:{port}/{shown}{ep}")
        msg.append(f"tunnel it:   ngrok http {port}   -> paste into Grok:  https://<ngrok-host>/{shown}{ep}")
    else:
        msg.append(f"WARNING: no access key (localhost only): http://{host}:{port}{ep}")
    print(NL.join(msg), file=sys.stderr, flush=True)

    def watch_ngrok():                      # print the exact Grok link once a tunnel to this port appears
        for _ in range(400):
            u = ngrok_url(port)
            if u:
                shown = key if show_key else "<key>"
                full = f"{u}/{shown}{ep}" if key else f"{u}{ep}"
                print(NL + "ngrok tunnel found. Grok MCP link (URL only, leave OAuth empty):" + NL + "  " + full,
                      file=sys.stderr, flush=True)
                return
            time.sleep(3)

    import logging
    logging.getLogger("mcp.server.streamable_http").setLevel(logging.WARNING)   # stateless: one line per request
    threading.Thread(target=watch_ngrok, daemon=True).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
