"""Tests for the zero-dependency local HTTP dashboard and trace API."""

from __future__ import annotations

import json
import threading
import urllib.request

from mm.ui import create_server


def test_ui_server_serves_index_and_simulation_trace() -> None:
    server = create_server(host="127.0.0.1", port=0)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "ADVERSARIAL MARKET-MAKING DESK" in html

        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/run?scenario=calm&seed=101&steps=60",
            timeout=5,
        ) as resp:
            assert resp.status == 200
            payload = json.loads(resp.read().decode("utf-8"))
            assert payload["scenario"] == "calm"
            assert payload["seed"] == 101
            assert len(payload["trace"]) == 60
            assert "mm" in payload and "baseline_naive_mm" in payload
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
