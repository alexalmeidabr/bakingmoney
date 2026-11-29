r"""Start BakingMoney and its MCP tunnel in separate Windows consoles.

Run from the BakingMoney checkout with:  .\venv\Scripts\python.exe start.py
Add CONTROL_PLANE_API_KEY to the local, git-ignored .env once. The tunnel
receives it through its environment, never through command-line arguments.
"""

import ctypes
import os
from pathlib import Path
import socket
import subprocess
import sys
import time


APP_DIR = Path(__file__).resolve().parent
PYTHON = APP_DIR / "venv" / "Scripts" / "python.exe"
SERVER = APP_DIR / "web_server.py"
TUNNEL_CLIENT = Path.home() / "Documents" / "tunnel-client" / "tunnel-client.exe"
TUNNEL_CONFIG = (
    Path.home() / "OneDrive" / "Documents" / "ChatGPT" / "BakingMoney" / "bakingmoney-tunnel.yaml"
)
STARTUP_TIMEOUT = 30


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


def wait_for_port(port: int) -> bool:
    deadline = time.monotonic() + STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        if port_open(port):
            return True
        time.sleep(0.25)
    return port_open(port)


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

    if port_open(8080) or port_open(8081):
        print("Port 8080 or 8081 is already in use. Check existing BakingMoney/tunnel windows.", file=sys.stderr)
        return 1

    try:
        open_console("server", os.environ.copy())
        if not wait_for_port(8080):
            print("BakingMoney did not become reachable on port 8080. Check its window.", file=sys.stderr)
            return 1
        tunnel_env = os.environ.copy()
        tunnel_env["CONTROL_PLANE_API_KEY"] = key
        open_console("tunnel", tunnel_env)
        if not wait_for_port(8081):
            print("The MCP tunnel did not open its health listener on port 8081. Check its window.", file=sys.stderr)
            return 1
    except OSError as exc:
        print(f"Failed to open a Command Prompt: {exc}", file=sys.stderr)
        return 1

    print("BakingMoney is reachable on port 8080; MCP tunnel health listener is on port 8081.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

