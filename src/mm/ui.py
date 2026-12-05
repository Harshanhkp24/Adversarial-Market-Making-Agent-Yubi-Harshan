"""Zero-dependency local HTTP dashboard for inspecting simulations step-by-step."""

from __future__ import annotations

import json
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from mm.scenarios import DEFAULT_SEEDS, run_scenario_with_trace

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"


def _parse_int(qs: dict[str, list[str]], key: str, default: int) -> int:
    raw = qs.get(key)
    if not raw or not raw[0].strip():
        return default
    return int(raw[0])


def make_handler() -> type[BaseHTTPRequestHandler]:
    class DeskHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                body = STATIC_INDEX.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == "/api/run":
                qs = parse_qs(parsed.query)
                scenario = qs.get("scenario", ["toxic"])[0]
                if scenario not in DEFAULT_SEEDS:
                    self._json_error(HTTPStatus.BAD_REQUEST, f"Unknown scenario: {scenario}")
                    return
                try:
                    seed = _parse_int(qs, "seed", DEFAULT_SEEDS[scenario])
                    steps = max(20, min(5000, _parse_int(qs, "steps", 600)))
                    delay_steps = max(0, min(20, _parse_int(qs, "delay_steps", 0)))
                    q_max = max(2, min(200, _parse_int(qs, "q_max", 20)))
                    payload = run_scenario_with_trace(
                        name=scenario,
                        seed=seed,
                        delay_steps=delay_steps,
                        n_steps=steps,
                        q_max=q_max,
                    )
                except ValueError as exc:
                    self._json_error(HTTPStatus.BAD_REQUEST, str(exc))
                    return

                raw = json.dumps(payload).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            self._json_error(HTTPStatus.NOT_FOUND, "Not found")

        def _json_error(self, code: HTTPStatus, message: str) -> None:
            raw = json.dumps({"error": message}).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:
            del format, args

    return DeskHandler


def create_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler())


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> int:
    server = create_server(host=host, port=port)
    url = f"http://{host}:{server.server_port}/"
    print(f"Yubi MM Desk UI running at {url} (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve())
