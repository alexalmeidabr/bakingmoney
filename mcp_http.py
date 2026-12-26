"""Stateless, loopback-only MCP envelope around the existing API bridge.

No session or worker generation is retained. The downstream API owns admission,
transactions and replay checks. This envelope never retries an API operation.
"""
import ipaddress
import json
import math
from urllib.parse import urlsplit

from bakingmoney_mcp_server import error_response, result_for


MAX_REQUEST_BYTES = 8_000_000  # Includes base64 overhead; API bridge keeps its 5 MB limit.
HEALTH_IDENTITY = {"schema_version": 1, "app": "BakingMoney", "transport": "http-stateless", "path": "/mcp"}


def _invalid_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def _send(handler, status, payload=None, allow=None):
    # Escaping non-ASCII also safely contains malformed unpaired surrogates.
    body = json.dumps(payload, ensure_ascii=True, allow_nan=False).encode("utf8") if payload is not None else b""
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    if allow:
        handler.send_header("Allow", allow)
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(body)


def _local_request(handler):
    try:
        host = urlsplit("http://" + handler.headers.get("Host", ""))
        return (ipaddress.ip_address(handler.client_address[0]).is_loopback
                and len(handler.headers.get_all("Host", [])) == 1
                and host.hostname in {"127.0.0.1", "localhost", "::1"}
                and host.port == handler.server.server_port
                and not host.username and not host.password and not host.path
                and not host.query and not host.fragment
                and handler.headers.get("Origin") is None)
    except ValueError:
        return False


def handle_request(handler, method):
    if not _local_request(handler):
        return _send(handler, 403, {"error": "MCP requires a loopback peer and Host without browser Origin"})
    if urlsplit(handler.path).path == "/mcp/health":
        return _send(handler, 200, HEALTH_IDENTITY) if method == "GET" else _send(handler, 405, allow="GET")
    if method != "POST":
        return _send(handler, 405, allow="POST")
    if handler.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
        return _send(handler, 415, {"error": "MCP requires application/json"})
    lengths = handler.headers.get_all("Content-Length", [])
    try:
        if handler.headers.get("Transfer-Encoding") or len(lengths) != 1:
            raise ValueError
        length = int(lengths[0])
        if length <= 0:
            raise ValueError
    except ValueError:
        return _send(handler, 400, {"error": "MCP requires one positive Content-Length"})
    if length > MAX_REQUEST_BYTES:
        return _send(handler, 413, {"error": "MCP request exceeds the 8 MB envelope limit"})
    previous_timeout = handler.connection.gettimeout()
    try:
        handler.connection.settimeout(10)
        body = handler.rfile.read(length)
        if len(body) != length:
            raise ValueError("Incomplete body")
        request = json.loads(body.decode("utf8"), parse_constant=_invalid_constant, parse_float=_finite_float)
    except (OSError, ValueError, RecursionError):
        return _send(handler, 400, error_response(None, -32700, "Parse error"))
    finally:
        handler.connection.settimeout(previous_timeout)
    if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
            or not isinstance(request.get("method"), str) or not request["method"]
            or ("params" in request and not isinstance(request["params"], dict))
            or ("id" in request and request["id"] is not None and type(request["id"]) not in (str, int))):
        return _send(handler, 400, error_response(None, -32600, "Invalid Request"))
    if request.get("id") is None:
        return _send(handler, 202)
    params = request.get("params", {})
    if ((request["method"] == "tools/call" and
            (not isinstance(params.get("name"), str) or not isinstance(params.get("arguments", {}), dict)))
            or (request["method"] == "initialize" and
                not isinstance(params.get("protocolVersion", "2025-03-26"), str))):
        return _send(handler, 200, error_response(request.get("id"), -32602, "Invalid params"))
    failure = error_response(request.get("id"), -32603, "MCP request failed; reconcile any uncertain write before retrying")
    try:
        response = result_for(request, api_port=handler.server.server_port)
    except Exception:
        response = failure
    try:
        return _send(handler, 202 if response is None else 200, response)
    except (ValueError, TypeError, RecursionError):
        # Serialization happens before response headers. Never rerun dispatch.
        return _send(handler, 200, failure)
