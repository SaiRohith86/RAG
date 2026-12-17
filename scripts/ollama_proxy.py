#!/usr/bin/env python3
"""Token-protected proxy in front of local Ollama, for the hybrid deploy.

WHY: Ollama has NO authentication. Tunnelling its raw port (11434) to the
internet would let anyone who finds the URL run models on your machine.
This proxy is the only thing the tunnel should point at. It:

  * binds 127.0.0.1 only (the tunnel terminates TLS and forwards here),
  * requires `Authorization: Bearer <OLLAMA_PROXY_TOKEN>` on every request
    (constant-time comparison),
  * forwards ONLY POST /v1/chat/completions and GET /v1/models to Ollama's
    OpenAI-compatible API — everything else is 404,
  * streams responses through chunk by chunk (SSE chat works),
  * caps request bodies at 2 MB.

Standard library only — no pip installs. Run it on the laptop:

  PowerShell:
    $env:OLLAMA_PROXY_TOKEN = "<long random token>"
    python scripts\\ollama_proxy.py

  bash:
    OLLAMA_PROXY_TOKEN=<long random token> python3 scripts/ollama_proxy.py

Then expose ONLY this proxy (default port 11435), e.g. Cloudflare Tunnel:
    cloudflared tunnel --url http://localhost:11435
and set on the deployed app:
    LOCAL_LLM_BASE_URL=https://<tunnel-hostname>/v1
    LOCAL_LLM_API_KEY=<same token>

Env vars:
  OLLAMA_PROXY_TOKEN  (required) bearer token; generate a long random one
  OLLAMA_PROXY_PORT   (default 11435)
  OLLAMA_UPSTREAM     (default http://127.0.0.1:11434)
"""
import hmac
import http.client
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

TOKEN = os.environ.get("OLLAMA_PROXY_TOKEN", "")
PORT = int(os.environ.get("OLLAMA_PROXY_PORT", "11435"))
UPSTREAM = urlsplit(os.environ.get("OLLAMA_UPSTREAM", "http://127.0.0.1:11434"))
MAX_BODY = 2 * 1024 * 1024
ALLOWED = {("POST", "/v1/chat/completions"), ("GET", "/v1/models")}


def authorized(header_value: str, token: str) -> bool:
    if not token or not header_value.startswith("Bearer "):
        return False
    return hmac.compare_digest(header_value[len("Bearer "):], token)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep console quiet but useful
        sys.stderr.write(f"{self.command} {self.path}\n")

    def _send_json(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self) -> None:
        if not authorized(self.headers.get("Authorization", ""), TOKEN):
            self._send_json(401, b'{"error": "unauthorized"}')
            return
        path = urlsplit(self.path).path
        if (self.command, path) not in ALLOWED:
            self._send_json(404, b'{"error": "not found"}')
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self._send_json(413, b'{"error": "request too large"}')
            return
        body = self.rfile.read(length) if length else None
        conn = http.client.HTTPConnection(UPSTREAM.hostname, UPSTREAM.port or 80, timeout=300)
        try:
            conn.request(self.command, path, body=body,
                         headers={"Content-Type": self.headers.get("Content-Type", "application/json")})
            resp = conn.getresponse()
        except OSError:
            self._send_json(502, b'{"error": "ollama unreachable"}')
            return
        self.send_response(resp.status)
        ctype = resp.getheader("Content-Type")
        if ctype:
            self.send_header("Content-Type", ctype)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                self.wfile.write(b"%X\r\n%s\r\n" % (len(chunk), chunk))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            conn.close()

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_DELETE = _handle
    do_PATCH = _handle


def main() -> None:
    if not TOKEN:
        sys.exit("OLLAMA_PROXY_TOKEN is not set. Generate a long random token and set it first; "
                 "the proxy refuses to run unauthenticated.")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"ollama proxy on http://127.0.0.1:{PORT} -> {UPSTREAM.geturl()} "
          f"(chat/completions + models only, bearer token required)")
    print("Tunnel THIS port only, never Ollama's 11434.")
    server.serve_forever()


if __name__ == "__main__":
    main()
