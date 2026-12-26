"""Opt-in regression with the real tunnel binary and an isolated API boundary.

Set BAKINGMONEY_TUNNEL_CLIENT_TEST_EXE to tunnel-client.exe to run. No hosted
control plane, secrets, live API, database or company artifacts are used.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

import start


TUNNEL_EXE = os.environ.get("BAKINGMONEY_TUNNEL_CLIENT_TEST_EXE")


@unittest.skipUnless(TUNNEL_EXE, "set BAKINGMONEY_TUNNEL_CLIENT_TEST_EXE for real tunnel regression")
class TunnelInitializationTests(unittest.TestCase):
    @contextmanager
    def tunnel(self, legacy=False):
        with tempfile.TemporaryDirectory(prefix="bm-handshake-") as directory:
            root = Path(directory)
            calls = root / "calls.jsonl"
            wrapper = root / "bridge.py"
            wrapper.write_text(
                "import json, sys, os, threading, time\nfrom pathlib import Path\n"
                f"stop_file = Path({str(root / 'stop')!r})\n"
                "def stop_when_requested():\n"
                "    while not stop_file.exists(): time.sleep(.02)\n"
                "    os._exit(0)\n"
                "threading.Thread(target=stop_when_requested, daemon=True).start()\n"
                f"sys.path.insert(0, {str(Path(__file__).parent)!r})\n"
                "import bakingmoney_mcp_server as bridge\n"
                f"receipts = Path({str(calls)!r})\n"
                "def fake_api(arguments):\n"
                "    with receipts.open('a', encoding='utf8') as stream:\n"
                "        stream.write(json.dumps(arguments) + '\\n')\n"
                "    return {'status_code': 200, 'data': arguments}\n"
                "bridge.call_api = fake_api\nbridge.main()\n",
                encoding="utf8",
            )
            identity = root / "identity.json"
            identity.write_text('{"tunnel_id":"tunnel_22222222222222222222222222222222"}', encoding="utf8")
            config = root / "profile.yaml"
            with patch.object(start, "TUNNEL_IDENTITY", identity), patch.object(start, "TUNNEL_CONFIG", config), \
                    patch.object(start, "PYTHON", Path(sys.executable)), patch.object(start, "MCP_BRIDGE", wrapper):
                start.generate_tunnel_config()
            if legacy:
                # Positive control: the deployed configuration before this fix.
                config.write_text(config.read_text(encoding="utf8").replace(
                    "  stdio_send_initialized_notification: true\n", ""), encoding="utf8")
            # Use a clean environment: no real keys or MCP overrides can make
            # the generated configuration pass accidentally.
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

                yield send, calls, connection, opener
            finally:
                process.terminate()
                # Windows parent termination does not stop its stdio child.
                # Ask only this test wrapper to exit, then wait for pipe EOF.
                (root / "stop").touch()
                process.wait(timeout=5)
                reader.join(timeout=3)
                self.assertFalse(reader.is_alive(), "isolated stdio child did not exit")
                process.stdout.close()

    def initialize(self, send, request_id):
        status, response = send("initialize", request_id, {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "bakingmoney-regression", "version": "1"}})
        self.assertEqual(status, 200, response)
        self.assertEqual(response["result"]["serverInfo"]["name"], "bakingmoney")

    def test_old_configuration_reproduces_409_with_running_child(self):
        with self.tunnel(legacy=True) as (send, calls, connection, opener):
            self.initialize(send, 1)
            send("notifications/initialized")
            self.assertEqual(send("tools/list", 2)[0], 200)
            self.initialize(send, 3)
            self.assertEqual(send("tools/list", 30, {"_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {}}})[0], 200)
            status, response = send("tools/call", 4, {"name": "upload_evaluation_file", "arguments": {
                "symbol": "TEST", "run_id": "isolated", "json_body": {"filename": "original.json"}}})
            self.assertEqual(status, 409)
            self.assertEqual(response["error"]["code"], -32002)
            self.assertEqual(response["error"]["data"], {
                "origin": "tunnel-client", "error_type": "mcp_initialization_required"})
            self.assertFalse(calls.exists(), "rejection must happen before the API write")
            health = json.load(opener.open(connection["health_url"].replace("/readyz", "/health?details=true"), timeout=3))
            self.assertTrue(health["live"])
            self.assertEqual(health["components"]["mcp"]["details"]["child_state"], "running")
            send("notifications/initialized")
            self.assertEqual(send("tools/list", 5)[0], 200)

    def test_generated_configuration_completes_each_handshake_before_uploads(self):
        with self.tunnel() as (send, calls, _, __):
            # An operational request before any initialize remains rejected.
            self.assertEqual(send("tools/list", 0)[0], 409)
            self.initialize(send, 1)
            self.assertEqual(send("tools/list", 2)[0], 200)
            self.initialize(send, 3)
            self.assertEqual(send("tools/list", 4)[0], 200)
            # A late upstream notification is harmless after the tunnel shim.
            self.assertEqual(send("notifications/initialized")[0], 200)
            payloads = [{"filename": f"original-{i}.json", "content": "exact original \u2192 " + str(i)} for i in range(8)]

            def upload(i):
                arguments = {"symbol": "TEST", "run_id": "isolated", "json_body": payloads[i]}
                name = "upload_evaluation_file"
                if i % 2:
                    name = "call_bakingmoney_api"
                    arguments = {"method": "POST", "path": "/api/evaluations/TEST/isolated/files", "json_body": payloads[i]}
                status, response = send("tools/call", 10 + i, {"name": name, "arguments": arguments})
                self.assertEqual(status, 200, response)
                self.assertFalse(response["result"]["isError"], response)
                self.assertEqual(response["result"]["structuredContent"]["data"]["json_body"], payloads[i])

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(upload, range(8)))
            receipts = [json.loads(line) for line in calls.read_text(encoding="utf8").splitlines()]
            self.assertEqual(len(receipts), 8, "writes must occur exactly once without transport retries")
            self.assertCountEqual([receipt["json_body"] for receipt in receipts], payloads)


if __name__ == "__main__":
    unittest.main()
