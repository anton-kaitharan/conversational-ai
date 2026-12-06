"""Minimal, origin-checked HTTP server for the local Santa Control Center."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .control import ROOT, SantaControl

ASSETS = Path(__file__).with_name("static")
MAX_BODY_BYTES = 16_384


class DashboardHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], control: SantaControl) -> None:
        self.control = control
        super().__init__(address, DashboardHandler)


class DashboardHandler(BaseHTTPRequestHandler):
    server: DashboardHTTPServer

    def log_message(self, _format: str, *_args: Any) -> None:
        # Do not log request bodies, query strings, transcripts, or configuration.
        return

    def _safe_origin(self) -> bool:
        host = self.headers.get("Host", "")
        port = self.server.server_port
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def _headers(self, content_type: str, length: int | None = None) -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; connect-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:")
        if length is not None:
            self.send_header("Content-Length", str(length))

    def _json(self, code: int, value: Any) -> None:
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self._headers("application/json; charset=utf-8", len(body))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length", "0")
        if not raw_length.isdecimal() or int(raw_length) > MAX_BODY_BYTES:
            raise ValueError("Request body is invalid or too large")
        try:
            value = json.loads(self.rfile.read(int(raw_length)) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("Request body must be valid JSON") from None
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object")
        return value

    def do_GET(self) -> None:  # noqa: N802
        if not self._safe_origin():
            self._json(403, {"error": "Requests must originate from the local dashboard."})
            return
        path = urlsplit(self.path).path
        if path == "/" or path in {"/app.js", "/styles.css"}:
            filename = "index.html" if path == "/" else path.lstrip("/")
            content_type = {"index.html": "text/html; charset=utf-8", "app.js": "text/javascript; charset=utf-8",
                            "styles.css": "text/css; charset=utf-8"}[filename]
            data = (ASSETS / filename).read_bytes()
            self.send_response(200)
            self._headers(content_type, len(data))
            self.end_headers()
            self.wfile.write(data)
            return
        try:
            routes = {
                "/api/status": self.server.control.status,
                "/api/resources": self.server.control.resources,
                "/api/devices": self.server.control.devices,
                "/api/config": self.server.control.public_config,
                "/api/budget": self.server.control.budget,
                "/api/events": self.server.control.events,
                "/api/history": self.server.control.history,
            }
            route = routes.get(path)
            if route is None:
                self._json(404, {"error": "Not found"})
                return
            self._json(200, route())
        except Exception as exc:
            self._json(503, {"error": str(exc)[:300]})

    def do_POST(self) -> None:  # noqa: N802
        if not self._safe_origin():
            self._json(403, {"error": "Requests must originate from the local dashboard."})
            return
        try:
            body = self._body()
            path = urlsplit(self.path).path
            if path == "/api/start":
                result = self.server.control.start()
            elif path == "/api/stop":
                result = self.server.control.request_stop()
            elif path == "/api/reset":
                result = self.server.control.reset()
            elif path == "/api/config":
                result = self.server.control.set_config(body)
            elif path == "/api/test/microphone":
                device = _device_id(body.get("device"))
                result = self.server.control.test_microphone(device)
            elif path == "/api/calibrate/microphone":
                device = _device_id(body.get("device"))
                stage = body.get("stage")
                if stage not in {"noise", "speech"}:
                    raise ValueError("Select the silent background or spoken speech calibration stage")
                result = self.server.control.calibrate_microphone(stage, device)
            elif path == "/api/calibrate/apply":
                result = self.server.control.apply_microphone_recommendation(body)
            elif path == "/api/test/speaker":
                device = _device_id(body.get("device"))
                result = self.server.control.test_speaker(device)
            else:
                self._json(404, {"error": "Not found"})
                return
            self._json(200, result)
        except (ValueError, RuntimeError) as exc:
            self._json(409 if isinstance(exc, RuntimeError) else 400, {"error": str(exc)[:500]})
        except Exception as exc:
            self._json(503, {"error": f"Operation failed: {type(exc).__name__}: {str(exc)[:300]}"})


def _device_id(value: Any) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise ValueError("Select an available audio device or the system default")
    return value


def serve(host: str = "127.0.0.1", port: int = 8765, *, control: SantaControl | None = None,
          open_browser: bool = False) -> None:
    if host != "127.0.0.1":
        raise ValueError("The dashboard may only bind to 127.0.0.1")
    controller = control or SantaControl(root=ROOT)
    try:
        server = DashboardHTTPServer((host, port), controller)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 10048 or getattr(exc, "errno", None) in {48, 98, 10048}:
            raise RuntimeError(f"Port {port} is already in use; close the other Santa dashboard or choose another port.") from None
        raise
    print(f"Santa Control Center ready at http://{host}:{port}", flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(f"http://{host}:{port}")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nStopping dashboard and active Santa session…", flush=True)
    finally:
        server.server_close()
        controller.shutdown()
