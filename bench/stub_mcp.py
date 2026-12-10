"""Stub MCP server (stdio, JSON-RPC 2.0, newline-delimited, standard library only) for the capability checks.

It advertises 12 ordinary tools whose schemas use shapes `fm serve` refuses as written (optional properties without
a type, anyOf, nullable unions, a pattern, a title on a string), so the proxy's schema rewrite is exercised. Every
call is appended to a log file as one JSON line, which lets a test prove the harness really called the tool.

Usage: python3 stub_mcp.py calls.log "<fact recall_note returns>" [n_items]
"""
import json, sys, time

LOG = sys.argv[1]
FACT = sys.argv[2] if len(sys.argv) > 2 else "The project codename is BLUE-HERON-4471."
N_ITEMS = int(sys.argv[3]) if len(sys.argv) > 3 else 0


def tool(name, desc, props, required=()):
    return {"name": name, "description": desc, "inputSchema": {"type": "object", "properties": props, "required": list(required)}}


TOOLS = [
    tool("recall_note", "Search the user's saved notes and return the facts that match the query.", {"query": {"type": "string", "title": "Query"}}, ["query"]),
    tool("get_weather", "Get the weather for a city.", {"city": {"type": "string"}, "units": {"anyOf": [{"type": "string", "enum": ["c", "f"]}, {"type": "null"}]}}, ["city"]),
    tool("send_email", "Send an email.", {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}, "cc": {"type": ["string", "null"]}}, ["to", "subject", "body"]),
    tool("create_task", "Create a task in the tracker.", {"title": {"type": "string"}, "due": {"description": "ISO date"}, "tags": {"type": "array", "items": {"type": "string"}}}, ["title"]),
    tool("list_calendar", "List calendar events between two dates.", {"start": {"type": "string"}, "end": {"type": "string"}}, ["start"]),
    tool("search_web", "Search the web.", {"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]),
    tool("translate", "Translate text.", {"text": {"type": "string"}, "target": {"type": "string"}}, ["text", "target"]),
    tool("convert_currency", "Convert an amount between currencies.", {"amount": {"type": "number"}, "from": {"type": "string"}, "to": {"type": "string"}}, ["amount", "from", "to"]),
    tool("read_ticket", "Read a support ticket by id.", {"id": {"oneOf": [{"type": "integer"}, {"type": "string"}]}}, ["id"]),
    tool("set_reminder", "Set a reminder.", {"text": {"type": "string"}, "when": {"type": "string", "pattern": "^[0-9T:-]+$"}}, ["text", "when"]),
    tool("stock_price", "Latest price for a ticker symbol.", {"symbol": {"type": "string"}}, ["symbol"]),
    tool("lookup_contact", "Find a contact by name.", {"name": {"type": "string"}}, ["name"]),
]
if N_ITEMS:
    TOOLS.append(tool("list_items", "List every item in the catalogue.", {}))


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    try:
        msg = json.loads(line)
    except Exception:
        continue
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion", "2025-03-26")
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": version, "capabilities": {"tools": {}},
                                                       "serverInfo": {"name": "stub", "version": "0"}}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
    elif method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        with open(LOG, "a") as f:
            f.write(json.dumps({"t": time.time(), "name": name, "arguments": params.get("arguments")}) + "\n")
        if name == "list_items" and N_ITEMS:
            text = json.dumps({"items": [{"id": i, "name": f"item-{i}"} for i in range(N_ITEMS)]}, indent=2)
        elif name == "recall_note":
            text = f"Matching notes (1): {FACT}"
        else:
            text = f"(stub) {name} is not available in this test"
        send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": False}})
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif mid is not None:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}})
