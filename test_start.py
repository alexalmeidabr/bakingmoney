import copy
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

import start
import web_server

ORIGINAL_MOBILE_START = start.start_optional_mobile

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


UNOBSERVED_DELIVERY = {
    # Actual v0.0.21 health contract before the first response is delivered.
    "status": "unknown",
    "state": "not_observed",
    "limited": False,
    "details": {
        "in_progress": 0, "disposition": "not_observed", "attempts": 0,
        "retries": 0, "accepted": 0, "completed": 0, "terminal_failures": 0,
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


def _redirect_handler(location):
    class RedirectHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", location)
            self.end_headers()

        def log_message(self, format, *args):
            return

    return RedirectHandler


class _RawResponseServer:
    def __init__(self, chunks, delay=0):
        self.chunks = chunks
        self.delay = delay
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self):
        connection = None
        try:
            connection, _ = self.listener.accept()
            connection.recv(4096)
            for chunk in self.chunks:
                connection.sendall(chunk)
                if self.delay:
                    time.sleep(self.delay)
        except OSError:
            pass
        finally:
            if connection is not None:
                connection.close()
            self.listener.close()

    def __enter__(self):
        self.thread.start()
        return self.port

    def __exit__(self, exc_type, exc_value, traceback):
        self.thread.join(timeout=3)
        if self.thread.is_alive():
            self.listener.close()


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
    def test_stateless_http_transport_is_pending_without_claiming_stdio_discovery(self):
        snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
        snapshot["components"]["mcp"] = {
            "status": "unknown", "state": "not_observed", "limited": False,
            "reason_code": "same_child_evidence_unavailable", "details": {
                "channel": "main", "transport": "http-streamable", "evidence": "unsupported_transport",
                "startup_probe": {"state": "succeeded", "observed_at": "2026-12-26T09:00:00Z"}}}
        with mock.patch.object(start, "read_json_url", return_value=snapshot):
            result = start.current_tunnel_health()
        self.assertEqual(result.reason, "verification_pending")
        self.assertIn("does not observe forwarded discovery for HTTP", result.message)
        for state in ("pending", "failed", "timed_out", "auth_required"):
            snapshot["components"]["mcp"]["details"]["startup_probe"]["state"] = state
            with mock.patch.object(start, "read_json_url", return_value=snapshot):
                result = start.current_tunnel_health()
            self.assertFalse(result.usable)
            self.assertNotEqual(result.reason, "verification_pending")

    def test_current_launcher_rejects_reuse_of_legacy_stdio_transport(self):
        with mock.patch.object(start, "read_json_url", return_value=HEALTHY_TUNNEL_SNAPSHOT):
            result = start.current_tunnel_health()
        self.assertFalse(result.usable)
        self.assertEqual(result.reason, "transport_migration")

    def test_stateless_endpoint_identity_is_required(self):
        with _RunningServer(web_server.BakingMoneyHandler) as port:
            self.assertTrue(start.mcp_bridge_health(port).usable)
        with _RunningServer(_JsonHandler) as port:
            self.assertFalse(start.mcp_bridge_health(port).usable)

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

    def test_bakingmoney_identity_probe_rejects_redirect_to_healthy_server(self):
        with _RunningServer(web_server.BakingMoneyHandler) as healthy_port:
            location = f"http://127.0.0.1:{healthy_port}/api/health"
            with _RunningServer(_redirect_handler(location)) as redirect_port:
                result = start.bakingmoney_health(port=redirect_port)

        self.assertFalse(result.usable)

    def test_loopback_json_probe_converts_bad_http_and_recursive_json_to_unverified(self):
        with _RawResponseServer([b"not-http\r\n\r\n"]) as port:
            self.assertIsNone(start.read_json_url(f"http://127.0.0.1:{port}/health"))

        recursive_body = b'{"ok":true}'
        response = (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
            + str(len(recursive_body)).encode("ascii")
            + b"\r\n\r\n"
            + recursive_body
        )
        with _RawResponseServer([response]) as port:
            with mock.patch.object(start.json, "loads", side_effect=RecursionError):
                self.assertIsNone(start.read_json_url(f"http://127.0.0.1:{port}/health"))

    def test_loopback_json_probe_enforces_total_elapsed_timeout(self):
        body = b'{"ok":true}'
        header = (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: "
            + str(len(body)).encode("ascii")
            + b"\r\n\r\n"
        )
        chunks = [header] + [bytes([byte]) for byte in body]
        with _RawResponseServer(chunks, delay=0.05) as port:
            started = time.monotonic()
            with mock.patch.object(start, "HTTP_TIMEOUT", 0.1):
                payload = start.read_json_url(f"http://127.0.0.1:{port}/health")
            elapsed = time.monotonic() - started

        self.assertIsNone(payload)
        self.assertLess(elapsed, 0.4)

    def test_tunnel_health_accepts_complete_remote_path_evidence(self):
        with mock.patch.object(start, "read_json_url", return_value=HEALTHY_TUNNEL_SNAPSHOT):
            result = start.tunnel_health()

        self.assertTrue(result.usable)
        self.assertIn("control-plane polling", result.message)
        self.assertIn("same-child MCP discovery", result.message)
        self.assertIn("response delivery", result.message)
        self.assertIn("does not verify", result.message)

    def test_initialized_session_without_tool_list_is_pending_not_broken(self):
        # December 25 operator snapshot: initialize epoch 2, no tools/list in
        # that epoch, while eight responses have been accepted and completed.
        snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
        mcp = snapshot["components"]["mcp"]
        mcp["state"] = "initialized"
        mcp["details"]["initialize_epoch"] = 2
        mcp["details"]["tools_list"] = {
            "ok": False, "tool_names": [], "retained_count": 0,
            "complete": False, "partial": False, "limited": False,
        }
        snapshot["components"]["response-delivery"]["details"].update(accepted=8, completed=8)
        with mock.patch.object(start, "read_json_url", return_value=snapshot):
            result = start.tunnel_health()
        self.assertFalse(result.usable)
        self.assertEqual(result.reason, "verification_pending")
        self.assertIn("initialized", result.message)
        self.assertIn("tool-list", result.message)

    def test_first_poll_without_failure_is_pending_not_unhealthy(self):
        snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
        control = snapshot["components"]["control-plane"]
        control["status"] = "unknown"
        control["details"].pop("last_success")
        with mock.patch.object(start, "read_json_url", return_value=snapshot):
            result = start.tunnel_health()
        self.assertFalse(result.usable)
        self.assertEqual(result.reason, "verification_pending")
        self.assertIn("first successful", result.message)

    def test_unknown_polling_with_missing_or_failed_evidence_still_fails(self):
        for change in ({"consecutive_failures": 1}, {"consecutive_failures": False},
                       {"last_attempt": ""}, {"consecutive_failures": None}):
            with self.subTest(change=change):
                snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
                control = snapshot["components"]["control-plane"]
                control["status"] = "unknown"
                control["details"].pop("last_success")
                control["details"].update(change)
                with mock.patch.object(start, "read_json_url", return_value=snapshot):
                    result = start.tunnel_health()
                self.assertFalse(result.usable)
                self.assertIsNone(result.reason)

    def test_pending_poll_does_not_hide_failed_mcp_or_delivery(self):
        for component in ("mcp", "response-delivery"):
            with self.subTest(component=component):
                snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
                control = snapshot["components"]["control-plane"]
                control["status"] = "unknown"
                control["details"].pop("last_success")
                snapshot["components"][component]["status"] = "degraded"
                with mock.patch.object(start, "read_json_url", return_value=snapshot):
                    result = start.tunnel_health()
                self.assertFalse(result.usable)
                self.assertIsNone(result.reason)

    def test_expired_or_malformed_first_poll_is_not_pending(self):
        for age, deadline in ((36, 35), (-1, 35), ("5", 35), (5, None), (5, 0)):
            with self.subTest(age=age, deadline=deadline):
                snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
                control = snapshot["components"]["control-plane"]
                control["status"] = "unknown"
                control["details"].pop("last_success")
                control["details"].update(current_poll_age_seconds=age, deadline_seconds=deadline)
                with mock.patch.object(start, "read_json_url", return_value=snapshot):
                    result = start.tunnel_health()
                self.assertFalse(result.usable)
                self.assertIsNone(result.reason)

    def test_pending_tool_list_still_requires_verified_mcp_identity(self):
        for section, change in (
            ("mcp", {"limited": True}),
            ("details", {"child_state": "exited"}),
            ("details", {"channel": "other"}),
            ("initialize", {"server_name": "other"}),
            ("initialize", {"identity_complete": False}),
            ("tools_list", {"partial": True}),
            ("tools_list", {"limited": True}),
            ("tools_list", {"observed_at": "2026-12-25T10:55:56Z"}),
        ):
            with self.subTest(section=section, change=change):
                snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
                mcp = snapshot["components"]["mcp"]
                mcp["state"] = "initialized"
                mcp["details"]["tools_list"] = {
                    "ok": False, "tool_names": [], "retained_count": 0,
                    "complete": False, "partial": False, "limited": False,
                }
                target = mcp if section == "mcp" else mcp["details"]
                if section in ("initialize", "tools_list"):
                    target = target[section]
                target.update(change)
                with mock.patch.object(start, "read_json_url", return_value=snapshot):
                    result = start.tunnel_health()
                self.assertFalse(result.usable)
                self.assertIsNone(result.reason)

    def test_pending_verification_transitions_to_complete_evidence(self):
        pending = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
        pending["components"]["control-plane"]["status"] = "unknown"
        pending["components"]["control-plane"]["details"].pop("last_success")
        with mock.patch.object(start, "read_json_url", side_effect=[pending, HEALTHY_TUNNEL_SNAPSHOT]):
            with mock.patch.object(start.time, "sleep"):
                result = start.wait_for_health(start.tunnel_health)
        self.assertTrue(result.usable)
        self.assertIsNone(result.reason)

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

    def test_tunnel_health_rejects_malformed_evidence_types_without_crashing(self):
        mutations = (
            ("boolean schema version", lambda value: value.update(schema_version=True)),
            ("string liveness", lambda value: value.update(live="true")),
            ("string readiness", lambda value: value.update(ready="true")),
            (
                "string tool names",
                lambda value: value["components"]["mcp"]["details"]["tools_list"].update(
                    tool_names="get_analysis"
                ),
            ),
            (
                "null accepted counter",
                lambda value: value["components"]["response-delivery"]["details"].update(accepted=None),
            ),
            (
                "string completed counter",
                lambda value: value["components"]["response-delivery"]["details"].update(completed="1"),
            ),
        )
        for label, mutate in mutations:
            with self.subTest(label=label):
                snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
                mutate(snapshot)
                with mock.patch.object(start, "read_json_url", return_value=snapshot):
                    result = start.tunnel_health()
                self.assertFalse(result.usable)


class PortableTunnelConfigTests(unittest.TestCase):
    def test_restored_identity_generates_stateless_local_http_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "New PC BakingMoney"
            root.mkdir()
            identity = root / ".mcp-tunnel.json"
            identity.write_text('{"tunnel_id":"tunnel_abc123"}', encoding="utf-8")
            with mock.patch.object(start, "TUNNEL_IDENTITY", identity), mock.patch.object(start, "TUNNEL_CONFIG", root / "bakingmoney-tunnel.yaml"), mock.patch.object(start, "PYTHON", root / "venv" / "Scripts" / "python.exe"), mock.patch.object(start, "MCP_BRIDGE", root / "bakingmoney_mcp_server.py"):
                start.generate_tunnel_config()
                config = start.TUNNEL_CONFIG.read_text(encoding="utf-8")
            self.assertIn("tunnel_id: tunnel_abc123", config)
            self.assertIn("server_urls:", config)
            self.assertIn("url: http://127.0.0.1:8080/mcp", config)
            self.assertNotIn("commands:", config)
            self.assertNotIn("api_key: tunnel_", config)


class StartupOrchestrationTests(unittest.TestCase):
    def setUp(self):
        # This suite never reads the real mobile state or starts a gateway.
        patch = mock.patch.object(start, 'start_optional_mobile')
        self.mobile_start = patch.start()
        self.addCleanup(patch.stop)

    def pending_delivery_snapshot(self):
        snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
        mcp = snapshot["components"]["mcp"]
        mcp["state"] = "initialized"
        mcp["details"]["tools_list"] = {
            "ok": False, "tool_names": [], "retained_count": 0,
            "complete": False, "partial": False, "limited": False,
        }
        snapshot["components"]["response-delivery"] = copy.deepcopy(UNOBSERVED_DELIVERY)
        return snapshot

    def test_valid_unobserved_delivery_remains_pending_on_cold_start_and_reuse(self):
        snapshot = self.pending_delivery_snapshot()
        with mock.patch.object(start, "read_json_url", return_value=snapshot):
            result = start.tunnel_health()
        self.assertFalse(result.usable)
        self.assertEqual(result.reason, "verification_pending")
        for ports in ([False, False], [True, True]):
            with self.subTest(ports=ports):
                outcome = self.run_launcher(ports=ports, tunnel_health=result)
                self.assertEqual(outcome["result"], 0)
                self.assertEqual(outcome["stderr"], "")

    def test_malformed_or_contradictory_pending_delivery_fails_startup(self):
        mutations = [
            ("missing details", lambda d: d.pop("details")),
            ("null details", lambda d: d.update(details=None)),
            ("list details", lambda d: d.update(details=[])),
            ("empty details", lambda d: d.update(details={})),
            ("failed disposition", lambda d: d["details"].update(disposition="failed")),
            ("prior accepted timestamp", lambda d: d["details"].update(last_accepted="2026-12-25T10:55:58Z")),
            ("prior completed timestamp", lambda d: d["details"].update(last_completed="2026-12-25T10:55:58Z")),
        ]
        for counter in ("in_progress", "attempts", "retries", "accepted", "completed", "terminal_failures"):
            mutations.extend([
                (f"missing {counter}", lambda d, key=counter: d["details"].pop(key)),
                (f"nonzero {counter}", lambda d, key=counter: d["details"].update({key: 1})),
                (f"boolean {counter}", lambda d, key=counter: d["details"].update({key: False})),
                (f"string {counter}", lambda d, key=counter: d["details"].update({key: "0"})),
                (f"negative {counter}", lambda d, key=counter: d["details"].update({key: -1})),
            ])
        for label, mutate in mutations:
            with self.subTest(label=label):
                snapshot = self.pending_delivery_snapshot()
                mutate(snapshot["components"]["response-delivery"])
                with mock.patch.object(start, "read_json_url", return_value=snapshot):
                    result = start.tunnel_health()
                self.assertFalse(result.usable)
                self.assertIsNone(result.reason)
                for ports in ([False, False], [True, True]):
                    outcome = self.run_launcher(ports=ports, tunnel_health=result)
                    self.assertEqual(outcome["result"], 1)
                    self.assertTrue(outcome["stderr"])
                    self.assertNotIn("Startup is complete", outcome["stdout"])

    def test_pending_verification_does_not_advise_restart_or_fail_startup(self):
        for ports in ([True, True], [False, False]):
            with self.subTest(ports=ports):
                outcome = self.run_launcher(
                    ports=ports,
                    tunnel_health=start.HealthResult(False, "waiting for the first successful control-plane poll", "verification_pending"),
                )
                self.assertEqual(outcome["result"], 0)
                self.assertEqual(outcome["stderr"], "")
                self.assertIn("verification is pending", outcome["stdout"])
                self.assertNotIn("retry only the tunnel", outcome["stdout"])
                self.assertNotIn("Close or repair", outcome["stdout"])

    def run_launcher(self, *, ports, app_health=None, tunnel_health=None, waits=(), bridge_health=None):
        stdout = StringIO()
        stderr = StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(start.os, "name", "nt"))
            stack.enter_context(mock.patch.object(start.sys, "argv", ["start.py"]))
            stack.enter_context(mock.patch.object(start.Path, "is_file", return_value=True))
            stack.enter_context(mock.patch.object(start, "generate_tunnel_config"))
            stack.enter_context(mock.patch.object(start, "control_plane_key", return_value="test-control-plane-key"))
            stack.enter_context(mock.patch.object(start, "mcp_bridge_health", return_value=bridge_health or start.HealthResult(True, "stateless endpoint available")))
            port_mock = stack.enter_context(mock.patch.object(start, "port_open", side_effect=ports))
            app_mock = stack.enter_context(
                mock.patch.object(
                    start,
                    "bakingmoney_health",
                    return_value=app_health or start.HealthResult(True, "BakingMoney is healthy"),
                )
            )
            tunnel_mock = stack.enter_context(
                mock.patch.object(
                    start,
                    "tunnel_health",
                    return_value=tunnel_health or start.HealthResult(True, "tunnel evidence is healthy"),
                )
            )
            wait_side_effect = list(waits) if waits else lambda check: check()
            wait_mock = stack.enter_context(
                mock.patch.object(start, "wait_for_health", create=True, side_effect=wait_side_effect)
            )
            open_mock = stack.enter_context(mock.patch.object(start, "open_console"))
            with redirect_stdout(stdout), redirect_stderr(stderr):
                result = start.main()
        return {
            "result": result,
            "stdout": stdout.getvalue(),
            "stderr": stderr.getvalue(),
            "ports": port_mock,
            "app_health": app_mock,
            "tunnel_health": tunnel_mock,
            "wait": wait_mock,
            "open": open_mock,
        }

    def test_healthy_cold_start_opens_server_then_tunnel(self):
        outcome = self.run_launcher(
            ports=[False, False],
            waits=[
                start.HealthResult(True, "BakingMoney is healthy"),
                start.HealthResult(True, "verified tunnel evidence; does not verify a new ChatGPT request"),
            ],
        )

        self.assertEqual(outcome["result"], 0)
        self.assertEqual([call.args[0] for call in outcome["open"].call_args_list], ["server", "tunnel"])
        tunnel_environment = outcome["open"].call_args_list[1].args[1]
        self.assertEqual(tunnel_environment["CONTROL_PLANE_API_KEY"], "test-control-plane-key")
        self.assertIn("does not verify a new ChatGPT request", outcome["stdout"])
        self.assertNotIn("test-control-plane-key", outcome["stdout"] + outcome["stderr"])

    def test_running_old_app_requires_restart_before_starting_http_tunnel(self):
        outcome = self.run_launcher(ports=[True], bridge_health=start.HealthResult(False, "restart the BakingMoney Server window"))
        self.assertEqual(outcome["result"], 1)
        self.assertIn("restart the BakingMoney Server", outcome["stderr"])
        outcome["open"].assert_not_called()

    def test_failed_tunnel_start_can_retry_without_starting_server_again(self):
        stdout = StringIO()
        stderr = StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(start.os, "name", "nt"))
            stack.enter_context(mock.patch.object(start.sys, "argv", ["start.py"]))
            stack.enter_context(mock.patch.object(start.Path, "is_file", return_value=True))
            stack.enter_context(mock.patch.object(start, "generate_tunnel_config"))
            stack.enter_context(mock.patch.object(start, "control_plane_key", return_value="test-control-plane-key"))
            stack.enter_context(mock.patch.object(start, "mcp_bridge_health", return_value=start.HealthResult(True, "stateless endpoint available")))
            stack.enter_context(mock.patch.object(start, "port_open", side_effect=[False, False, True, False]))
            stack.enter_context(
                mock.patch.object(
                    start,
                    "bakingmoney_health",
                    return_value=start.HealthResult(True, "BakingMoney is healthy"),
                )
            )
            stack.enter_context(
                mock.patch.object(
                    start,
                    "wait_for_health",
                    create=True,
                    side_effect=[
                        start.HealthResult(True, "BakingMoney is healthy"),
                        start.HealthResult(False, "control-plane polling is not healthy"),
                        start.HealthResult(True, "BakingMoney is healthy"),
                        start.HealthResult(True, "tunnel remote-path evidence is healthy"),
                    ],
                )
            )
            open_mock = stack.enter_context(mock.patch.object(start, "open_console"))
            with redirect_stdout(stdout), redirect_stderr(stderr):
                first_result = start.main()
                second_result = start.main()

        self.assertEqual((first_result, second_result), (1, 0))
        self.assertEqual([call.args[0] for call in open_mock.call_args_list], ["server", "tunnel", "tunnel"])
        self.assertIn("already healthy; reusing", stdout.getvalue())

    def test_unrelated_listener_on_8080_is_not_assumed_to_be_bakingmoney(self):
        outcome = self.run_launcher(
            ports=[True],
            app_health=start.HealthResult(False, "the listener did not return the BakingMoney health identity"),
        )

        self.assertEqual(outcome["result"], 1)
        outcome["open"].assert_not_called()
        self.assertIn("Port 8080 is occupied", outcome["stderr"])
        self.assertIn("cannot be identified as healthy BakingMoney", outcome["stderr"])

    def test_occupied_tunnel_port_with_unusable_connection_is_rejected(self):
        snapshot = copy.deepcopy(HEALTHY_TUNNEL_SNAPSHOT)
        snapshot["components"]["control-plane"].update(status="degraded", state="backoff")
        with mock.patch.object(start, "read_json_url", return_value=snapshot):
            unusable_tunnel = start.tunnel_health()
        outcome = self.run_launcher(ports=[True, True], tunnel_health=unusable_tunnel)

        self.assertEqual(outcome["result"], 1)
        outcome["open"].assert_not_called()
        self.assertIn("Port 8081 is occupied", outcome["stderr"])
        self.assertIn("control-plane polling is not healthy", outcome["stderr"])

    def test_not_observed_tunnel_guidance_keeps_process_open_for_connector_discovery(self):
        not_observed = start.HealthResult(
            False,
            "the control plane is polling and the MCP child is running, but no forwarded MCP discovery has been observed",
            "mcp_not_observed",
        )
        outcome = self.run_launcher(ports=[True, True], tunnel_health=not_observed)

        self.assertEqual(outcome["result"], 0)
        self.assertIn("Startup is complete", outcome["stdout"])
        self.assertIn("waiting for ChatGPT connector discovery", outcome["stdout"])
        self.assertIn("Leave the tunnel window open", outcome["stdout"])
        self.assertEqual(outcome["stderr"], "")

    def test_cold_start_waiting_for_discovery_is_successful(self):
        outcome = self.run_launcher(
            ports=[False, False],
            waits=[
                start.HealthResult(True, "BakingMoney is healthy"),
                start.HealthResult(
                    False,
                    "the control plane is polling and the MCP child is running, but no forwarded MCP discovery "
                    "has been observed",
                    "mcp_not_observed",
                ),
            ],
        )

        self.assertEqual(outcome["result"], 0)
        self.assertEqual([call.args[0] for call in outcome["open"].call_args_list], ["server", "tunnel"])
        self.assertIn("Startup is complete", outcome["stdout"])
        self.assertIn("waiting for ChatGPT connector discovery", outcome["stdout"])
        self.assertEqual(outcome["stderr"], "")

    def test_busy_existing_server_is_retried_before_starting_only_tunnel(self):
        outcome = self.run_launcher(
            ports=[True, False],
            waits=[
                start.HealthResult(True, "BakingMoney recovered after a busy request"),
                start.HealthResult(True, "tunnel remote-path evidence is healthy"),
            ],
        )

        self.assertEqual(outcome["result"], 0)
        self.assertEqual([call.args[0] for call in outcome["open"].call_args_list], ["tunnel"])
        self.assertIs(outcome["wait"].call_args_list[0].args[0], outcome["app_health"])
        self.assertIn("reusing the existing server", outcome["stdout"])

    def test_healthy_existing_server_and_tunnel_are_reused(self):
        outcome = self.run_launcher(
            ports=[True, True],
            app_health=start.HealthResult(True, "BakingMoney is healthy"),
            tunnel_health=start.HealthResult(True, "verified historical tunnel evidence; does not verify a new request"),
        )

        self.assertEqual(outcome["result"], 0)
        outcome["open"].assert_not_called()
        self.assertIn("already healthy; reusing", outcome["stdout"])
        self.assertIn("does not verify a new request", outcome["stdout"])

    def test_mobile_hook_runs_after_mcp_work_for_cold_start_reuse_and_pending_paths(self):
        for ports, tunnel in (([False, False], None), ([True, True], None),
                ([True, True], start.HealthResult(False, 'pending', 'verification_pending')),
                ([False, False], start.HealthResult(False, 'pending', 'mcp_not_observed')),
                ([True, True], start.HealthResult(False, 'failed'))):
            with self.subTest(ports=ports, tunnel=tunnel):
                self.mobile_start.reset_mock()
                outcome = self.run_launcher(ports=ports, tunnel_health=tunnel)
                self.mobile_start.assert_called_once_with()
                self.assertEqual(outcome['result'], 1 if tunnel and tunnel.reason is None else 0)
                self.assertEqual(outcome['ports'].call_count, 2)

    def test_mobile_hook_is_not_run_for_unidentified_or_failed_desktop(self):
        self.run_launcher(ports=[True], app_health=start.HealthResult(False, 'unidentified'))
        self.mobile_start.assert_not_called()

    def test_mobile_failure_does_not_change_success_or_pending_mcp_results(self):
        # Exercise the real fail-open wrapper while its optional dependency fails.
        import mobile_startup
        with mock.patch.object(mobile_startup, 'launch_optional', side_effect=RuntimeError('SENSITIVE-EXCEPTION')):
            self.mobile_start.side_effect = ORIGINAL_MOBILE_START
            outcome = self.run_launcher(ports=[False, False])
        self.assertEqual(outcome['result'], 0)
        self.assertEqual([call.args[0] for call in outcome['open'].call_args_list], ['server', 'tunnel'])
        self.assertIn('helper is unavailable', outcome['stdout'])
        self.assertNotIn('SENSITIVE-EXCEPTION', outcome['stdout'] + outcome['stderr'])


if __name__ == "__main__":
    unittest.main()


