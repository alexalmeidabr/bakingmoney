"""Offline bridge reference. Never issue an API call from the builder."""
import ast
import json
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
    generic = None
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        name = getattr(node.targets[0], "id", None)
        if name == "TOOLS":
            # The named declarations expand first, followed by one literal generic schema.
            if (generic is not None or not isinstance(node.value, ast.List)
                    or len(node.value.elts) != 2 or not isinstance(node.value.elts[0], ast.Starred)
                    or not isinstance(node.value.elts[1], ast.Dict)):
                raise ValueError("review changed tools declaration")
            generic = ast.literal_eval(node.value.elts[1])
        if name in {"ENDPOINTS", "QUERY_KEYS"}:
            if name in values or not isinstance(node.value, ast.List if name == "ENDPOINTS" else ast.Set):
                raise ValueError(f"review changed declaration of {name}")
            values[name] = [ast.literal_eval(item) for item in node.value.elts]
    rows, keys = values["ENDPOINTS"], values["QUERY_KEYS"]
    validate_registry(rows, keys)
    if generic is None or generic.get("name") != GENERIC:
        raise ValueError("missing generic declaration")
    return rows, keys, generic


def same_contract(actual, expected):
    # Ordinary Python equality treats JSON true/false as the numbers 1/0.
    return (json.dumps(actual, sort_keys=True, allow_nan=False)
            == json.dumps(expected, sort_keys=True, allow_nan=False))


def discover():
    rows, keys, generic = declarations(BRIDGE.read_bytes())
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
        if (not same_contract(tool, bridge.endpoint_tool(*row))
                or set(query["properties"]) != bridge.QUERY_KEYS
                or query["additionalProperties"] is not False
                or not tool["description"].startswith(f"{row[1]} {row[2]}. ")):
            raise ValueError(f"discovery contract drift: {row[0]}")
    warning = {"readOnlyHint": False, "destructiveHint": True}
    if not same_contract(tools[-1], generic) or not same_contract(generic.get("annotations"), warning):
        raise ValueError("generic discovery contract drift")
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
        "Read the [operating cautions](README.md#bridge-safety) and the",
        "[full guide](../../docs/BakingMoney_MCP_Documentation.md).",
        "Treat the guide’s counts, partial tables and verification story in sections 1–4 and 9 as historical.",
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
