"""Opt-in regression with the installed tunnel binary and isolated local API.

Set BAKINGMONEY_TUNNEL_CLIENT_TEST_EXE to tunnel-client.exe to run. No hosted
control plane, secrets, live database or company artifacts are used.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

import bakingmoney_mcp_server as bridge
from background_jobs import JobManager
import start
from test_mcp_http import RunningMcpApp
import web_server as web


TUNNEL_EXE = os.environ.get("BAKINGMONEY_TUNNEL_CLIENT_TEST_EXE")


@unittest.skipUnless(TUNNEL_EXE, "set BAKINGMONEY_TUNNEL_CLIENT_TEST_EXE for real tunnel regression")
class TunnelInitializationTests(unittest.TestCase):
    @contextmanager
    def tunnel(self):
        with tempfile.TemporaryDirectory(prefix="bm-http-tunnel-") as directory, ExitStack() as stack:
            root = Path(directory)
            jobs = JobManager(root / "operations.db")
            stack.callback(jobs.close)
            stack.enter_context(patch.object(web, "get_job_manager", return_value=jobs))
            app = RunningMcpApp()
            app.start()
            stack.callback(app.stop)
            identity, config = root / "identity.json", root / "profile.yaml"
            identity.write_text('{"tunnel_id":"tunnel_22222222222222222222222222222222"}', encoding="utf8")
            with patch.object(start, "TUNNEL_IDENTITY", identity), patch.object(start, "TUNNEL_CONFIG", config):
                start.generate_tunnel_config()
            generated = config.read_text(encoding="utf8")
            # Refuse to launch any command binding or a live HTTP target. Only
            # the already-tested production URL is changed to a test port.
            self.assertNotIn("commands:", generated)
            self.assertIn("url: http://127.0.0.1:8080/mcp", generated)
            config.write_text(generated.replace("url: http://127.0.0.1:8080/mcp",
                                                f"url: http://127.0.0.1:{app.port}/mcp"), encoding="utf8")
            env = {k: v for k, v in os.environ.items() if k.upper() in {
                "PATH", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "WINDIR", "COMSPEC"}}
            env["CONTROL_PLANE_API_KEY"] = "local-test-only"
            connection_file = root / "connection.json"
            process = subprocess.Popen([
                TUNNEL_EXE, "dev", "proxy", "--profile-file", str(config),
                "--health-listen-addr", "127.0.0.1:0", "--url-file", str(connection_file),
            ], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            logs = []
            def read_logs():
                for line in process.stdout:
                    logs.append(line)
            reader = threading.Thread(target=read_logs, daemon=True)
            reader.start()
            try:
                deadline = time.monotonic() + 15
                while not connection_file.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(.05)
                self.assertTrue(connection_file.exists(), b"".join(logs).decode("utf8", errors="replace")[-3000:])
                connection = json.loads(connection_file.read_text(encoding="utf8"))
                opener = build_opener(ProxyHandler({}))

                def send(method, request_id=None, params=None):
                    body = {"jsonrpc": "2.0", "method": method}
                    if request_id is not None:
                        body["id"] = request_id
                    if params is not None:
                        body["params"] = params
                    request = Request(connection["mcp_url"], data=json.dumps(body).encode(), headers={
                        "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
                    try:
                        response = opener.open(request, timeout=10)
                    except HTTPError as error:
                        response = error
                    with response:
                        data = response.read()
                        return response.code, json.loads(data) if data else None

                yield send, app, connection, opener
            finally:
                process.terminate()
                process.wait(timeout=5)
                reader.join(timeout=3)
                self.assertFalse(reader.is_alive(), "isolated tunnel did not exit")
                process.stdout.close()

    def initialize(self, send, request_id):
        status, response = send("initialize", request_id, {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "bakingmoney-regression", "version": "1"}})
        self.assertEqual(status, 200, response)
        self.assertEqual(response["result"]["serverInfo"]["name"], "bakingmoney")

    def upload(self, send, request_id, body, generic=False):
        name = "upload_evaluation_file"
        arguments = {"symbol": "TEST", "run_id": "isolated", "json_body": body}
        if generic:
            name = "call_bakingmoney_api"
            arguments = {"method": "POST", "path": "/api/evaluations/TEST/isolated/files", "json_body": body}
        return send("tools/call", request_id, {"name": name, "arguments": arguments})

    def test_retained_connector_recovers_after_endpoint_restart_without_initialize(self):
        with self.tunnel() as (send, app, connection, opener):
            self.initialize(send, 1)
            self.assertEqual(self.upload(send, 2, {"filename": "before.json"})[0], 200)
            app.stop()
            status, _ = self.upload(send, 3, {"filename": "not-dispatched.json"})
            self.assertGreaterEqual(status, 400)
            self.assertEqual(app.receipts, [{"filename": "before.json"}])
            app.start()
            # Keep the same tunnel and caller state. A modern read must not
            # conceal a broken legacy upload gate after the target returns.
            self.assertEqual(send("tools/list", 4, {"_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {}}})[0], 200)
            status, response = self.upload(send, 5, {"filename": "after.json"})
            self.assertEqual(status, 200, response)
            self.assertFalse(response["result"]["isError"], response)
            self.assertEqual(app.receipts, [{"filename": "before.json"}, {"filename": "after.json"}])
            health_url = connection["health_url"].replace("/readyz", "/health?details=true")
            with opener.open(health_url, timeout=3) as response:
                health = json.load(response)
            self.assertEqual(health["components"]["mcp"]["details"]["transport"], "http-streamable")
            with patch.object(start, "read_json_url", return_value=health):
                self.assertEqual(start.current_tunnel_health().reason, "verification_pending")

    def test_concurrent_uploads_and_uncertain_write_are_never_replayed(self):
        with self.tunnel() as (send, app, _, __):
            self.initialize(send, 1)
            self.initialize(send, 2)
            self.assertEqual(send("notifications/initialized")[0], 202)
            payloads = [{"filename": f"original-{i}.json", "content": "exact original \u2192 " + str(i)} for i in range(8)]
            def upload(i):
                status, response = self.upload(send, 10 + i, payloads[i], generic=bool(i % 2))
                self.assertEqual(status, 200, response)
                self.assertFalse(response["result"]["isError"], response)
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(upload, range(8)))
            uncertain = {"filename": "uncertain.json", "disconnect": True}
            status, response = self.upload(send, 30, uncertain)
            self.assertEqual(status, 200, response)
            self.assertTrue(response["result"]["isError"], response)
            # Lose the outer MCP response after the isolated API has already
            # recorded its write. The real tunnel must not resend that POST.
            app.server.drop_next_mcp_response = True
            lost_response = {"filename": "response-lost-after-commit.json"}
            status, _ = self.upload(send, 31, lost_response)
            self.assertGreaterEqual(status, 400)
            self.assertEqual(send("tools/list", 32)[0], 200)
            self.assertCountEqual(app.receipts, payloads + [uncertain, lost_response])


if __name__ == "__main__":
    unittest.main()
