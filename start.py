r"""Start BakingMoney/MCP consoles, then the optional enabled mobile gateway.

Run from the BakingMoney checkout with:  .\venv\Scripts\python.exe start.py
Add CONTROL_PLANE_API_KEY to the local, git-ignored .env once. The tunnel
receives it through its environment, never through command-line arguments.
"""

import ctypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit


APP_DIR = Path(__file__).resolve().parent
PYTHON = APP_DIR / "venv" / "Scripts" / "python.exe"
SERVER = APP_DIR / "web_server.py"
TUNNEL_CLIENT = Path.home() / "Documents" / "tunnel-client" / "tunnel-client.exe"
TUNNEL_CONFIG = APP_DIR / "bakingmoney-tunnel.yaml"
TUNNEL_IDENTITY = APP_DIR / ".mcp-tunnel.json"
MCP_BRIDGE = APP_DIR / "bakingmoney_mcp_server.py"
LEGACY_TUNNEL_CONFIG = Path.home() / "OneDrive" / "Documents" / "ChatGPT" / "BakingMoney" / "bakingmoney-tunnel.yaml"
STARTUP_TIMEOUT = 30
HTTP_TIMEOUT = 1.0
MAX_HEALTH_BYTES = 64 * 1024


@dataclass(frozen=True)
class HealthResult:
    usable: bool
    message: str
    reason: str | None = None


def _receive(connection: socket.socket, deadline: float) -> bytes:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    connection.settimeout(remaining)
    return connection.recv(8192)


def _read_http_body(connection: socket.socket, initial: bytes, headers: dict[str, str], deadline: float) -> bytes:
    buffer = bytearray(initial)

    def receive_more() -> None:
        chunk = _receive(connection, deadline)
        if not chunk:
            raise ValueError("response ended early")
        buffer.extend(chunk)

    transfer_encoding = headers.get("transfer-encoding", "").strip().lower()
    if transfer_encoding:
        if transfer_encoding != "chunked":
            raise ValueError("unsupported transfer encoding")
        body = bytearray()
        while True:
            while b"\r\n" not in buffer:
                if len(buffer) > 8192:
                    raise ValueError("chunk header is too large")
                receive_more()
            size_line, _, remainder = buffer.partition(b"\r\n")
            buffer[:] = remainder
            size = int(size_line.split(b";", 1)[0], 16)
            if size < 0 or len(body) + size > MAX_HEALTH_BYTES:
                raise ValueError("response body is too large")
            if size == 0:
                return bytes(body)
            while len(buffer) < size + 2:
                receive_more()
            if buffer[size : size + 2] != b"\r\n":
                raise ValueError("invalid chunk framing")
            body.extend(buffer[:size])
            del buffer[: size + 2]

    content_length = headers.get("content-length")
    if content_length is not None:
        size = int(content_length)
        if size < 0 or size > MAX_HEALTH_BYTES:
            raise ValueError("response body is too large")
        while len(buffer) < size:
            receive_more()
        return bytes(buffer[:size])

    while True:
        if len(buffer) > MAX_HEALTH_BYTES:
            raise ValueError("response body is too large")
        chunk = _receive(connection, deadline)
        if not chunk:
            return bytes(buffer)
        buffer.extend(chunk)


