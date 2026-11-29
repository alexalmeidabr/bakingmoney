r"""Start BakingMoney and its MCP tunnel in separate Windows consoles.

Run from the BakingMoney checkout with:  .\venv\Scripts\python.exe start.py
Add CONTROL_PLANE_API_KEY to the local, git-ignored .env once. The tunnel
receives it through its environment, never through command-line arguments.
"""

import ctypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


APP_DIR = Path(__file__).resolve().parent
PYTHON = APP_DIR / "venv" / "Scripts" / "python.exe"
SERVER = APP_DIR / "web_server.py"
TUNNEL_CLIENT = Path.home() / "Documents" / "tunnel-client" / "tunnel-client.exe"
TUNNEL_CONFIG = (
    Path.home() / "OneDrive" / "Documents" / "ChatGPT" / "BakingMoney" / "bakingmoney-tunnel.yaml"
)
STARTUP_TIMEOUT = 30
HTTP_TIMEOUT = 1.0
MAX_HEALTH_BYTES = 64 * 1024


@dataclass(frozen=True)
class HealthResult:
    usable: bool
    message: str


def read_json_url(url: str) -> dict | None:
    """Read a bounded loopback JSON response without honoring proxy settings."""
    request = Request(url, headers={"Accept": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=HTTP_TIMEOUT) as response:
            if response.status != 200:
                return None
            body = response.read(MAX_HEALTH_BYTES + 1)
    except (HTTPError, URLError, OSError, TimeoutError):
        return None
    if len(body) > MAX_HEALTH_BYTES:
        return None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def bakingmoney_health(port: int = 8080) -> HealthResult:
    payload = read_json_url(f"http://127.0.0.1:{port}/api/health")
    if payload == {"schema_version": 1, "app": "BakingMoney", "status": "ok"}:
        return HealthResult(True, "BakingMoney health endpoint is healthy.")
    return HealthResult(False, "the listener did not return the BakingMoney health identity")


def tunnel_health(port: int = 8081) -> HealthResult:
    payload = read_json_url(f"http://127.0.0.1:{port}/health?details=true")
    if payload is None:
        return HealthResult(False, "the tunnel health endpoint did not return JSON")
    if payload.get("schema_version") != 1:
        return HealthResult(False, "the tunnel health schema is missing or unsupported")
    runtime = payload.get("runtime")
    components = payload.get("components")
    if not payload.get("live") or not isinstance(runtime, dict) or runtime.get("lifecycle") != "running":
        return HealthResult(False, "the tunnel runtime is not running")
    if not payload.get("ready"):
        return HealthResult(False, "the tunnel runtime is live but not ready")
    if not isinstance(components, dict):
        return HealthResult(False, "the tunnel health response has no component details")

    control_plane = components.get("control-plane")
    if not isinstance(control_plane, dict):
        return HealthResult(False, "control-plane health evidence is missing")
    control_details = control_plane.get("details")
    if (
        control_plane.get("status") != "ok"
        or control_plane.get("limited") is True
        or not isinstance(control_details, dict)
        or not control_details.get("last_success")
    ):
        state = control_plane.get("state", "unknown")
        status = control_plane.get("status", "unknown")
        return HealthResult(False, f"control-plane polling is not healthy ({status}/{state})")

    mcp = components.get("mcp")
    if not isinstance(mcp, dict):
        return HealthResult(False, "MCP health evidence is missing")
    mcp_details = mcp.get("details")
    if not isinstance(mcp_details, dict):
        return HealthResult(False, "MCP health details are missing")
    if mcp.get("status") == "unknown" and mcp.get("state") == "not_observed":
        if mcp_details.get("child_state") == "running":
            return HealthResult(
                False,
                "the control plane is polling and the MCP child is running, but no forwarded MCP discovery has been observed",
            )
        return HealthResult(False, "no forwarded MCP discovery has been observed")
    initialize = mcp_details.get("initialize")
    tools_list = mcp_details.get("tools_list")
    mcp_usable = (
        mcp.get("status") == "ok"
        and mcp.get("state") == "discovered"
        and mcp.get("limited") is not True
        and mcp_details.get("channel") == "main"
        and mcp_details.get("transport") == "stdio"
        and mcp_details.get("child_state") == "running"
        and mcp_details.get("evidence") == "same_child"
        and isinstance(initialize, dict)
        and initialize.get("ok") is True
        and initialize.get("identity_complete") is True
        and initialize.get("limited") is not True
        and initialize.get("server_name") == "bakingmoney"
        and isinstance(tools_list, dict)
        and tools_list.get("ok") is True
        and tools_list.get("complete") is True
        and tools_list.get("partial") is not True
        and tools_list.get("limited") is not True
        and bool(tools_list.get("tool_names"))
    )
    if not mcp_usable:
        status = mcp.get("status", "unknown")
        state = mcp.get("state", "unknown")
        return HealthResult(False, f"the BakingMoney MCP bridge is not fully discovered ({status}/{state})")

    delivery = components.get("response-delivery")
    delivery_details = delivery.get("details") if isinstance(delivery, dict) else None
    delivery_usable = (
        isinstance(delivery, dict)
        and delivery.get("status") == "ok"
        and delivery.get("limited") is not True
        and isinstance(delivery_details, dict)
        and delivery_details.get("disposition") == "accepted"
        and delivery_details.get("accepted", 0) > 0
        and delivery_details.get("completed", 0) > 0
    )
    if not delivery_usable:
        return HealthResult(False, "MCP discovery was observed, but successful response delivery was not")

    return HealthResult(
        True,
        "Tunnel health observed control-plane polling, same-child MCP discovery, and response delivery. "
        "This historical evidence does not verify current ChatGPT connector permissions or a new request.",
    )


def control_plane_key() -> str:
    key = os.environ.get("CONTROL_PLANE_API_KEY", "").strip()
    if not key:
        # python-dotenv is already a BakingMoney dependency. Parse .env rather
        # than executing it as shell code or displaying any of its values.
        from dotenv import dotenv_values

        key = (dotenv_values(APP_DIR / ".env").get("CONTROL_PLANE_API_KEY") or "").strip()
    return key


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


def main() -> int:
    if os.name != "nt":
        print("This launcher requires Windows.", file=sys.stderr)
        return 1

    if len(sys.argv) == 3 and sys.argv[1] == "--child" and sys.argv[2] in {"server", "tunnel"}:
        return child(sys.argv[2])

    missing = [p for p in (PYTHON, SERVER, TUNNEL_CLIENT, TUNNEL_CONFIG) if not p.is_file()]
    if missing:
        print("Cannot start BakingMoney. Missing required files:", file=sys.stderr)
        for path in missing:
            print(f"  {path}", file=sys.stderr)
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

    try:
        if port_open(8080):
            server_result = bakingmoney_health()
            if not server_result.usable:
                print(
                    f"Port 8080 is occupied and cannot be identified as healthy BakingMoney: "
                    f"{server_result.message}.",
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

        tunnel_env = os.environ.copy()
        tunnel_env["CONTROL_PLANE_API_KEY"] = key
        if port_open(8081):
            tunnel_result = tunnel_health()
            if not tunnel_result.usable:
                print(
                    f"Port 8081 is occupied, but its tunnel connection is not usable: "
                    f"{tunnel_result.message}. Close or repair that tunnel window before retrying; "
                    "the launcher will not terminate it.",
                    file=sys.stderr,
                )
                return 1
            print("The BakingMoney MCP tunnel is already healthy; reusing the existing tunnel.")
        else:
            open_console("tunnel", tunnel_env)
            tunnel_result = wait_for_health(tunnel_health)
            if not tunnel_result.usable:
                print(
                    f"The MCP tunnel did not establish verified remote-path health: {tunnel_result.message}. "
                    "Check its window, then rerun this launcher to retry only the tunnel.",
                    file=sys.stderr,
                )
                return 1
    except OSError as exc:
        print(f"Failed to open a Command Prompt: {exc}", file=sys.stderr)
        return 1

    print(server_result.message)
    print(tunnel_result.message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

