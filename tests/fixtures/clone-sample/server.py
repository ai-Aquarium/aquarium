"""Authorized sample SPA fixture (PulseBoard-style) for REA clone integration tests.

Serves list/detail/analytics SPA routes and a JSON CRUD API on a loopback port.
Python 3 stdlib only.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_DIR = Path(__file__).resolve().parent


def make_handler(tasks: List[Dict[str, object]]):
    lock = threading.Lock()
    next_id = [max((int(t["id"]) for t in tasks), default=0) + 1]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:  # quiet in tests
            return

        def _send_json(self, code: int, payload: object) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, filename: str, content_type: str) -> None:
            body = (_DIR / filename).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                return self._send_file("index.html", "text/html; charset=utf-8")
            if path == "/app.js":
                return self._send_file("app.js", "application/javascript; charset=utf-8")
            if path == "/api/tasks":
                with lock:
                    return self._send_json(200, {"tasks": list(tasks)})
            if path.startswith("/api/tasks/"):
                tid = path.rsplit("/", 1)[-1]
                with lock:
                    for t in tasks:
                        if str(t["id"]) == tid:
                            return self._send_json(200, t)
                return self._send_json(404, {"error": "not_found"})
            if path == "/api/analytics":
                with lock:
                    total = len(tasks)
                    done = sum(1 for t in tasks if t.get("status") == "done")
                    return self._send_json(200, {"total": total, "done": done, "open": total - done})
            return self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            if self.path.split("?", 1)[0] != "/api/tasks":
                return self._send_json(404, {"error": "not_found"})
            length = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            with lock:
                tid = next_id[0]
                next_id[0] += 1
                item = {
                    "id": tid,
                    "title": str(data.get("title") or f"Task {tid}"),
                    "status": str(data.get("status") or "open"),
                }
                tasks.append(item)
            return self._send_json(201, item)

        def do_PATCH(self) -> None:
            path = self.path.split("?", 1)[0]
            if not path.startswith("/api/tasks/"):
                return self._send_json(404, {"error": "not_found"})
            tid = path.rsplit("/", 1)[-1]
            length = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            with lock:
                for t in tasks:
                    if str(t["id"]) == tid:
                        if "title" in data:
                            t["title"] = str(data["title"])
                        if "status" in data:
                            t["status"] = str(data["status"])
                        return self._send_json(200, t)
            return self._send_json(404, {"error": "not_found"})

        def do_DELETE(self) -> None:
            path = self.path.split("?", 1)[0]
            if not path.startswith("/api/tasks/"):
                return self._send_json(404, {"error": "not_found"})
            tid = path.rsplit("/", 1)[-1]
            with lock:
                for idx, t in enumerate(tasks):
                    if str(t["id"]) == tid:
                        tasks.pop(idx)
                        return self._send_json(200, {"deleted": tid})
            return self._send_json(404, {"error": "not_found"})

    return Handler


def start_fixture_server() -> Tuple[ThreadingHTTPServer, threading.Thread, str]:
    """Start the sample SPA on an ephemeral loopback port; return (server, thread, base_url)."""
    seed: List[Dict[str, object]] = [
        {"id": 1, "title": "Review Q4 roadmap", "status": "open"},
        {"id": 2, "title": "Ship REA clone Phase 1", "status": "done"},
    ]
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(seed))
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, thread, f"http://127.0.0.1:{port}"
