import copy
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import threading
import unittest
from unittest import mock

import start
import web_server


HEALTHY_TUNNEL_SNAPSHOT = {
    "schema_version": 1,
    "live": True,
    "ready": True,
    "snapshot_at": "2026-11-29T08:44:35Z",
    "runtime": {
        "instance_id": "0123456789abcdef0123456789abcdef",
        "version": "0.0.21+714f2d6",
        "flavor": "full",
        "started_at": "2026-11-29T08:44:11Z",
        "uptime_seconds": 24,
        "lifecycle": "running",
    },
    "components": {
        "control-plane": {
            "status": "ok",
            "state": "polling",
            "observed_at": "2026-11-29T08:44:34Z",
            "limited": False,
            "details": {
                "last_attempt": "2026-11-29T08:44:34Z",
                "last_success": "2026-11-29T08:44:34Z",
                "consecutive_failures": 0,
            },
        },
        "mcp": {
            "status": "ok",
            "state": "discovered",
            "observed_at": "2026-11-29T08:44:34Z",
            "limited": False,
            "details": {
                "channel": "main",
                "transport": "stdio",
                "child_state": "running",
                "child_generation": "fedcba9876543210fedcba9876543210",
                "initialize_epoch": 1,
                "evidence": "same_child",
                "initialize": {
                    "ok": True,
                    "identity_complete": True,
                    "limited": False,
                    "observed_at": "2026-11-29T08:44:33Z",
                    "protocol_version": "2025-06-18",
                    "server_name": "bakingmoney",
                    "server_version": "2.0.0",
                    "capability_names": ["tools"],
                },
                "tools_list": {
                    "ok": True,
                    "observed_at": "2026-11-29T08:44:34Z",
                    "tool_names": ["get_analysis"],
                    "retained_count": 1,
                    "complete": True,
                    "partial": False,
                    "limited": False,
                },
            },
        },
        "response-delivery": {
            "status": "ok",
            "state": "accepted",
            "observed_at": "2026-11-29T08:44:35Z",
            "limited": False,
            "details": {
                "disposition": "accepted",
                "attempts": 1,
                "accepted": 1,
                "completed": 1,
                "terminal_failures": 0,
            },
        },
    },
}


class _JsonHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"ok": True}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


class _RunningServer:
    def __init__(self, handler):
        self.server = HTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self.server.server_port

    def __exit__(self, exc_type, exc_value, traceback):
        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()


class HealthContractTests(unittest.TestCase):
    def test_bakingmoney_health_endpoint_identifies_the_server(self):
        with _RunningServer(web_server.BakingMoneyHandler) as port:
            result = start.bakingmoney_health(port=port)

        self.assertTrue(result.usable)
        self.assertIn("BakingMoney", result.message)

    def test_loopback_json_probe_ignores_proxy_environment(self):
        with _RunningServer(_JsonHandler) as port:
            with mock.patch.dict(
                os.environ,
                {"HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""},
            ):
                payload = start.read_json_url(f"http://127.0.0.1:{port}/health")

        self.assertEqual(payload, {"ok": True})

    def test_tunnel_health_accepts_complete_remote_path_evidence(self):
        with mock.patch.object(start, "read_json_url", return_value=HEALTHY_TUNNEL_SNAPSHOT):
            result = start.tunnel_health()

        self.assertTrue(result.usable)
        self.assertIn("control-plane polling", result.message)
        self.assertIn("same-child MCP discovery", result.message)
        self.assertIn("response delivery", result.message)
        self.assertIn("does not verify", result.message)

    def test_tunnel_health_rejects_ready_listener_without_observed_mcp(self):
        snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
        snapshot["components"]["mcp"] = {
            "status": "unknown",
            "state": "not_observed",
            "limited": False,
            "details": {
                "channel": "main",
                "transport": "stdio",
                "child_state": "running",
                "initialize_epoch": 0,
                "evidence": "same_child",
                "initialize": {"ok": False, "identity_complete": False, "limited": False},
                "tools_list": {
                    "ok": False,
                    "tool_names": [],
                    "retained_count": 0,
                    "complete": False,
                    "partial": False,
                    "limited": False,
                },
            },
        }

        with mock.patch.object(start, "read_json_url", return_value=snapshot):
            result = start.tunnel_health()

        self.assertFalse(result.usable)
        self.assertIn("MCP child is running", result.message)
        self.assertIn("no forwarded MCP discovery", result.message)


if __name__ == "__main__":
    unittest.main()
