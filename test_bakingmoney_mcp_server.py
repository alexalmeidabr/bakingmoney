import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import bakingmoney_mcp_server


class McpUnicodeTransportTests(unittest.TestCase):
    def test_utf8_request_survives_windows_legacy_stdio_encoding(self):
        request = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {
                "name": "call_bakingmoney_api",
                "arguments": {"method": "POST", "path": "/api/analysis/ASML/agent-scenarios",
                              "json_body": {"business_summary": "€ — 2029–30"}},
            },
        }
        code = (
            "import bakingmoney_mcp_server as m; "
            "m.call_api = lambda args: {'status_code': 200, 'data': args['json_body']}; "
            "m.main()"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            input=(json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=Path(__file__).parent,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
            timeout=10,
            check=True,
        )
        response = json.loads(result.stdout)
        self.assertEqual(
            response["result"]["structuredContent"]["data"]["business_summary"],
            "€ — 2029–30",
        )

    def test_version_delete_is_allowed_only_for_explicit_version_path(self):
        path = "/api/analysis/ASML/versions/864"
        self.assertTrue(any(pattern.fullmatch(path) for pattern in bakingmoney_mcp_server.ROUTES["DELETE"]))
        self.assertEqual(
            bakingmoney_mcp_server.ENDPOINT_BY_NAME["delete_analysis_version"],
            ("DELETE", "/api/analysis/{symbol}/versions/{version_id}"),
        )


if __name__ == "__main__":
    unittest.main()