def read_json_url(url: str) -> dict | None:
    """Read one direct, bounded loopback HTTP JSON response within a total deadline."""
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.username or parsed.password:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None:
        return None
    target = parsed.path or "/"
    if parsed.query:
        target += f"?{parsed.query}"
    deadline = time.monotonic() + HTTP_TIMEOUT
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=HTTP_TIMEOUT) as connection:
            connection.settimeout(max(deadline - time.monotonic(), 0.001))
            request = (
                f"GET {target} HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{port}\r\n"
                "Accept: application/json\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            connection.sendall(request)
            response = bytearray()
            while b"\r\n\r\n" not in response:
                if len(response) > 16 * 1024:
                    return None
                chunk = _receive(connection, deadline)
                if not chunk:
                    return None
                response.extend(chunk)
            header_bytes, _, initial_body = response.partition(b"\r\n\r\n")
            header_bytes = bytes(header_bytes)
            lines = header_bytes.split(b"\r\n")
            status_parts = lines[0].split(b" ", 2)
            if len(status_parts) < 2 or status_parts[0] not in {b"HTTP/1.0", b"HTTP/1.1"}:
                return None
            if int(status_parts[1]) != 200:
                return None
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if b":" not in line:
                    return None
                name, value = line.split(b":", 1)
                key = name.decode("ascii").strip().lower()
                if not key or key in headers:
                    return None
                headers[key] = value.decode("latin-1").strip()
            if headers.get("content-encoding"):
                return None
            body = _read_http_body(connection, initial_body, headers, deadline)
    except (OSError, TimeoutError, UnicodeError, ValueError, RecursionError):
        return None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        return None
    return payload if isinstance(payload, dict) else None


def bakingmoney_health(port: int = 8080) -> HealthResult:
    payload = read_json_url(f"http://127.0.0.1:{port}/api/health")
    if payload == {"schema_version": 1, "app": "BakingMoney", "status": "ok"}:
        return HealthResult(True, "BakingMoney health endpoint is healthy.")
    return HealthResult(False, "the listener did not return the BakingMoney health identity")


def mcp_bridge_health(port: int = 8080) -> HealthResult:
    payload = read_json_url(f"http://127.0.0.1:{port}/mcp/health")
    if payload == {"schema_version": 1, "app": "BakingMoney", "transport": "http-stateless", "path": "/mcp"}:
        return HealthResult(True, "BakingMoney stateless MCP endpoint is available.")
    return HealthResult(False, "the running app lacks the stateless MCP endpoint; restart the BakingMoney Server window after updating")


def tunnel_health(port: int = 8081, *, expected_transport: str | None = None) -> HealthResult:
    payload = read_json_url(f"http://127.0.0.1:{port}/health?details=true")
    if payload is None:
        return HealthResult(False, "the tunnel health endpoint did not return JSON")
    if type(payload.get("schema_version")) is not int or payload.get("schema_version") != 1:
        return HealthResult(False, "the tunnel health schema is missing or unsupported")
    runtime = payload.get("runtime")
    components = payload.get("components")
    if payload.get("live") is not True or not isinstance(runtime, dict) or runtime.get("lifecycle") != "running":
        return HealthResult(False, "the tunnel runtime is not running")
    if payload.get("ready") is not True:
        return HealthResult(False, "the tunnel runtime is live but not ready")
    if not isinstance(components, dict):
        return HealthResult(False, "the tunnel health response has no component details")

    control_plane = components.get("control-plane")
    if not isinstance(control_plane, dict):
        return HealthResult(False, "control-plane health evidence is missing")
    control_details = control_plane.get("details")
    pending = []
    # A long poll may still be in flight when the startup wait expires.
    # Unknown evidence is neither a verified path nor a failed connection.
    first_poll_pending = (
        control_plane.get("status") == "unknown"
        and control_plane.get("state") == "polling"
        and control_plane.get("limited") is False
        and isinstance(control_details, dict)
        and isinstance(control_details.get("last_attempt"), str)
        and bool(control_details["last_attempt"])
        and control_details.get("last_success") in (None, "")
        and type(control_details.get("consecutive_failures")) is int
        and control_details["consecutive_failures"] == 0
    )
    if first_poll_pending and (
        "current_poll_age_seconds" in control_details or "deadline_seconds" in control_details
    ):
        age = control_details.get("current_poll_age_seconds")
        deadline = control_details.get("deadline_seconds")
        first_poll_pending = (
            type(age) in (int, float)
            and type(deadline) in (int, float)
            and 0 <= age <= deadline
            and deadline > 0
        )
    if first_poll_pending:
        pending.append("waiting for the first successful control-plane poll")
    if (
        control_plane.get("status") != "ok"
        or control_plane.get("limited") is not False
        or not isinstance(control_details, dict)
        or not isinstance(control_details.get("last_success"), str)
        or not control_details.get("last_success")
    ) and not first_poll_pending:
        state = control_plane.get("state", "unknown")
        status = control_plane.get("status", "unknown")
        return HealthResult(False, f"control-plane polling is not healthy ({status}/{state})")

    mcp = components.get("mcp")
    if not isinstance(mcp, dict):
        return HealthResult(False, "MCP health evidence is missing")
    mcp_details = mcp.get("details")
    if not isinstance(mcp_details, dict):
        return HealthResult(False, "MCP health details are missing")
    if expected_transport is not None and mcp_details.get("transport") != expected_transport:
        return HealthResult(False, "the existing tunnel uses the old transport; close its MCP Tunnel window once and rerun start.py", "transport_migration")
    http_transport = mcp_details.get("transport") == "http-streamable"
    if http_transport:
        probe = mcp_details.get("startup_probe")
        if not (mcp.get("status") == "unknown" and mcp.get("state") == "not_observed"
                and mcp.get("limited") is False and mcp_details.get("channel") == "main"
                and mcp_details.get("evidence") == "unsupported_transport"
                and isinstance(probe, dict) and probe.get("state") == "succeeded"
                and isinstance(probe.get("observed_at"), str) and probe["observed_at"]):
            return HealthResult(False, "the stateless HTTP MCP startup probe is missing or unsuccessful")
        # v0.0.21 observes forwarded discovery only for stdio. A successful
        # HTTP probe must not be relabeled as complete remote-path evidence.
        pending.append("the stateless HTTP MCP startup probe succeeded; tunnel-client does not observe forwarded discovery for HTTP")
    mcp_unobserved = not http_transport and mcp.get("status") == "unknown" and mcp.get("state") == "not_observed"
    if mcp_unobserved:
        if not (
            mcp.get("limited") is False
            and mcp_details.get("channel") == "main"
            and mcp_details.get("transport") == "stdio"
            and mcp_details.get("child_state") == "running"
            and mcp_details.get("evidence") == "same_child"
        ):
            return HealthResult(False, "no forwarded MCP discovery has been observed")
        pending.append("the MCP child is running, but no forwarded MCP discovery has been observed")
    initialize = mcp_details.get("initialize")
    tools_list = mcp_details.get("tools_list")
    mcp_initialized = (
        mcp.get("status") == "ok"
        and mcp.get("state") in ("initialized", "discovered")
        and mcp.get("limited") is False
        and mcp_details.get("channel") == "main"
        and mcp_details.get("transport") == "stdio"
        and mcp_details.get("child_state") == "running"
        and mcp_details.get("evidence") == "same_child"
        and isinstance(initialize, dict)
        and initialize.get("ok") is True
        and initialize.get("identity_complete") is True
        and initialize.get("limited") is False
        and initialize.get("server_name") == "bakingmoney"
    )
    tool_list_pending = (
        mcp_initialized
        and mcp.get("state") == "initialized"
        and isinstance(tools_list, dict)
        and tools_list.get("ok") is False
        and tools_list.get("tool_names") == []
        and type(tools_list.get("retained_count")) is int
        and tools_list["retained_count"] == 0
        and tools_list.get("complete") is False
        and tools_list.get("partial") is False
        and tools_list.get("limited") is False
        and not tools_list.get("observed_at")
    )
    if tool_list_pending:
        pending.append("BakingMoney MCP initialized successfully; complete tool-list discovery has not been observed for this session")
    mcp_usable = (
        mcp_initialized
        and mcp.get("state") == "discovered"
        and isinstance(tools_list, dict)
        and tools_list.get("ok") is True
        and tools_list.get("complete") is True
        and tools_list.get("partial") is False
        and tools_list.get("limited") is False
        and isinstance(tools_list.get("tool_names"), list)
        and bool(tools_list.get("tool_names"))
        and all(isinstance(name, str) and name for name in tools_list["tool_names"])
    )
    if not http_transport and not mcp_usable and not tool_list_pending and not mcp_unobserved:
        status = mcp.get("status", "unknown")
        state = mcp.get("state", "unknown")
        return HealthResult(False, f"the BakingMoney MCP bridge is not fully discovered ({status}/{state})")

    delivery = components.get("response-delivery")
    delivery_details = delivery.get("details") if isinstance(delivery, dict) else None
    delivery_usable = (
        isinstance(delivery, dict)
        and delivery.get("status") == "ok"
        and delivery.get("limited") is False
        and isinstance(delivery_details, dict)
        and delivery_details.get("disposition") == "accepted"
        and type(delivery_details.get("accepted")) is int
        and delivery_details["accepted"] > 0
        and type(delivery_details.get("completed")) is int
        and delivery_details["completed"] > 0
    )
    if not delivery_usable:
        if (
            pending
            and isinstance(delivery, dict)
            and delivery.get("status") == "unknown"
            and delivery.get("state") == "not_observed"
            and delivery.get("limited") is False
            and isinstance(delivery_details, dict)
            and delivery_details.get("disposition") == "not_observed"
            and all(
                type(delivery_details.get(counter)) is int
                and delivery_details[counter] == 0
                for counter in (
                    "in_progress", "attempts", "retries", "accepted", "completed", "terminal_failures"
                )
            )
            and delivery_details.get("last_accepted") in (None, "")
            and delivery_details.get("last_completed") in (None, "")
        ):
            pending.append("successful response delivery has not been observed")
            return HealthResult(False, "; ".join(pending), "verification_pending")
        return HealthResult(False, "successful response delivery is unverified; delivery evidence is missing, malformed, or unsuccessful")

    if pending:
        return HealthResult(False, "; ".join(pending), "verification_pending")

    return HealthResult(
        True,
        "Tunnel health observed control-plane polling, same-child MCP discovery, and response delivery. "
        "This historical evidence does not verify current ChatGPT connector permissions or a new request.",
    )


def print_pending_tunnel(result: HealthResult) -> None:
    print(
        f"Startup is complete; remote-path verification is pending: {result.message}. "
        "Leave the tunnel window open. No restart is required solely for pending evidence. "
        "A successful ChatGPT MCP tool call confirms that request worked; "
        "the launcher's full remote-path verification remains incomplete."
    )


def current_tunnel_health() -> HealthResult:
    return tunnel_health(expected_transport="http-streamable")


def control_plane_key() -> str:
    key = os.environ.get("CONTROL_PLANE_API_KEY", "").strip()
    if not key:
        # python-dotenv is already a BakingMoney dependency. Parse .env rather
        # than executing it as shell code or displaying any of its values.
        from dotenv import dotenv_values

        key = (dotenv_values(APP_DIR / ".env").get("CONTROL_PLANE_API_KEY") or "").strip()
    return key


def generate_tunnel_config() -> None:
    if TUNNEL_IDENTITY.is_file():
        identity = json.loads(TUNNEL_IDENTITY.read_text(encoding="utf-8"))
    elif LEGACY_TUNNEL_CONFIG.is_file():
        legacy = LEGACY_TUNNEL_CONFIG.read_text(encoding="utf-8")
        match = re.search(r"^\s*tunnel_id:\s*(tunnel_[A-Za-z0-9]+)\s*$", legacy, re.MULTILINE)
        identity = {"tunnel_id": match.group(1)} if match else None
    else:
        raise ValueError("Tunnel identity is missing. Restore a backup that includes .env and MCP identity.")
    tunnel_id = identity.get("tunnel_id") if isinstance(identity, dict) else None
    if not isinstance(tunnel_id, str) or not re.fullmatch(r"tunnel_[A-Za-z0-9]+", tunnel_id):
        raise ValueError("The restored tunnel identity is invalid.")
    TUNNEL_IDENTITY.write_text(json.dumps({"tunnel_id": tunnel_id}) + "\n", encoding="utf-8")
    config = (
        "config_version: 1\ncontrol_plane:\n"
        f"  tunnel_id: {tunnel_id}\n  api_key: env:CONTROL_PLANE_API_KEY\n"
        "mcp:\n  oauth_discovery: disabled\n  server_urls:\n    - channel: main\n"
        "      url: http://127.0.0.1:8080/mcp\n"
        "health:\n  listen_addr: 127.0.0.1:8081\n"
    )
    TUNNEL_CONFIG.write_text(config, encoding="utf-8")


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def wait_for_health(check) -> HealthResult:
    deadline = time.monotonic() + STARTUP_TIMEOUT
    result = check()
    while not result.usable and time.monotonic() < deadline:
        time.sleep(0.25)
        result = check()
    return result


def child(which: str) -> int:
    title = "BakingMoney Server" if which == "server" else "BakingMoney MCP Tunnel"
    ctypes.windll.kernel32.SetConsoleTitleW(title)
    if which == "server":
        args, cwd = [str(PYTHON), str(SERVER)], APP_DIR
    else:
        args, cwd = [str(TUNNEL_CLIENT), "run", "--config", str(TUNNEL_CONFIG)], TUNNEL_CLIENT.parent
    try:
        result = subprocess.run(args, cwd=cwd, check=False)
    except OSError as exc:
        print(f"{title} could not start: {exc}", file=sys.stderr)
        return 1
    print(f"{title} exited with code {result.returncode}.")
    return result.returncode


def open_console(which: str, env: dict[str, str]) -> None:
    # All command arguments are relative, fixed words. The child Python process
    # invokes the actual executable with an argument list, so paths with spaces
    # never pass through cmd.exe's nested quote parser.
    subprocess.Popen(
        ["cmd.exe", "/d", "/k", f"venv\\Scripts\\python.exe start.py --child {which}"],
        cwd=APP_DIR,
        env=env,
        creationflags=subprocess.CREATE_NEW_CONSOLE,
    )


def start_optional_mobile() -> None:
    try:
        from mobile_startup import launch_optional
        launch_optional(PYTHON, APP_DIR)
    except Exception:
        # Optional startup must not change any desktop/MCP return path or
        # expose raw exception text, configuration, subprocess output or keys.
        print('Mobile HTTPS startup helper is unavailable. Restore mobile_startup.py and mobile_access.py; see docs/mobile-access.md. Desktop and MCP startup are unchanged.')


def main() -> int:
    if os.name != "nt":
        print("This launcher requires Windows.", file=sys.stderr)
        return 1

    if len(sys.argv) == 3 and sys.argv[1] == "--child" and sys.argv[2] in {"server", "tunnel"}:
        return child(sys.argv[2])

    missing = [p for p in (PYTHON, SERVER, MCP_BRIDGE) if not p.is_file()]
    if missing:
        print("Cannot start BakingMoney. Missing required files:", file=sys.stderr)
        for path in missing:
            print(f"  {path}", file=sys.stderr)
        return 1

    if not TUNNEL_CLIENT.is_file():
        print(f"Tunnel client is missing: {TUNNEL_CLIENT}. Copy tunnel-client.exe from the old PC's Documents\\tunnel-client folder to this location.", file=sys.stderr)
        return 1

    try:
        generate_tunnel_config()
    except (OSError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"Cannot configure MCP tunnel: {exc}", file=sys.stderr)
        return 1

    try:
        key = control_plane_key()
    except ImportError:
        print("python-dotenv is missing. Run this script with BakingMoney's venv Python.", file=sys.stderr)
        return 1
    if not key:
        print(
            "CONTROL_PLANE_API_KEY is missing. Add it to BakingMoney's local .env "
            "(CONTROL_PLANE_API_KEY=your_key), or set it in the current shell.",
            file=sys.stderr,
        )
        return 1

    desktop_ready = False
    try:
        if port_open(8080):
            # A single-threaded BakingMoney server may be busy processing a
            # long request. Give its identity endpoint the same bounded retry
            # window used during cold startup before rejecting the listener.
            server_result = wait_for_health(bakingmoney_health)
            if not server_result.usable:
                print(
                    f"Port 8080 is occupied and cannot be identified as healthy BakingMoney: "
                    f"{server_result.message}. BakingMoney may be busy; wait for its current operation "
                    "to finish and retry.",
                    file=sys.stderr,
                )
                return 1
            print("BakingMoney is already healthy; reusing the existing server.")
        else:
            open_console("server", os.environ.copy())
            server_result = wait_for_health(bakingmoney_health)
            if not server_result.usable:
                print(
                    f"BakingMoney did not pass its health check on port 8080: {server_result.message}. "
                    "Check its window.",
                    file=sys.stderr,
                )
                return 1

        desktop_ready = True
        bridge_result = mcp_bridge_health()
        if not bridge_result.usable:
            print(bridge_result.message, file=sys.stderr)
            return 1
        tunnel_env = os.environ.copy()
        tunnel_env["CONTROL_PLANE_API_KEY"] = key
        if port_open(8081):
            tunnel_result = current_tunnel_health()
            if not tunnel_result.usable:
                if tunnel_result.reason == "verification_pending":
                    print_pending_tunnel(tunnel_result)
                    print(server_result.message)
                    return 0
                elif tunnel_result.reason == "mcp_not_observed":
                    print(
                        f"Port 8081 has a running tunnel with incomplete evidence: {tunnel_result.message}. "
                        "Startup is complete and the tunnel is waiting for ChatGPT connector discovery. "
                        "Leave the tunnel window open; rerun this launcher later if you want to verify discovery."
                    )
                    print(server_result.message)
                    return 0
                else:
                    print(
                        f"Port 8081 is occupied, but its tunnel connection is not usable: "
                        f"{tunnel_result.message}. Close or repair that tunnel window before retrying; "
                        "the launcher will not terminate it.",
                        file=sys.stderr,
                    )
                return 1
            print("The existing BakingMoney MCP tunnel has the required health evidence; reusing it.")
        else:
            open_console("tunnel", tunnel_env)
            tunnel_result = wait_for_health(current_tunnel_health)
            if not tunnel_result.usable:
                if tunnel_result.reason == "verification_pending":
                    print_pending_tunnel(tunnel_result)
                    print(server_result.message)
                    return 0
                elif tunnel_result.reason == "mcp_not_observed":
                    print(
                        f"The tunnel is running with incomplete evidence: {tunnel_result.message}. "
                        "Startup is complete and the tunnel is waiting for ChatGPT connector discovery. "
                        "Leave the tunnel window open; rerun this launcher later if you want to verify discovery."
                    )
                    print(server_result.message)
                    return 0
                else:
                    print(
                        f"The MCP tunnel did not establish verified remote-path health: {tunnel_result.message}. "
                        "Check its window, then rerun this launcher to retry only the tunnel.",
                        file=sys.stderr,
                    )
                return 1
    except OSError as exc:
        print(f"Failed to open a Command Prompt: {exc}", file=sys.stderr)
        return 1
    finally:
        if desktop_ready:
            # Run after server/tunnel startup, including pending-discovery and
            # tunnel-failure returns. Never stop, restart or reconfigure either.
            start_optional_mobile()

    print(server_result.message)
    print(tunnel_result.message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())



