"""Open BakingMoney and its MCP tunnel in separate Command Prompt windows.

Run from the BakingMoney checkout with:  python start.py
The two windows stay open so startup errors remain visible. Closing them stops
the respective processes.
"""

import os
from pathlib import Path
import subprocess
import sys


APP_DIR = Path(__file__).resolve().parent
PYTHON = APP_DIR / "venv" / "Scripts" / "python.exe"
SERVER = APP_DIR / "web_server.py"
TUNNEL_CLIENT = Path.home() / "Documents" / "tunnel-client" / "tunnel-client.exe"
TUNNEL_CONFIG = (
    Path.home()
    / "OneDrive"
    / "Documents"
    / "ChatGPT"
    / "BakingMoney"
    / "bakingmoney-tunnel.yaml"
)


def open_command_prompt(title: str, arguments: list[str], working_dir: Path) -> None:
    # The title prefix keeps cmd's quote handling predictable when executable
    # paths contain spaces. The fixed paths are supplied as quoted arguments.
    command = f"title {title} && {subprocess.list2cmdline(arguments)}"
    subprocess.Popen(
        ["cmd.exe", "/k", command],
        cwd=working_dir,
        creationflags=subprocess.CREATE_NEW_CONSOLE,
    )


def main() -> int:
    if os.name != "nt":
        print("This launcher requires Windows.", file=sys.stderr)
        return 1

    missing = [path for path in (PYTHON, SERVER, TUNNEL_CLIENT, TUNNEL_CONFIG) if not path.is_file()]
    if missing:
        print("Cannot start BakingMoney. Missing required files:", file=sys.stderr)
        for path in missing:
            print(f"  {path}", file=sys.stderr)
        return 1

    try:
        open_command_prompt("BakingMoney Server", [str(PYTHON), str(SERVER)], APP_DIR)
        open_command_prompt(
            "BakingMoney MCP Tunnel",
            [str(TUNNEL_CLIENT), "run", "--config", str(TUNNEL_CONFIG)],
            TUNNEL_CLIENT.parent,
        )
    except OSError as exc:
        print(f"Failed to open a Command Prompt: {exc}", file=sys.stderr)
        return 1

    print("Opened BakingMoney Server and BakingMoney MCP Tunnel windows.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

