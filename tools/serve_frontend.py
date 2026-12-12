#!/usr/bin/env python3
"""Tiny static file server for the prebuilt EGX Intelligence Flutter Web app.

Why this exists
---------------
`flutter run -d web-server` serves index.html immediately and only compiles the
Dart application when the first browser request arrives (or serves a DDC loader
that pulls hundreds of module scripts). Either way the browser receives a 200
long before anything can be painted, which is what produced the white page.

The startup manager now builds the app ahead of time
(`flutter build web --release`) and serves the finished bundle with this
server. It supports the MIME types the Flutter engine needs (including
`application/wasm`), disables caching so a rebuild is picked up immediately,
serves a small self-unregistering service worker to evict stale PWA caches,
and falls back to index.html for client-side routes.
"""

from __future__ import annotations

import argparse
import http.server
import os
import posixpath
import sys
import urllib.parse

# ---------------------------------------------------------------------------
# MIME types (Python's stdlib table is incomplete on some versions)
# ---------------------------------------------------------------------------
EXTRA_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".wasm": "application/wasm",
    ".json": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".otf": "font/otf",
    ".ttf": "font/ttf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".symbols": "text/plain; charset=utf-8",
    ".bin": "application/octet-stream",
    ".data": "application/octet-stream",
    ".frag": "application/octet-stream",
    ".vert": "application/octet-stream",
}

# Served for /flutter_service_worker.js: unregisters itself and drops any
# Flutter-owned caches left behind by older PWA-enabled builds.
SELF_DESTRUCT_SW = b"""/* EGX Intelligence: retire stale service workers/caches. */
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (event) {
  event.waitUntil((async function () {
    try {
      var keys = await caches.keys();
      await Promise.all(keys.filter(function (k) { return /flutter|egx/i.test(k); })
        .map(function (k) { return caches.delete(k); }));
    } catch (e) { /* ignore */ }
    try { await self.registration.unregister(); } catch (e) { /* ignore */ }
  })());
});
"""


class EGXRequestHandler(http.server.SimpleHTTPRequestHandler):
    server_version = "EGXFrontend/1.0"
    protocol_version = "HTTP/1.1"  # keep-alive (Content-Length is always set)

    # -- helpers ----------------------------------------------------------
    def _fs_path(self, url_path: str) -> str:
        return self.translate_path(url_path)

    def _has_extension(self, url_path: str) -> bool:
        return bool(posixpath.splitext(url_path.rstrip("/"))[1])

    def _send_bytes(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def end_headers(self) -> None:
        # The bundle name (main.dart.js) is stable across builds, so caching it
        # would keep serving an old app after a rebuild.
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("X-EGX-Frontend", "release-static")
        super().end_headers()

    # -- routing ----------------------------------------------------------
    def _maybe_spa_fallback(self) -> None:
        url_path = urllib.parse.urlparse(self.path).path
        if self._has_extension(url_path):
            return
        fs_path = self._fs_path(url_path)
        if os.path.isdir(fs_path) and os.path.isfile(os.path.join(fs_path, "index.html")):
            return
        if os.path.isfile(fs_path):
            return
        # Unknown extension-less route -> let the Flutter app handle it.
        self.path = "/index.html"

    def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
        if urllib.parse.urlparse(self.path).path == "/flutter_service_worker.js":
            self._send_bytes(SELF_DESTRUCT_SW, "text/javascript; charset=utf-8")
            return
        self._maybe_spa_fallback()
        super().do_GET()

    def do_HEAD(self) -> None:  # noqa: N802
        if urllib.parse.urlparse(self.path).path == "/flutter_service_worker.js":
            self._send_bytes(SELF_DESTRUCT_SW, "text/javascript; charset=utf-8")
            return
        self._maybe_spa_fallback()
        super().do_HEAD()

    # -- logging ----------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:
        # Keep stdout for the startup manager log: only surface real problems.
        code = ""
        if len(args) >= 2:
            code = str(args[1])
        if code.startswith(("4", "5")):
            sys.stdout.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))
            sys.stdout.flush()

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            self.close_connection = True


class EGXThreadingServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the prebuilt Flutter Web bundle.")
    parser.add_argument("--root", required=True, help="Directory containing index.html")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    index = os.path.join(root, "index.html")
    if not os.path.isfile(index):
        sys.stderr.write("ERROR: %s does not contain index.html\n" % root)
        return 2

    for ext, mime in EXTRA_TYPES.items():
        http.server.SimpleHTTPRequestHandler.extensions_map[ext] = mime
    # Python's guess_type() is used first for some paths; make it agree too.
    import mimetypes

    for ext, mime in EXTRA_TYPES.items():
        mimetypes.add_type(mime.split(";")[0], ext)

    handler = lambda *a, **kw: EGXRequestHandler(*a, directory=root, **kw)  # noqa: E731
    server = EGXThreadingServer((args.host, args.port), handler)

    sys.stdout.write(
        "EGX frontend static server\n  root: %s\n  url : http://%s:%d/\n"
        % (root, args.host, args.port)
    )
    sys.stdout.flush()

    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
