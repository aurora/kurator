"""The HTTP side of the review UI: it binds to 127.0.0.1 only, checks the host and the origin, sends the strict
security headers, and hands requests to the pages and actions of the app (ADR-0007).

Everything shown in the browser is escaped by the pages. This module never builds content from the archive.
"""

import os
import stat
import threading
import traceback
from html import escape as e
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from .db import connect, needs_classify
from .preview import converted_image, image_type, is_convertible
from .scan import blob_path
from .webbase import BadRequest, valid_hash

HOST = "127.0.0.1"
STATIC = Path(__file__).parent / "static"
STATIC_TYPES = {"app.css": "text/css; charset=utf-8", "app.js": "text/javascript; charset=utf-8"}


def stop_when_stdin_closes(server) -> bool:
    """Shuts the server down when its standard input reaches the end. Inside the Distrobox the server is not a
    child of the launcher, so stopping the launcher sends it no signal: it keeps the port, until the pipe that
    `distrobox enter` holds open is closed. Only a pipe or a socket counts; a terminal ends with SIGHUP, and
    /dev/null or a file would end at once. Returns whether it watches."""
    try:
        mode = os.fstat(0).st_mode
    except OSError:
        return False
    if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
        return False

    def watch() -> None:
        try:
            while os.read(0, 4096):
                pass
        except OSError:
            pass
        server.shutdown()

    threading.Thread(target=watch, daemon=True).start()
    return True


def make_handler(app, port_holder: list[int]):
    """The request handler for the app. It needs `pages()`, `actions()`, `layout`, `workspace` and `write_lock` from it."""
    pages, actions = app.pages(), app.actions()

    class Handler(BaseHTTPRequestHandler):
        server_version = "kurator"
        sys_version = ""

        def log_message(self, *_):
            pass

        def _allowed_host(self) -> bool:
            # Protects against DNS rebinding: a foreign website must not get here through its name.
            allowed = {f"127.0.0.1:{port_holder[0]}", f"localhost:{port_holder[0]}"}
            return self.headers.get("Host", "") in allowed

        def _same_origin(self) -> bool:
            # Browsers set Sec-Fetch-Site themselves, so a foreign website cannot forge it.
            fetch_site = self.headers.get("Sec-Fetch-Site")
            if fetch_site is not None:
                return fetch_site == "same-origin"
            return self.headers.get("Origin", "") == f"http://{self.headers.get('Host', '')}"

        def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            # Not no-referrer: with that, browsers send only "Origin: null" for forms.
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; connect-src 'self'; form-action 'self'; "
                "base-uri 'none'; frame-ancestors 'none'",
            )
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _error(self, status: int, message: str) -> None:
            page = app.layout("Error", f'<h1>{status}</h1><p>{e(message)}</p>').encode()
            self._send(status, page, "text/html; charset=utf-8")

        def do_GET(self):
            if not self._allowed_host():
                return self._send(403, b"Forbidden", "text/plain")
            parts = urlsplit(self.path)
            if parts.path.startswith("/static/"):
                name = parts.path.removeprefix("/static/")
                if name not in STATIC_TYPES:
                    return self._error(404, "Not found.")
                return self._send(200, (STATIC / name).read_bytes(), STATIC_TYPES[name])
            query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            conn = connect(app.workspace)
            try:
                if parts.path == "/raw":
                    return self._raw(query)
                app.outdated = needs_classify(conn)
                page = pages.get(parts.path)
                if page is None:
                    return self._error(404, "Not found.")
                self._send(200, page(conn, query).encode("utf-8"), "text/html; charset=utf-8")
            except BadRequest as error:
                self._error(400, str(error))
            except Exception:
                traceback.print_exc()
                self._error(500, "Internal error. See the server console for details.")
            finally:
                conn.close()

        def _raw(self, query) -> None:
            """Serves recognised images only, never files the browser could execute."""
            digest = valid_hash(query)
            path = blob_path(app.workspace, digest)
            if not path.exists():
                return self._error(404, "Not found.")
            data = path.read_bytes()
            if is_convertible(data):
                png = converted_image(data)
                if png is None:
                    return self._error(415, "This variant of the image format is not supported.")
                return self._send(200, png, "image/png")
            kind = image_type(data)
            if kind is None:
                return self._error(415, "Not a displayable image.")
            self._send(200, data, kind)

        def do_POST(self):
            if not self._allowed_host() or not self._same_origin():
                return self._send(403, b"Forbidden", "text/plain")
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > 100_000:
                return self._send(413, b"Too large", "text/plain")
            raw = self.rfile.read(length).decode("utf-8", "replace")
            fields = parse_qs(raw, keep_blank_values=True)
            form = {k: v[0] for k, v in fields.items()}
            form["_all"] = fields  # repeated fields, such as the checked rows of a list
            action = actions.get(urlsplit(self.path).path)
            if action is None:
                return self._error(404, "Not found.")
            with app.write_lock:
                conn = connect(app.workspace)
                try:
                    target = action(conn, form)
                    conn.commit()
                except BadRequest as error:
                    conn.rollback()
                    return self._error(400, str(error))
                except Exception:
                    conn.rollback()
                    traceback.print_exc()
                    return self._error(500, "Internal error. Nothing was saved.")
                finally:
                    conn.close()
            self._send(303, b"", "text/plain", {"Location": quote(target, safe="/?&=%+:")})

    return Handler
