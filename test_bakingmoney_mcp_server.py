import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import bakingmoney_mcp_server


class McpUnicodeTransportTests(unittest.TestCase):
    def test_batch_transfer_and_compact_status_reach_http_with_bounded_json(self):
        cases = [
            ('upload_evaluation_batch', 'POST', '/api/evaluations/NVDA/run/files-batch',
             {'symbol': 'NVDA', 'run_id': 'run', 'json_body': {'files': []}}),
            ('read_evaluation_batch', 'POST', '/api/evaluations/NVDA/run/read-batch',
             {'symbol': 'NVDA', 'run_id': 'run', 'json_body': {'files': []}}),
            ('get_work_review_run', 'GET', '/api/review-runs/run?summary=1',
             {'run_id': 'run', 'query': {'summary': '1'}}),
            ('record_work_review_event', 'POST', '/api/review-runs/run/events?compact_receipt=1',
             {'run_id': 'run', 'query': {'compact_receipt': '1'}, 'json_body': {'event_id': 'stable'}}),
        ]
        for name, method, path, args in cases:
            with self.subTest(tool=name), patch.object(bakingmoney_mcp_server.http.client, 'HTTPConnection') as connect:
                response = connect.return_value.getresponse.return_value
                response.status = 200
                response.getheader.return_value = 'application/json'
                response.read.return_value = b'{"verified":true}'
                result = bakingmoney_mcp_server.call_endpoint(name, args)
                self.assertEqual(result['data'], {'verified': True})
                sent = connect.return_value.request.call_args
                self.assertEqual(sent.args[:2], (method, path))
                if 'json_body' in args:
                    self.assertEqual(json.loads(sent.kwargs['body']), args['json_body'])
        tool = next(t for t in bakingmoney_mcp_server.TOOLS if t['name'] == 'read_evaluation_batch')
        self.assertTrue(tool['annotations']['readOnlyHint'])

    def test_company_history_summary_reaches_http_through_both_mcp_tools(self):
        query = {'symbol': 'RDDT', 'summary': '1', 'limit': '100'}
        history = {'runs': [{'id': 'challenge', 'review_outcome': 'no_change'}]}
        for name in ('call_bakingmoney_api', 'list_work_review_runs'):
            with self.subTest(tool=name), patch.object(bakingmoney_mcp_server.http.client, 'HTTPConnection') as connect:
                response = connect.return_value.getresponse.return_value
                response.status = 200
                response.getheader.return_value = 'application/json'
                response.read.return_value = json.dumps(history).encode()
                arguments = {'query': query}
                if name == 'call_bakingmoney_api':
                    arguments.update(method='GET', path='/api/review-runs')
                result = bakingmoney_mcp_server.result_for(dict(jsonrpc='2.0', id=1, method='tools/call',
                    params=dict(name=name, arguments=arguments)))['result']
                self.assertFalse(result['isError'], result)
                self.assertEqual(result['structuredContent']['data'], history)
                self.assertEqual(connect.return_value.request.call_args.args,
                                 ('GET', '/api/review-runs?symbol=RDDT&summary=1&limit=100'))
                connect.return_value.close.assert_called_once()
        tool = next(t for t in bakingmoney_mcp_server.TOOLS if t['name'] == 'list_work_review_runs')
        self.assertIn('summary', tool['inputSchema']['properties']['query']['properties'])

    def test_unknown_history_query_still_fails_before_http(self):
        with patch.object(bakingmoney_mcp_server.http.client, 'HTTPConnection') as connect:
            with self.assertRaisesRegex(ValueError, 'Unsupported query parameters'):
                bakingmoney_mcp_server.call_api(dict(method='GET', path='/api/review-runs', query={'summry': '1'}))
            connect.assert_not_called()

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
            "m.call_api = lambda args, **kwargs: {'status_code': 200, 'data': args['json_body']}; "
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
