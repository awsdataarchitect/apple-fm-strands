"""Tool schemas that fm serve refuses, and what the proxy turns them into.

Each refusal below was reproduced live against fm serve first (replay_tools.py; check_schemas_live.py runs the 95 real
tool schemas of one MCP server): a property without a type, anyOf/oneOf/allOf, a union type, an array without typed
items, a string pattern, a title on a plain string. fm serve accepts const, nullable, format, length and range limits,
enum, required. These are the offline checks of the rewrite (slim_schema(inline_refs(...)) and compact())."""
import copy, importlib.util, json, os

spec = importlib.util.spec_from_file_location("proxy", os.environ.get("PROXY", str(__import__("pathlib").Path(__file__).resolve().parent.parent / "proxy.py")))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


def one(prop):
    """The property schema as it leaves the proxy."""
    return P.slim_schema(P.inline_refs({"type": "object", "properties": {"x": prop}}))["properties"]["x"]


check("no type -> string", one({}) == {"type": "string"})
check("description only -> string, description kept", one({"description": "any value"}) == {"description": "any value", "type": "string"})
check("anyOf -> first member", one({"anyOf": [{"type": "string"}, {"type": "integer"}]}) == {"type": "string"})
check("anyOf with null first -> the real member", one({"anyOf": [{"type": "null"}, {"type": "integer"}]}) == {"type": "integer"})
check("oneOf -> first member", one({"oneOf": [{"type": "boolean"}, {"type": "string"}]}) == {"type": "boolean"})
check("allOf -> first member", one({"allOf": [{"type": "string"}]}) == {"type": "string"})
check("anyOf keeps the schema's own description", one({"description": "d", "anyOf": [{"type": "string"}, {"type": "null"}]}) == {"description": "d", "type": "string"})
check("union type -> first real type", one({"type": ["string", "null"]})["type"] == "string")
check("union without null -> first", one({"type": ["object", "boolean"]})["type"] == "object")
check("only null in a union -> string", one({"type": ["null"]})["type"] == "string")
check("string pattern removed", "pattern" not in one({"type": "string", "pattern": "^a"}))
check("array without items gets string items", one({"type": "array"}) == {"type": "array", "items": {"type": "string"}})
check("array with untyped items gets string items", one({"type": "array", "items": {}}) == {"type": "array", "items": {"type": "string"}})
check("array of typed items untouched", one({"type": "array", "items": {"type": "integer"}}) == {"type": "array", "items": {"type": "integer"}})
check("title removed from a string", "title" not in one({"type": "string", "title": "Q"}))
check("additionalProperties schema removed", "additionalProperties" not in one({"type": "object", "additionalProperties": {"type": "string"}}))
check("enum of strings without type -> string", one({"enum": ["a", "b"]}) == {"enum": ["a", "b"], "type": "string"})
check("enum of integers without type -> integer", one({"enum": [1, 2]})["type"] == "integer")
check("properties without type -> object", one({"properties": {"a": {"type": "string"}}})["type"] == "object")

# what fm serve accepts stays as it was
keep = {"type": "string", "format": "uri", "minLength": 1, "maxLength": 5, "const": "a", "nullable": True}
check("format, limits, const, nullable kept", one(copy.deepcopy(keep)) == keep)
check("integer range kept", one({"type": "integer", "minimum": 1, "maximum": 5}) == {"type": "integer", "minimum": 1, "maximum": 5})
check("enum kept", one({"type": "string", "enum": ["a", "b"]})["enum"] == ["a", "b"])
check("const object is data, not a schema", one({"type": "object", "const": {"k": 1}})["const"] == {"k": 1})
check("required list untouched", P.slim_schema({"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]})["required"] == ["a"])

# nested: an array of objects whose property is a union (spawn_run: tasks.items is string-or-object)
nested = {"type": "object", "properties": {"tasks": {"type": "array", "items": {"type": ["string", "object"]}}}}
check("union inside items", P.slim_schema(nested)["properties"]["tasks"]["items"]["type"] == "string")
deep = {"type": "object", "properties": {"j": {"type": "object", "properties": {"k": {"anyOf": [{"type": "integer"}, {"type": "null"}]}}}}}
check("anyOf two levels down", P.slim_schema(deep)["properties"]["j"]["properties"]["k"] == {"type": "integer"})

# the Strands Python harness 0.3.3 todo_write schema (Pydantic: $defs, $ref, a title on every property)
todo = {"$defs": {"TodoItem": {"description": "One entry in the task list.", "properties": {"content": {"title": "Content", "type": "string"},
        "activeForm": {"title": "Activeform", "type": "string"}, "status": {"enum": ["pending", "in_progress", "completed"], "title": "Status", "type": "string"}},
        "required": ["content", "activeForm", "status"], "title": "TodoItem", "type": "object"}},
        "properties": {"todos": {"description": "The full updated list.", "items": {"$ref": "#/$defs/TodoItem"}, "type": "array"},
                       "_background_execution": {"type": "boolean", "description": "Run in the background."}},
        "required": ["todos"], "type": "object"}
out = P.slim_schema(P.inline_refs(copy.deepcopy(todo)))
text = json.dumps(out)
check("todo_write: no $ref, $defs or title left", all(k not in text for k in ('"$ref"', '"$defs"', '"title"')))
check("todo_write: the item schema is inline", out["properties"]["todos"]["items"]["properties"]["status"]["enum"] == ["pending", "in_progress", "completed"])
check("idempotent", P.slim_schema(copy.deepcopy(out)) == out)

# compact(): a tool's parameters are always an object
body = {"messages": [{"role": "user", "content": "hi"}],
        "tools": [{"type": "function", "function": {"name": "a", "description": "No parameters."}},
                  {"type": "function", "function": {"name": "b", "description": "Empty schema.", "parameters": {}}},
                  {"type": "function", "function": {"name": "c", "description": "Union root.", "parameters": {"type": ["object", "null"], "properties": {"q": {"type": "string"}}}}}]}
out = P.compact(body, "/x")
params = {t["function"]["name"]: t["function"]["parameters"] for t in out["tools"]}
check("tool without parameters -> empty object schema", params["a"] == {"type": "object", "properties": {}})
check("tool with {} parameters -> empty object schema", params["b"] == {"type": "object", "properties": {}})
check("union root -> object with its properties", params["c"] == {"type": "object", "properties": {"q": {"type": "string"}}})

assert not fails, fails
print("ALL PASS")
