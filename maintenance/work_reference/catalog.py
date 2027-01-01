"""Offline bridge reference. Never issue an API call from the builder."""
import ast
import re
from collections import Counter
from pathlib import Path


GENERIC = "call_bakingmoney_api"
BRIDGE = Path(__file__).resolve().parents[2] / "bakingmoney_mcp_server.py"


def unique(items, label):
    duplicates = [item for item, n in Counter(items).items() if n > 1]
    if duplicates:
        raise ValueError(f"duplicate {label}: {duplicates}")


def validate_registry(rows, keys):
    # Check before building a dictionary or set, which would mask duplicates.
    unique([name for name, _, _ in rows] + [GENERIC], "tool")
    unique([(method, path) for _, method, path in rows], "route")
    unique(keys, "query key")
    if not rows or not keys:
        raise ValueError("empty registry")
    for name, method, path in rows:
        if (not re.fullmatch(r"[a-z][a-z0-9_]*", name)
                or method not in {"GET", "POST", "PUT", "DELETE"}
                or not re.fullmatch(r"/api(?:/(?:[A-Za-z0-9._-]+|\{[a-z_]+\}))+", path)):
            raise ValueError(f"invalid endpoint: {name} {method} {path}")
    if not all(re.fullmatch(r"[a-z][a-z0-9_]*", key) for key in keys):
        raise ValueError("invalid query key")


def declarations(source):
    """Check literal declarations before the bridge constructs its lookup."""
    tree = ast.parse(source)
    values = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        name = getattr(node.targets[0], "id", None)
        if name in {"ENDPOINTS", "QUERY_KEYS"}:
            if name in values or not isinstance(node.value, ast.List if name == "ENDPOINTS" else ast.Set):
                raise ValueError(f"review changed declaration of {name}")
            values[name] = [ast.literal_eval(item) for item in node.value.elts]
    rows, keys = values["ENDPOINTS"], values["QUERY_KEYS"]
    validate_registry(rows, keys)
    return rows, keys


def discover():
    rows, keys = declarations(BRIDGE.read_bytes())
    import bakingmoney_mcp_server as bridge

    if Path(bridge.__file__).resolve() != BRIDGE or rows != bridge.ENDPOINTS or set(keys) != bridge.QUERY_KEYS:
        raise ValueError("loaded bridge disagrees with declarations")
    if bridge.SERVER_INFO.get("version") != "2.0.0":
        raise ValueError("review changed bridge version")
    expected = {name: (verb, path) for name, verb, path in rows}
    if list(bridge.ENDPOINT_BY_NAME.items()) != list(expected.items()):
        raise ValueError("endpoint lookup drift")
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    tools = bridge.result_for(request)["result"]["tools"]
    if [tool["name"] for tool in tools] != [*expected, GENERIC]:
        raise ValueError("discovery names or order differ")
    for row, tool in zip(rows, tools[:-1], strict=True):
        query = tool["inputSchema"]["properties"]["query"]
        if (tool != bridge.endpoint_tool(*row) or set(query["properties"]) != bridge.QUERY_KEYS
                or query["additionalProperties"] is not False
                or not tool["description"].startswith(f"{row[1]} {row[2]}. ")):
            raise ValueError(f"discovery contract drift: {row[0]}")
    if tools[-1]["annotations"] != {"readOnlyHint": False, "destructiveHint": True}:
        raise ValueError("generic warning changed")
    return bridge.ENDPOINTS, sorted(bridge.QUERY_KEYS)


def render():
    rows, keys = discover()
    lines = [
        "# BakingMoney bridge reference",
        "",
        "**Offline review only.** This view does not change discovery, grant access or replace the full guide.",
        "Check the actual deployed tools before use. Hold the affected path if a required operation is missing.",
        "",
        "## Generic tool and write boundary",
        "",
        f"`{GENERIC}` is separate and marked destructive. It accepts both reads and writes.",
        "It checks the method, exact path and allowed query keys. Its free-form query schema",
        "does not grant extra keys. Each handler decides which keys apply. Never use generic",
        "access to bypass a missing permission. Confirm write scope, especially deletes,",
        "configuration changes, restores and exports. GET with refresh can contact a provider.",
        "",
        "Keep the [guide](../../docs/BakingMoney_MCP_Documentation.md) alongside this view.",
        "Its route notes, validation, examples, body and transport limits, refresh procedure",
        "and write cautions remain in sections 3–8. Examples confer no authority.",
        "The older counts, partial tables and verification story in sections 2–4 and 9",
        "are historical. Local discovery and mock requests do not certify handlers.",
        "",
        "<!-- BEGIN BRIDGE CATALOG -->",
        f"**{len(rows) + 1} tools** · {len(rows)} named endpoints · 1 generic tool · {len(keys)} query keys",
        "",
        "| Named tool | Method | Route template |",
        "| --- | --- | --- |",
    ]
    lines.extend(f"| `{name}` | `{verb}` | `{path}` |" for name, verb, path in rows)
    lines.extend(["", "| Allowed query key |", "| --- |"])
    lines.extend(f"| `{key}` |" for key in keys)
    lines.append("<!-- END BRIDGE CATALOG -->")
    return "\n".join(lines) + "\n"
