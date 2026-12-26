"""Loopback MCP transport tests; all API writes are isolated fake receipts."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import bakingmoney_mcp_server as bridge
from background_jobs import JobManager
import web_server as web


HTTPConnection = http.client.HTTPConnection
UPLOAD_PATH = "/api/evaluations/TEST/isolated/files"


class DroppedMcpResponse(Exception):
    pass


class TestAppHandler(web.BakingMoneyHandler):
    def send_response(self, code, message=None):
        if self.path == "/mcp" and getattr(self.server, "drop_next_mcp_response", False):
            self.server.drop_next_mcp_response = False
            self.close_connection = True
            self.connection.shutdown(2)
            raise DroppedMcpResponse
        return super().send_response(code, message)

    def do_POST(self):
        if self.path != UPLOAD_PATH:
            try:
                return super().do_POST()
            except DroppedMcpResponse:
                return
        payload = self._read_json_body()
        with self.server.receipt_lock:
            self.server.receipts.append(payload)
        if payload.get("disconnect"):
            self.close_connection = True
            self.connection.shutdown(2)
            return
        return self._send_json({"stored": payload}, status=payload.get("http_status", 200))

    def log_message(self, *_):
        pass


class RunningMcpApp:
    def __init__(self):
        self.receipts = []
        self.receipt_lock = threading.Lock()
        self.port = 0
        self.server = None

    def start(self):
        with patch.object(web, "BakingMoneyHandler", TestAppHandler):
            self.server = web.create_http_server(("127.0.0.1", self.port))
        self.port = self.server.server_port
        self.server.receipts = self.receipts
        self.server.receipt_lock = self.receipt_lock
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(3)
            self.server = None

    def request(self, method="POST", path="/mcp", payload=None, headers=None, raw=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            body = raw if raw is not None else json.dumps(payload).encode("utf8")
            connection.request(method, path, body=body if method == "POST" else None,
                               headers={"Content-Type": "application/json", **(headers or {})})
            response = connection.getresponse()
            data = response.read()
            try:
                payload = json.loads(data) if data else None
            except ValueError:
                payload = data.decode("utf8", errors="replace")
            return response.status, payload, dict(response.getheaders())
        finally:
            connection.close()


class McpHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.jobs = JobManager(Path(self.tmp.name) / "operations.db")
        self.addCleanup(self.jobs.close)
        self.jobs_patch = patch.object(web, "get_job_manager", return_value=self.jobs)
        self.jobs_patch.start()
        self.addCleanup(self.jobs_patch.stop)
        self.app = RunningMcpApp()
        self.app.start()
        self.addCleanup(self.app.stop)

    def call(self, name="upload_evaluation_file", body=None, request_id=1):
        arguments = {"symbol": "TEST", "run_id": "isolated", "json_body": body or {"filename": "original.json"}}
        if name == "call_bakingmoney_api":
            arguments = {"method": "POST", "path": UPLOAD_PATH, "json_body": body}
        return self.app.request(payload={"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                                         "params": {"name": name, "arguments": arguments}})

    def test_stateless_tools_survive_endpoint_restart_without_new_initialize(self):
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        status, response, headers = self.app.request(payload=request)
        self.assertEqual(status, 200)
        self.assertIn("upload_evaluation_file", [tool["name"] for tool in response["result"]["tools"]])
        self.assertNotIn("Mcp-Session-Id", headers)
        self.app.stop()
        self.app.start()
        self.assertEqual(self.app.request(payload=request)[0], 200)
        status, response, _ = self.call(body={"filename": "after-restart.json"})
        self.assertEqual(status, 200)
        self.assertFalse(response["result"]["isError"], response)
        self.assertEqual(self.app.receipts, [{"filename": "after-restart.json"}])

    def test_concurrent_named_and_generic_uploads_are_forwarded_once(self):
        payloads = [{"filename": f"original-{i}.json", "content": "original \u2192 " + str(i)} for i in range(8)]
        def upload(i):
            status, response, _ = self.call("upload_evaluation_file" if i % 2 else "call_bakingmoney_api", payloads[i], i)
            self.assertEqual(status, 200, response)
            self.assertFalse(response["result"]["isError"], response)
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(upload, range(8)))
        self.assertCountEqual(self.app.receipts, payloads)

    def test_uncertain_write_is_reported_without_replay(self):
        body = {"filename": "uncertain.json", "disconnect": True}
        status, response, _ = self.call(body=body)
        self.assertEqual(status, 200)
        self.assertTrue(response["result"]["isError"], response)
        self.assertEqual(self.app.receipts, [body])
        self.assertEqual(self.call(body={"filename": "next.json"})[0], 200)
        self.assertEqual(len(self.app.receipts), 2)

    def test_lost_mcp_response_after_api_write_does_not_repeat_write(self):
        body = {"filename": "response-lost-after-commit.json"}
        self.app.server.drop_next_mcp_response = True
        with self.assertRaises(http.client.RemoteDisconnected):
            self.call(body=body)
        self.assertEqual(self.app.receipts, [body])
        self.assertEqual(self.call(body={"filename": "next.json"})[0], 200)
        self.assertEqual(len(self.app.receipts), 2)

    def test_envelope_does_not_hold_api_admission_or_lease(self):
        with patch.object(web, "get_job_manager", side_effect=AssertionError("MCP envelope must not acquire an API lease")):
            self.assertEqual(self.call()[0], 200)

    def test_real_inner_api_keeps_maintenance_and_business_lease_guards(self):
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "call_bakingmoney_api", "arguments": {"method": "GET", "path": "/api/analysis"}}}
        with web._activity_gate.enter(exclusive=True):
            status, response, _ = self.app.request(payload=request)
        self.assertEqual(status, 200)
        self.assertEqual(response["result"]["structuredContent"]["status_code"], 409)
        request["params"]["arguments"] = {"method": "PUT", "path": "/api/configuration/general", "json_body": {}}
        with self.jobs.mutation(("configuration",)):
            status, response, _ = self.app.request(payload=request)
        self.assertEqual(status, 200)
        self.assertEqual(response["result"]["structuredContent"]["status_code"], 409)
        self.assertEqual(self.app.receipts, [])

    def test_api_allowlist_and_http_failures_remain_enforced(self):
        for path in ("http://example.invalid/", "/mcp", "/api/../../outside"):
            request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "call_bakingmoney_api", "arguments": {"method": "POST", "path": path}}}
            status, response, _ = self.app.request(payload=request)
            self.assertEqual(status, 200)
            self.assertTrue(response["result"]["isError"], response)
        self.assertEqual(self.app.receipts, [])
        for code in (409, 502):
            body = {"filename": f"rejected-{code}.json", "http_status": code}
            status, response, _ = self.call(body=body)
            self.assertEqual(status, 200)
            self.assertTrue(response["result"]["isError"], response)
            self.assertEqual(response["result"]["structuredContent"]["status_code"], code)
        self.assertEqual(len(self.app.receipts), 2)

    def test_origin_host_and_content_type_guards_reject_before_write(self):
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        for headers, expected in (({"Origin": "https://evil.invalid"}, 403),
                                  ({"Host": "evil.invalid"}, 403),
                                  ({"Content-Type": "text/plain"}, 415)):
            with self.subTest(headers=headers):
                self.assertEqual(self.app.request(payload=request, headers=headers)[0], expected)
        self.assertEqual(self.app.receipts, [])

    def test_invalid_json_and_envelopes_do_not_dispatch(self):
        for raw, code in ((b"{", -32700), (b"[]", -32600), (b"null", -32600),
                          (b'{"jsonrpc":"2.0","id":NaN,"method":"tools/list"}', -32700),
                          (b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":[]}', -32600)):
            status, response, _ = self.app.request(raw=raw)
            self.assertEqual(status, 400)
            self.assertEqual(response["error"]["code"], code)
        self.assertEqual(self.app.receipts, [])

    def test_malformed_tool_parameters_return_rpc_error_without_disconnect(self):
        for params in ({"name": []}, {"name": {}}, {"name": "upload_evaluation_file", "arguments": []}):
            status, response, _ = self.app.request(payload={"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": params})
            self.assertEqual(status, 200)
            self.assertEqual(response["id"], 7)
            self.assertEqual(response["error"]["code"], -32602)
        self.assertEqual(self.app.receipts, [])

    def test_nonfinite_and_nonstring_initialize_versions_are_rejected(self):
        status, response, _ = self.app.request(raw=b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1e400}}')
        self.assertEqual(status, 400)
        self.assertEqual(response["error"]["code"], -32700)
        status, response, _ = self.app.request(payload={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": []}})
        self.assertEqual(status, 200)
        self.assertEqual(response["error"]["code"], -32602)
        status, response, _ = self.app.request(raw=b'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"\\ud800"}}')
        self.assertEqual(status, 200)
        self.assertEqual(response["error"]["code"], -32602)

    def test_request_size_and_framing_are_bounded_before_dispatch(self):
        for headers, expected in (({"Content-Length": "8000001"}, 413),
                                  ({"Content-Length": "-1"}, 400),
                                  ({"Transfer-Encoding": "chunked"}, 400)):
            with self.subTest(headers=headers):
                # Send headers first: the server rejects the framing before
                # the body. Unread bytes on Windows can reset a closing socket
                # and discard the response to an intentionally invalid body.
                self.assertEqual(self.app.request(raw=b"", headers=headers)[0], expected)
        self.assertEqual(self.app.receipts, [])

    def test_notifications_methods_and_health_identity(self):
        self.assertEqual(self.app.request(payload={"jsonrpc": "2.0", "method": "notifications/initialized"})[:2], (202, None))
        for method in ("GET", "DELETE", "HEAD"):
            status, _, headers = self.app.request(method=method)
            self.assertEqual(status, 405)
            self.assertEqual(headers["Allow"], "POST")
        status, response, _ = self.app.request(method="GET", path="/mcp/health")
        self.assertEqual(status, 200)
        self.assertEqual(response, {"schema_version": 1, "app": "BakingMoney", "transport": "http-stateless", "path": "/mcp"})


if __name__ == "__main__":
    unittest.main()
