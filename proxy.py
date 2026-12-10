"""Compaction + tool-call repair proxy for fm serve (Apple Foundation Models).
Keeps every tool, fits Apple's 8192-token window, and makes edit/write calls safe.
Env: MODE=capture|compact  REPAIR=1|0  BUDGET_CHARS=17000
"""
import difflib, json, os, re, signal, subprocess, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UP = os.environ.get("UP_URL", "http://127.0.0.1:1976")  # 1978 = Terminal fm serve with pcc
MODE = os.environ.get("MODE", "compact")
REPAIR = os.environ.get("REPAIR", "1") == "1"
ELINES = os.environ.get("ELINES", "1") == "1"  # line-range edit tool + verify/resample
RETRIES = int(os.environ.get("RETRIES", "4"))  # judge needs room for a few candidates
TOOLS_BUDGET = int(os.environ.get("TOOLS_BUDGET", "7000"))  # chars of tool schemas allowed before pruning to coding tools
BUDGET = int(os.environ.get("BUDGET_CHARS", "17000"))
REPLY_TOKENS = int(os.environ.get("REPLY_TOKENS", "2000"))  # longest reply one request may generate (a drawing or a whole file is 650 to 1,500 tokens); caps a runaway reply
CODE_EXT = (".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".rb", ".sh", ".c", ".cc", ".cpp", ".h", ".swift", ".kt", ".php", ".cs")
LN = re.compile(r"^\s*(\d+)(?:[:|]\s?|\t)(.*)$")  # "1: x" (OpenCode) or "     1\tx" (Strands harness)


_SECRET = re.compile(r"(?i)((?:bearer|token|api[_-]?key|secret|password|authorization)[\"'=: ]+)[A-Za-z0-9._~+/=-]{8,}")


def redact(s):
    """Tool arguments are printed in the log; keep credentials out of it."""
    return _SECRET.sub(r"\1***", s)


def log(*a):
    print(redact(" ".join(str(x) for x in a)), file=sys.stderr, flush=True)


def normalize_model(name):
    """LiteLLM-style ids carry a provider prefix ('openai/system', 'litellm/openai/system'). The Strands
    CLI 0.6.0 sends that whole string to an OpenAI-compatible endpoint verbatim and fm serve answers
    400 "Unknown model 'openai/system'". Strip only those two provider prefixes."""
    while isinstance(name, str) and name.startswith(("openai/", "litellm/")):
        name = name.split("/", 1)[1]
    return name


# ---------- request compaction ----------
def first_sentence(s, n=90):
    return " ".join((s or "").split()).split(". ")[0][:n]


def flatten_content(c):
    """Message content as plain text. Some clients (Strands through LiteLLM) send an array of parts."""
    if isinstance(c, list):
        return "\n".join(p.get("text", "") if isinstance(p, dict) else str(p)
                         for p in c if not isinstance(p, dict) or p.get("type") in (None, "text", "input_text"))
    return c


def minify_json_text(s):
    """Drop insignificant whitespace from JSON text WITHOUT re-serializing it: numbers keep their spelling
    (3.10 stays 3.10, 0.50 stays 0.50, 1E5 stays 1E5), which json.dumps(json.loads(s)) would not."""
    out, in_str, esc = [], False, False
    for ch in s:
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
            out.append(ch)
        elif ch not in " \t\r\n":
            out.append(ch)
    return "".join(out)


def valid_json(s):
    try:
        json.loads(s or "")
        return True
    except ValueError:
        return False


def normalize_body(body):
    """Make a client request safe to work on: a JSON object, a plain model id, messages that are dicts with text
    content, and only well-formed tools. A malformed field must not turn into a bare 502."""
    if not isinstance(body, dict):
        raise ValueError("request body must be a JSON object")
    if "model" in body:
        body["model"] = normalize_model(body["model"])
    body["messages"] = [m for m in (body.get("messages") or []) if isinstance(m, dict)]
    for m in body["messages"]:
        if isinstance(m.get("content"), list):
            m["content"] = flatten_content(m["content"])
    if body.get("tools"):
        body["tools"] = [t for t in body["tools"]
                         if isinstance(t, dict) and isinstance(t.get("function"), dict) and t["function"].get("name")]
    return body


def conversation_key(body):
    """Identifies one conversation: the client's tool set plus its first user request (stable while the history grows)."""
    first_user = next((m.get("content") for m in body.get("messages", []) if m.get("role") == "user"), "")
    names = tuple(sorted(str((t or {}).get("function", {}).get("name", "")) for t in body.get("tools") or []))
    return hash((names, strip_reminders(first_user if isinstance(first_user, str) else "")[:300]))


class _State(threading.local):
    """Per-request values. Each HTTP request runs in its own thread (ThreadingHTTPServer), so two
    clients (OpenCode and Strands) at the same time can no longer overwrite each other's values."""
    request = ""          # the user's latest request text (judge, engine, fallback)
    reject = None         # rejection message set by repair_call for this request
    write_arg = "filePath"  # OpenCode: filePath; Strands harness: path
    shell = "bash"        # OpenCode: bash; Strands harness: shell
    cwd = None            # working directory of this request's client
    edit_tool = "edit_lines"  # the tool name to TELL the model to call: edit_lines for OpenCode,
    # the client's own native "edit" for Strands -- telling Strands to call edit_lines, a tool
    # it was never given, left it with nothing to do and it just gave up answering in text.


_T = _State()
CWD_BY_CLIENT = {}  # client key (its tool names) -> last working directory it announced




def learn_write_arg(tools):
    names = {t.get("function", {}).get("name") for t in tools or []}
    if "shell" in names and "bash" not in names:
        _T.shell = "shell"
    elif "bash" in names:
        _T.shell = "bash"
    for t in tools or []:
        f = t.get("function", {})
        if f.get("name") == "write":
            props = (f.get("parameters") or {}).get("properties", {})
            _T.write_arg = "path" if "path" in props and "filePath" not in props else "filePath"


ARG_ALIASES = {"path": "filePath", "old_str": "oldString", "new_str": "newString"}


def with_filepath_alias(fn, name, args, cwd):
    """repair_call speaks filePath/oldString/newString (OpenCode's names). Strands' native edit
    tool uses path/old_str/new_str: map every alias present into repair_call's names and back,
    so Strands' edits get the same line-number stripping and exact-text matching OpenCode's do.
    Without this, repair_call silently no-ops on Strands' edit calls (none of the keys it checks
    for exist), the model's labelled oldString never matches the real file text, and it retries
    forever instead of being told why."""
    try:
        a = json.loads(args) if isinstance(args, str) else dict(args)
    except Exception:
        return args
    if not isinstance(a, dict):
        return args
    present = {k: v for k, v in ARG_ALIASES.items() if k in a and v not in a}
    if not present:
        return fn(name, args, cwd)
    for k, v in present.items():
        a[v] = a.pop(k)
    b = json.loads(fn(name, json.dumps(a), cwd))
    for k, v in present.items():
        if v in b:
            b[k] = b.pop(v)
    return json.dumps(b)


def inline_refs(schema):
    """fm serve rejects JSON-schema $ref/$defs ('contains undefined references'), even valid ones.
    Pydantic-built tools (Strands harness todo_write) use them, so inline every local ref."""
    if not isinstance(schema, dict):
        return schema
    defs = {**schema.get("definitions", {}), **schema.get("$defs", {})}

    budget = [5000]  # nodes: a very recursive schema must not explode into megabytes

    def walk(n, seen):
        budget[0] -= 1
        if budget[0] < 0:
            return {"type": "object"}
        if isinstance(n, dict):
            ref = n.get("$ref")
            if isinstance(ref, str) and ref.startswith("#") and not ref.startswith(("#/$defs/", "#/definitions/")):
                return {"type": "object"}  # "#" and pointers into the schema itself: fm serve rejects those too
            if isinstance(ref, str) and ref.startswith(("#/$defs/", "#/definitions/")):
                name = ref.rsplit("/", 1)[1]
                if name in defs and name not in seen:
                    merged = {**defs[name], **{k: v for k, v in n.items() if k != "$ref"}}
                    return walk(merged, seen | {name})
                return {"type": "object"}  # recursive or missing ref: keep the shape loose but valid
            return {k: walk(v, seen) for k, v in n.items() if k not in ("$defs", "definitions")}
        if isinstance(n, list):
            return [walk(x, seen) for x in n]
        return n

    try:
        return walk(schema, frozenset())
    except RecursionError:
        return {"type": "object"}


def _first_member(options):
    """The first member of an anyOf/oneOf/allOf that is not just null: the closest single schema fm serve can read."""
    members = [o for o in options if isinstance(o, dict)]
    return next((o for o in members if o.get("type") != "null"), members[0] if members else {})


def _typed(out):
    """fm serve refuses a schema without a type, a union type, an array without typed items and a string pattern
    (each tested against fm serve, see replay_tools.py). Give such a schema the closest form it accepts."""
    t = out.get("type")
    if isinstance(t, list):  # ["string", "null"], ["object", "boolean"]: keep the first real type
        t = next((x for x in t if x != "null"), "string")
    if not isinstance(t, str):
        if "properties" in out:
            t = "object"
        elif "items" in out:
            t = "array"
        else:
            e = out.get("enum")
            t = {bool: "boolean", int: "integer", float: "number"}.get(type(e[0]), "string") if isinstance(e, list) and e else "string"
    out["type"] = t
    if t == "array" and not (isinstance(out.get("items"), dict) and isinstance(out["items"].get("type"), str)):
        out["items"] = {"type": "string"}
    out.pop("pattern", None)
    return out


def slim_schema(p, is_schema=True):
    """Shrink a tool's parameter schema and rewrite what fm serve cannot read. is_schema is False only for values
    that hold data (enum members, const), which must come through untouched."""
    if isinstance(p, dict):
        if not is_schema:
            return p
        p = dict(p)
        for combo in ("anyOf", "oneOf", "allOf"):
            if isinstance(p.get(combo), list):
                p = {**_first_member(p.pop(combo)), **p}  # the schema's own keys (a description) win over the member's
        out = {}
        for k, v in p.items():
            if k == "description" and isinstance(v, str):
                out[k] = first_sentence(v, 70); continue
            if k in ("examples", "default", "title", "$schema", "additionalProperties"):
                continue
            if k == "properties" and isinstance(v, dict):  # property NAMES are data, never schema keywords
                out[k] = {name: slim_schema(sub) for name, sub in v.items()}
                continue
            out[k] = slim_schema(v, is_schema=k not in ("enum", "const", "required"))
        return _typed(out)
    if isinstance(p, list):
        return [slim_schema(x, is_schema=is_schema) for x in p]
    return p


def size(o):
    return len(json.dumps(o))


EDIT_LINES_TOOL = {"type": "function", "function": {
    "name": "edit_lines",
    "description": "Replace a range of lines in a file. Use the line numbers shown by read. To insert after line N use startLine=N+1 and endLine=N. To delete lines give empty newText.",
    "parameters": {"type": "object", "properties": {
        "filePath": {"type": "string"},
        "startLine": {"type": "integer", "description": "first line to replace (1-based)"},
        "endLine": {"type": "integer", "description": "last line to replace, inclusive"},
        "newText": {"type": "string", "description": "replacement text, without line numbers"}},
        "required": ["filePath", "startLine", "endLine", "newText"]}}}

EL_MAP = {}  # translated tool_call id -> original edit_lines arguments (so history can be shown to the model unchanged)

EDIT_TOOL = "edit_lines" if ELINES else "edit"


def rules_for(tool_name):
    """Same small-model rules, naming whichever edit tool this client actually has."""
    return (
        "\n\nSMALL-MODEL RULES (follow strictly):\n"
        "1. Read a file with the read tool before you change it.\n"
        + (f"2. To change a file call {tool_name} with the line numbers that read shows. newText is plain code, "
           "no line numbers. Replace only the lines that must change.\n" if tool_name == "edit_lines" else
           f"2. To change a file call {tool_name} with oldString copied exactly from the file (no line numbers) "
           "and newString as plain code.\n")
        + "3. After every edit you are shown the updated file. Check it before another edit.\n"
        f"4. When asked to change a file you MUST call {tool_name} yourself. Never tell the user to make the change.\n"
        "5. After you change code, run it and report only the real output. Never claim success without it.\n"
    )


RULES = rules_for(EDIT_TOOL)  # kept for the budget trimmer's length math; compact() picks the real text per request


def numbered(path, limit=80):
    try:
        ls = open(path, encoding="utf-8").read().split("\n")
    except Exception:
        return None
    if ls and ls[-1] == "":
        ls.pop()
    body = "\n".join(f"{i}: {l}" for i, l in enumerate(ls[:limit], 1))
    return body + (f"\n... ({len(ls) - limit} more lines)" if len(ls) > limit else "")


def rewrite_history(msgs, cwd):
    """Show the model its own edit_lines calls, and the updated numbered file as each edit's result."""
    for m in msgs:
        if m.get("role") == "assistant":
            for tc in m.get("tool_calls") or []:
                if tc.get("id") in EL_MAP:
                    tc["function"]["name"] = "edit_lines"
                    tc["function"]["arguments"] = json.dumps(EL_MAP[tc["id"]])
        elif m.get("role") == "tool" and m.get("tool_call_id") in EL_MAP:
            a = EL_MAP[m["tool_call_id"]]
            if re.search(r"\b(error|denied|failed|EACCES|EPERM|not permitted)\b", str(m.get("content") or ""), re.I):
                continue  # the client's write failed: keep its own message, do not claim success
            p = resolve(a.get("filePath", ""), cwd)
            view = numbered(p)
            m["content"] = "Edit applied. File now:\n" + view if view is not None else "Edit applied."
            m["content"] += run_check(p)


RUN_CACHE = {}


def _cap(d, n=500):
    """Keep a module-level cache bounded: drop the oldest entries (dicts keep insertion order)."""
    while len(d) > n:
        try:
            d.pop(next(iter(d)))
        except (KeyError, StopIteration, RuntimeError):  # another request thread changed it meanwhile
            break


def run_check(path):
    """After a .py edit, run the file and show its real output, so a small model can see an
    off-by-one or a wrong result and fix it in the next step. Cached per file content."""
    if os.environ.get("RUN_CHECK", "1") != "1" or not path or not path.endswith(".py") or not os.path.isfile(path):
        return ""
    try:
        src = open(path, encoding="utf-8").read()
    except Exception:
        return ""
    key = (path, hash(src))
    if key not in RUN_CACHE:
        RUN_CACHE[key] = run_candidate(path, src)[-600:]  # sandboxed temp copy, never the user's folder
        _cap(RUN_CACHE)
    return ("\nRunning it now prints:\n" + (RUN_CACHE[key] or "(no output)") +
            "\nCompare this output with what the user asked for. If it differs, call " + EDIT_TOOL + " again to fix it.")


EDIT_VERBS = (r"(?:edit|change|rename|fix|add|replace|update|modify|create|write|save|make|remove|delete|insert|refactor|"
              r"correct|implement|rewrite|append|swap|reverse|convert|increase|decrease|wrap|extract|adjust|patch|tweak|rework)")
# An instruction, not a question: an edit verb opens the request, a sentence or a clause ("In calc.py, fix it so ..."),
# or is chained ("... then write the result to x").
EDIT_INTENT = re.compile(r"(?:^|[.;:!?]\s+|,\s+|\b(?:then|and)\s+)(?:please\s+)?" + EDIT_VERBS + r"\b", re.I)
# "Could you rename x?" is a request although it ends with a question mark.
POLITE_INTENT = re.compile(r"^\s*(?:please\s+)?(?:can|could|would|will)\s+you\s+(?:please\s+)?" + EDIT_VERBS + r"\b", re.I)
# A stated need about a file or a function ("greet.py should say goodbye", "app.py needs a y = 5 line").
NEED_INTENT = re.compile(r"\b(?:should|must|needs?\s+to|has\s+to|have\s+to|supposed\s+to|instead\s+of)\b|\bneeds?\s+(?:a|an|the|\d)\b|\bI\s+need\b", re.I)
FILEISH = re.compile(r"\b[\w-]+\.(?:py|js|ts|json|txt|md|sh)\b|\w\(\)")
FILE_TOKEN = re.compile(r"\b[\w-]+\.(?:py|js|ts|tsx|jsx|json|txt|md|sh|yaml|yml|toml|html|css|go|rs|java|rb|c|h)\b")
# an edit verb alone ("Make a todo list", "Add up 2 and 3") is not a request to change a file: it must also talk about code
CODE_CONTEXT = re.compile(r"\b[\w-]+\.(?:py|js|ts|tsx|jsx|json|txt|md|sh|yaml|yml|toml|html|css|go|rs|java|rb|c|h)\b|\w\(\)|`[^`]+`|"
                          r"\b(?:function|method|class|variable|argument|parameter|loop|lines?|file|code|script|program|bug|import|module|exception)\b", re.I)
QUESTION_START = re.compile(r"^\s*(?:what|why|how|when|where|who|which|does|do|did|is|are|was|were|explain|describe|show|tell|list|summari[sz]e)\b", re.I)
_REMINDER = re.compile(r"<(system-reminder|environment)>.*?</\1>", re.S)


def strip_reminders(text):
    """The Strands harness injects a <system-reminder><environment> block into the user turn: it is not the request."""
    t = _REMINDER.sub(" ", text or "")
    return _REMINDER.sub(" ", t).strip()  # twice: a standalone environment block, or one nested in a reminder


def wants_edit(text):
    """True for a request to CHANGE something; False for a question or a request to look something up."""
    t = strip_reminders(text)
    if not t:
        return False
    if POLITE_INTENT.search(t):
        return bool(CODE_CONTEXT.search(t))
    if t.endswith("?"):
        return False
    if EDIT_INTENT.search(t):
        return bool(CODE_CONTEXT.search(t))
    return not QUESTION_START.search(t) and bool(NEED_INTENT.search(t)) and bool(FILEISH.search(t))


GUARD_USES = {}


GUARD_TTL = 600  # seconds: the same prompt asked again in the same folder later is a new request


def _guard_key(body):
    msgs = body.get("messages", [])
    last_user = next((m for m in reversed(msgs) if m.get("role") == "user"), None)
    return hash((_T.cwd, str(last_user.get("content")) if last_user else ""))


def turn_budget(body, cap=int(os.environ.get("GUARD_CAP_PER_TURN", "4"))):
    """At most `cap` guard resamples per user request, so a guard can never loop forever."""
    n, ts = GUARD_USES.get(_guard_key(body), (0, 0.0))
    return (n if time.time() - ts <= GUARD_TTL else 0) < cap


def spend_guard(body):
    key = _guard_key(body)
    n, ts = GUARD_USES.get(key, (0, 0.0))
    GUARD_USES[key] = ((n if time.time() - ts <= GUARD_TTL else 0) + 1, time.time())
    _cap(GUARD_USES)


def repeated_call(body, msg):
    """Name of a tool call the model already made, with the same arguments, in this turn
    (small models loop on 'read' forever). None when every call is new."""
    msgs = body.get("messages", [])
    last_user = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=-1)
    seen = set()
    for m in msgs[last_user + 1:]:
        for tc in m.get("tool_calls") or []:
            f = tc.get("function", {})
            if f.get("name") in ("edit_lines", "write", "edit"):
                seen = set()  # files changed: reading them again is verification, not a loop
                continue
            try:
                seen.add((f.get("name"), json.dumps(json.loads(f.get("arguments") or "{}"), sort_keys=True)))
            except Exception:
                pass
    for tc in msg.get("tool_calls") or []:
        f = tc.get("function", {})
        try:
            key = (f.get("name"), json.dumps(json.loads(f.get("arguments") or "{}"), sort_keys=True))
        except Exception:
            continue
        if key in seen:
            return f.get("name")
    return None


def missing_edit(body, msg):
    """True when the user asked for a file change, the model is giving its final answer, and no
    edit/write call happened since the user's request (the 'UNCHANGED' failure)."""
    if msg.get("tool_calls") or not body.get("tools"):
        return False  # no tools offered = OpenCode's title/summary request, not the coding turn
    msgs = body.get("messages", [])
    last_user = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=None)
    if last_user is None or not wants_edit(msgs_for_query(body)):
        return False
    for m in msgs[last_user + 1:]:
        for tc in m.get("tool_calls") or []:
            if tc.get("function", {}).get("name") in ("edit_lines", "write", "edit"):
                return False
    return True


def list_counts(obj, path="result", out=None, depth=0):
    """Return 'path has N items' for every list of 3+ entries in a JSON tool result."""
    out = [] if out is None else out
    if depth > 4 or len(out) >= 5:
        return out
    if isinstance(obj, list):
        if len(obj) >= 3:
            out.append(f"{path} has {len(obj)} items")
        for i, v in enumerate(obj[:1]):
            list_counts(v, f"{path}[]", out, depth + 1)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            list_counts(v, k, out, depth + 1)
    return out


def _tokens(s):
    return {w for w in re.split(r"[^a-z0-9]+", (s or "").lower()) if len(w) > 2}


def msgs_for_query(body):
    """Text of the most recent user message (the task the tools must serve)."""
    for m in reversed(body.get("messages", [])):
        if m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(p.get("text", "") for p in c if isinstance(p, dict))
            return c or ""
    return ""


def select_tools(tools, query, keep, max_extra=int(os.environ.get("MAX_EXTRA_TOOLS", "3"))):
    """Core coding tools always stay. Other tools (MCP: AWS, memory, ...) are ranked by
    overlap between the user's request and the tool's name+description; the top few with
    a nonzero score are added, so the model sees the tool the task actually needs."""
    q = _tokens(query)
    core = [t for t in tools if t["function"]["name"] in keep]
    extra = []
    for t in tools:
        f = t["function"]
        if f["name"] in keep:
            continue
        name_hits = len(_tokens(f["name"]) & q)
        score = 3 * name_hits + len(_tokens(f.get("description")) & q)
        if score > 0:
            extra.append((score, t))
    extra.sort(key=lambda x: -x[0])
    return core + [t for _, t in extra[:max_extra]]


def compact(body, cwd=None):
    tools = body.get("tools") or []
    learn_write_arg(tools)
    for t in tools:
        f = t.get("function", {})
        f["description"] = first_sentence(f.get("description"))
        params = slim_schema(inline_refs(f.get("parameters") or {}))
        if params.get("type") != "object":  # a tool's parameters are always an object, even when it takes none
            params = {"type": "object", "properties": params.get("properties", {})}
        f["parameters"] = params
    # OpenCode uses the proxy's deterministic line-range adapter. Strands exposes a native
    # edit tool alongside `shell`; keep that schema so its model can submit oldString/newString.
    strands_client = any(t.get("function", {}).get("name") == "shell" for t in tools)
    _T.edit_tool = "edit" if strands_client else EDIT_TOOL
    if tools and ELINES and not strands_client:
        body["tools"] = [t for t in tools if t["function"]["name"] != "edit"] + [EDIT_LINES_TOOL]
    # An agent session can add many MCP tools. Keep the coding tools; drop the rest if they would not fit.
    keep = set(os.environ.get("KEEP_TOOLS", "bash,shell,read,write,edit,glob,grep,edit_lines,webfetch").split(","))
    if len(size_tools := body.get("tools") or []) and size(size_tools) > TOOLS_BUDGET:
        kept = select_tools(body["tools"], msgs_for_query(body), keep)
        log(f"[prune] tools {len(body['tools'])} -> {len(kept)} ({size(body['tools'])} -> {size(kept)} chars)")
        body["tools"] = kept
    msgs = body.get("messages", [])
    if ELINES:
        rewrite_history(msgs, cwd)
    instruction_roles = {"system", "developer"}
    for m in msgs:
        if isinstance(m.get("content"), list):
            m["content"] = flatten_content(m["content"])
        if m.get("role") in instruction_roles:
            if m.get("role") == "developer":
                m["role"] = "system"
            if isinstance(m.get("content"), str):
                s = re.sub(r"<available_skills>.*?</available_skills>", "", m["content"], flags=re.S)
                s = re.sub(r"<example>.*?</example>", "", s, flags=re.S)
                m["content"] = s[:12000] + rules_for(_T.edit_tool)
    last_user_idx = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=-1)
    for idx, m in enumerate(msgs):
        if m.get("role") == "tool" and isinstance(m.get("content"), str):
            s = m["content"]
            try:  # minify JSON results (MCP tools return pretty or verbose JSON); numbers keep their exact spelling
                obj = json.loads(s)
                s = minify_json_text(s)
                # Small models cannot count long lists. Count them here, exactly, and say so up front.
                notes = list_counts(obj)
                if notes:
                    s = "[exact counts: " + "; ".join(notes) + "]\n" + s
            except Exception:
                pass
            # The result the model must answer from (latest tool message) gets a bigger allowance.
            limit = int(os.environ.get("LATEST_TOOL_CHARS", "5000")) if idx > last_user_idx else 1200
            m["content"] = s if len(s) <= limit else s[:limit] + "\n...[truncated]..."
    # Enforce the budget even when a request has only a system message and
    # one user message. The old guard (len(msgs) > 3) let those requests pass
    # through unchanged, which is how a 49K-token prompt reached an 8K model.
    # Never let an environment override send more than the local model can hold.
    # 22K JSON characters leaves room for the model's response inside its 8K window.
    hard_budget = min(BUDGET, int(os.environ.get("HARD_CAP_CHARS", "22000")))
    for _round in range(200 + len(msgs)):
        if size(body) <= hard_budget:
            break
        # Only whole OLDER turns are removable (before the latest user message). The current
        # user -> assistant(tool_call) -> tool exchange must stay intact, otherwise the tool
        # result is orphaned and fm serve rejects it ("unknown tool_call_id").
        last_user = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=0)
        removable = [
            i for i, m in enumerate(msgs[:last_user])
            if m.get("role") not in instruction_roles
        ]
        if removable:
            i = removable[0]
            del msgs[i]
            while i < len(msgs) - 1 and msgs[i].get("role") == "tool":
                del msgs[i]
            continue
        # Inside the current turn: drop the OLDEST whole assistant(tool_calls)+tool-results group,
        # keeping the latest two, so a long tool loop cannot grow past the window.
        groups = [i for i in range(last_user + 1, len(msgs))
                  if msgs[i].get("role") == "assistant" and msgs[i].get("tool_calls")]
        if len(groups) > 2:
            i = groups[0]
            del msgs[i]
            while i < len(msgs) and msgs[i].get("role") == "tool":
                del msgs[i]
            continue

        changed = False
        for m in msgs:
            if m.get("role") in instruction_roles:
                content = m.get("content")
                if not isinstance(content, str):
                    # Some clients send structured content blocks. Convert the
                    # instruction text to a bounded plain string for the local model.
                    content = json.dumps(content, ensure_ascii=False)
                if len(content) > 6000:
                    rules = rules_for(_T.edit_tool)
                    new = content[:6000 - len(rules)] + rules
                    if len(new) < len(m["content"] if isinstance(m["content"], str) else content):
                        m["content"] = new
                        changed = True
            elif m.get("role") == "user":
                content = m.get("content")
                if not isinstance(content, str):
                    content = json.dumps(content, ensure_ascii=False)
                if len(content) > 7000:
                    new = content[:2500] + "\n...[middle prompt omitted]...\n" + content[-4000:]
                    if len(new) < len(content):
                        m["content"] = new
                        changed = True
        # Stage 2: cut tool results only if instructions/user text alone did not fit the budget.
        if size(body) > hard_budget:
            for m in msgs:
                if m.get("role") == "tool" and isinstance(m.get("content"), str):
                    content = m["content"]
                    if len(content) > 420:
                        m["content"] = content[:400] + "\n...[truncated]..."
                        changed = True
        if not changed:
            # Last resort: instructions + the user's request only. Never keep a tool result
            # without the assistant call it answers (fm serve rejects 'unknown tool_call_id').
            keep = [m for m in msgs if m.get("role") in instruction_roles]
            if last_user < len(msgs) and msgs[last_user].get("role") == "user":
                keep.append(msgs[last_user])
            body["messages"] = keep or msgs[-1:]
            break
    return body


# ---------- tool-call repair ----------
def strip_line_numbers(s, start=None):
    """Remove 'N: ' prefixes if EVERY non-empty line has one and the numbers are consecutive.
    With start=, the first label must equal it, so dict literals like 1: "one" are left alone."""
    if not isinstance(s, str) or not s:
        return s
    lines = s.split("\n")
    nums, rest = [], []
    for ln in lines:
        if ln.strip() == "":
            rest.append(ln); continue
        m = LN.match(ln)
        if not m:
            return s
        nums.append(int(m.group(1))); rest.append(m.group(2))
    if not nums or any(b != a + 1 for a, b in zip(nums, nums[1:])):
        return s
    if start is not None and nums[0] != start:
        return s
    return "\n".join(rest)


def find_exact(text, old):
    """Return the exact substring of text to replace, or None. Never guesses between candidates."""
    if old in text:
        return old
    tl = text.split("\n")
    ol = old.split("\n")
    while ol and ol[-1].strip() == "":
        ol.pop()
    if not ol:
        return None
    n = len(ol)
    # pass 1: same lines ignoring surrounding whitespace
    hits = [i for i in range(len(tl) - n + 1) if all(tl[i + j].strip() == ol[j].strip() for j in range(n))]
    if len(hits) != 1:
        # pass 2: fuzzy, must be strong and unique
        scored = []
        for i in range(len(tl) - n + 1):
            r = difflib.SequenceMatcher(None, "\n".join(tl[i:i + n]), "\n".join(ol)).ratio()
            if r >= 0.9:
                scored.append((r, i))
        if len(scored) != 1:
            return None
        hits = [scored[0][1]]
    i = hits[0]
    return "\n".join(tl[i:i + n])


def reindent(new, old_given, old_real):
    """If the model's oldString had different indentation than the file, shift newString the same way."""
    g = (old_given.split("\n")[0]) if old_given else ""
    r = (old_real.split("\n")[0]) if old_real else ""
    gi, ri = len(g) - len(g.lstrip()), len(r) - len(r.lstrip())
    if gi == ri or not new:
        return new
    d = ri - gi
    out = []
    for ln in new.split("\n"):
        if not ln.strip():
            out.append(ln)
        elif d > 0:
            out.append(r[:d] + ln if r[:d].strip() == "" else " " * d + ln)
        else:
            cut = min(-d, len(ln) - len(ln.lstrip()))
            out.append(ln[cut:])
    return "\n".join(out)


def resolve(path, cwd):
    return path if os.path.isabs(path) else os.path.join(cwd or os.getcwd(), path)


LN_ANY = re.compile(r"^\s*\d+(?:\s*(?:to|-)\s*\d+)?(?:\s*[:|]\s?|\t)")


def strip_labels_all(s, start=None):
    """Prefix mode: the model copied 'N:' labels, so strip a label from every non-empty line (only if all have one)."""
    lines = s.split("\n")
    body = [l for l in lines if l.strip()]
    if start is not None and body:
        first = re.match(r"^\s*(\d+)", body[0])
        if not first or int(first.group(1)) != start:
            return s
    if body and all(LN_ANY.match(l) for l in body):
        return "\n".join(LN_ANY.sub("", l, count=1) if l.strip() else l for l in lines)
    return s


def fix_path(p, cwd, creating=False):
    """Repair a mangled path: existing file by unique basename under cwd; new file placed in cwd if its dir is an ancestor."""
    if not p or not cwd:
        return p
    full = resolve(p, cwd)
    if os.path.exists(full):
        return full
    base = os.path.basename(full)
    if not creating:
        hits = []
        for root, dirs, files in os.walk(cwd):
            if root[len(cwd):].count(os.sep) > 3:
                dirs[:] = []
            if base in files:
                hits.append(os.path.join(root, base))
        return hits[0] if len(hits) == 1 else full
    d = os.path.dirname(full)
    if not os.path.isdir(d) or (cwd.startswith(d.rstrip(os.sep) + os.sep) and d != cwd):
        return os.path.join(cwd, base)
    return full


def syntax_error(path, text):
    if path.endswith(".py"):
        try:
            compile(text, path, "exec"); return None
        except SyntaxError as e:
            return f"line {e.lineno}: {e.msg}"
    if path.endswith(".json"):
        try:
            json.loads(text); return None
        except ValueError as e:
            return str(e)
    return None


def rejection(msg):
    how = ("call edit_lines again with corrected startLine, endLine and newText" if _T.edit_tool == "edit_lines" else
           "retry with oldString copied exactly (no line numbers) and newString containing only code")
    cmd = "echo 'EDIT REJECTED: " + msg.replace("'", "") + " Read the file again, then " + how + ".' >&2; exit 1"
    return _T.shell, json.dumps({"command": cmd, "description": "edit rejected by proxy"} if _T.shell == "bash" else {"command": cmd})


def repair_call(name, args, cwd):
    """Returns the repaired arguments JSON string. A rejected call is signalled via _T.reject (name swapped by caller)."""
    _T.reject = None
    try:
        a = json.loads(args) if isinstance(args, str) else dict(args)
    except Exception:
        return args
    if not isinstance(a, dict):
        return args
    note = []
    if name in ("read", "edit", "write") and isinstance(a.get("filePath"), str):
        np_ = fix_path(a["filePath"], cwd, creating=(name == "write"))
        if np_ != a["filePath"] and np_ != resolve(a["filePath"], cwd):
            note.append(f"path {a['filePath']} -> {np_}")
        a["filePath"] = np_
    if name == "write" and isinstance(a.get("content"), str):
        c = a["content"]
        if str(a.get("filePath", "")).lower().endswith(CODE_EXT):  # TSV, YAML and tables legitimately start lines with 1, 2, 3
            c = strip_line_numbers(a["content"])
            if c == a["content"]:
                c = strip_labels_all(c) if LN_ANY.match(c.split("\n")[0] or "") else c
        if c != a["content"]:
            a["content"] = c; note.append("stripped line numbers from write")
        err = syntax_error(a.get("filePath", ""), a["content"])
        if err:
            _T.reject = (f"write would create an invalid file ({err}). A .py file must contain Python source code, "
                      "for example print(\"text\") to print text, not the text itself.") if str(a.get("filePath", "")).endswith(".py") \
                else f"write would create invalid file ({err})."
    if name == "edit" and isinstance(a.get("oldString"), str):
        old, new = strip_line_numbers(a["oldString"]), strip_line_numbers(a.get("newString", ""))
        if old != a["oldString"]:  # prefix mode: model copied read labels, newString is polluted the same way
            new = strip_labels_all(new)
        if (old, new) != (a["oldString"], a.get("newString", "")):
            note.append("stripped line numbers from edit")
        p = resolve(a.get("filePath", ""), cwd)
        try:
            text = open(p, encoding="utf-8").read()
        except Exception:
            text = None
        if text is not None and old:
            real = find_exact(text, old)
            if real is not None and real != old:
                new = reindent(new, old, real); old = real; note.append("matched oldString to file text")
            elif real is None:
                note.append("NO UNIQUE MATCH: left unchanged so OpenCode reports the failure")
            if text is not None and old in text:
                result = text.replace(old, new) if a.get("replaceAll") else text.replace(old, new, 1)
                if syntax_error(p, text) is None:
                    err = syntax_error(p, result)
                    if err:
                        _T.reject = f"edit would break {os.path.basename(p)} ({err})."
        a["oldString"], a["newString"] = old, new
    if note:
        log(f"[repair] {name}: " + "; ".join(note))
    return json.dumps(a)


def repair_message(msg, cwd):
    for tc in msg.get("tool_calls") or []:
        f = tc.get("function", {})
        f["arguments"] = repair_call(f.get("name"), f.get("arguments"), cwd)
        if _T.reject:
            log("[repair] REJECTED: " + _T.reject)
            f["name"], f["arguments"] = rejection(_T.reject)
    return msg




def _indent(l):
    return len(l) - len(l.lstrip())


def reindent_by_position(old_lines, new_lines):
    """Map each non-blank new line to the indent of the non-blank old line at the same
    position, when the counts match (the common case: the model rewrote line-for-line but
    dropped all indentation). Returns None when the line count changed, so the caller's
    insert/delete-aware fallback runs instead. Exact per original line, not a single shift,
    so a replacement mixing levels (an unindented def next to its indented body) comes out right."""
    old_nb = [l for l in old_lines if l.strip()]
    new_idx = [i for i, l in enumerate(new_lines) if l.strip()]
    if len(old_nb) != len(new_idx) or not old_nb:
        return None
    out = list(new_lines)
    for old_l, i in zip(old_nb, new_idx):
        out[i] = " " * _indent(old_l) + new_lines[i].strip()
    return out


def translate_edit_lines(a, cwd):
    """edit_lines -> deterministic whole-file write. Returns (path, content, retry_err, fatal_err)."""
    path = fix_path(a.get("filePath", ""), cwd)
    try:
        text = open(path, encoding="utf-8").read()
    except Exception:
        return None, None, None, f"file not found: {a.get('filePath')}. Use read or glob to find it."
    lines = text.split("\n")
    trailing = text.endswith("\n")
    if trailing:
        lines.pop()
    n = len(lines)
    try:
        s, e = int(a["startLine"]), int(a["endLine"])
    except Exception:
        return None, None, None, "startLine and endLine must be integers."
    # A small model often overshoots endLine (it hallucinates the file is longer than it is).
    # That is a recoverable overshoot, not a fatal error: clamp endLine to the file end -- there
    # are no lines beyond n to affect -- so "replace lines 1-4" on a 2-line file becomes "replace
    # the whole file", which is what the model meant. The judge/engine then verifies the result.
    # startLine stays strictly validated: a start past n+1 is a genuine confusion worth rejecting.
    if not (1 <= s <= n + 1):
        return None, None, None, f"invalid startLine {s}: the file has {n} lines. Read it again."
    e = min(e, n)
    if e < s - 1:
        return None, None, None, f"invalid range {s}-{e}: the file has {n} lines. Read it again."
    nt = a.get("newText") or ""
    nt2 = strip_line_numbers(nt, start=s)
    nt = nt2 if nt2 != nt else strip_labels_all(nt, start=s)
    new = nt.split("\n") if nt != "" else []
    if new and new[-1] == "" and nt.endswith("\n"):
        new.pop()
    first = next((l for l in new if l.strip()), "")
    if first and _indent(first) == 0:  # the block starts at column 0: the model may have dropped the indentation
        old_range = lines[s - 1:e] if e >= s else []
        flat = all(_indent(l) == 0 for l in new if l.strip())  # ALL indentation dropped, not only the base indent
        remapped = reindent_by_position(old_range, new) if flat else None
        if remapped is not None:
            new = remapped  # exact per-line indent from the lines being replaced
        else:
            prev = lines[s - 2] if s >= 2 else ""
            if e >= s:
                ref = _indent(lines[s - 1])
            else:
                ref = _indent(prev) + (4 if prev.rstrip().endswith(":") else 0)
                if ref and re.match(r"\s*(?:return|raise|break|continue)\b", prev):
                    ref = 0  # nothing can follow these in the same block: the model means top-level code
            if ref > 0:
                shifted, cur = [], ref
                for l in new:
                    if not l.strip():
                        shifted.append(l)
                        continue
                    shifted.append(" " * (cur if flat else ref) + l)  # a structured block keeps its own relative indents
                    if flat and re.match(r"\s*(?:return|raise|break|continue)\b", l):
                        cur = max(ref - 4, 0)  # the next flat line follows a block-ending statement: one level out
                new = shifted
    res = lines[:s - 1] + new + lines[e:]
    content = "\n".join(res) + ("\n" if trailing or not res else "")
    if syntax_error(path, text) is None:
        err = syntax_error(path, content)
        if err:
            return path, content, f"your edit_lines call would make {os.path.basename(path)} invalid ({err}); the file is unchanged", None
    return path, content, None, None



JUDGE = os.environ.get("JUDGE", "1") == "1"


SANDBOX = "/usr/bin/sandbox-exec"
_SANDBOX_OK = None


def sandbox_available():
    """sandbox-exec cannot be applied inside another sandbox (e.g. when the proxy is started by an
    agent that is itself sandboxed): 'sandbox_apply: Operation not permitted'. Probe once."""
    global _SANDBOX_OK
    if _SANDBOX_OK is None:
        try:
            r = subprocess.run([SANDBOX, "-p", "(version 1)(allow default)", "/usr/bin/true"],
                               capture_output=True, timeout=10)
            _SANDBOX_OK = r.returncode == 0
        except Exception:
            _SANDBOX_OK = False
        if not _SANDBOX_OK:
            log("[sandbox] sandbox-exec is unavailable here (already inside a sandbox?): model-written code runs in a "
                "temp copy with an empty environment only. Set REQUIRE_SANDBOX=1 to refuse instead.")
    return _SANDBOX_OK


_ACTIVE = {}  # pid (= process group) -> temp copy, for candidate runs in flight; killed if the proxy is stopped
_LOGGED = set()


def log_once(msg):
    if msg not in _LOGGED:
        _LOGGED.add(msg)
        log(msg)


def kill_active():
    """Kill every candidate run still in flight and remove its temp copy (SIGTERM handler, and tests)."""
    import shutil
    for pid, d in list(_ACTIVE.items()):
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
        shutil.rmtree(d, ignore_errors=True)
        _ACTIVE.pop(pid, None)


def copy_project(src, d, max_files=300, max_bytes=4_000_000):
    """Copy the folder of the edited file into the throwaway directory: sub-folders (three levels), no dotfiles
    (.env), no symlinks (they could point outside), no huge files, no virtualenvs."""
    import shutil
    n = total = 0
    for root, dirs, files in os.walk(src, followlinks=False):
        rel = os.path.relpath(root, src)
        dirs[:] = [x for x in sorted(dirs) if not x.startswith(".") and x not in ("node_modules", "__pycache__", "venv", "env")
                   and not os.path.islink(os.path.join(root, x))] if rel.count(os.sep) < 2 else []
        for f in sorted(files):
            fp = os.path.join(root, f)
            try:
                size = os.path.getsize(fp)
                if f.startswith(".") or os.path.islink(fp) or size > 200_000 or n >= max_files or total + size > max_bytes:
                    continue
                dest = os.path.join(d, "" if rel == "." else rel, f)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy(fp, dest)
            except OSError:
                continue  # unreadable file: the run just does not see it
            n, total = n + 1, total + size


def run_candidate(path, content):
    """Run a version of a .py file in a throwaway copy of its folder and return its output, or None when it
    could not be run (REQUIRE_SANDBOX=1 and no sandbox).

    The code is written by the model. When sandbox-exec can be applied it runs under it: no network, no file
    writes outside the temp copy. When it cannot be applied (the proxy was started inside another sandbox, which
    then still wraps this process, or sandbox-exec is missing) the code runs WITHOUT that layer: it is logged,
    and REQUIRE_SANDBOX=1 refuses instead. Either way: an empty environment (no cloud keys), no stdin, CPU, file
    size and open-file limits, its own process group killed as a whole after 5 s. READS are not restricted by the
    profile, and this is not a security boundary: the agent's own shell tool runs model-written commands with
    your privileges anyway."""
    import tempfile, shutil
    sandboxed = os.path.exists(SANDBOX) and sandbox_available()
    if not sandboxed:
        if os.environ.get("REQUIRE_SANDBOX") == "1":
            return None
        log_once("[sandbox] model-written code is being run WITHOUT sandbox-exec (not available here); "
                 "it still gets a temp copy, an empty environment, no stdin and CPU/file limits. Set REQUIRE_SANDBOX=1 to refuse.")
    d = os.path.realpath(tempfile.mkdtemp(prefix="fmjudge-", dir="/tmp"))
    pr = None
    try:
        copy_project(os.path.dirname(path), d)
        target = os.path.join(d, os.path.basename(path))
        open(target, "w", encoding="utf-8").write(content)
        profile = ('(version 1)(allow default)(deny network*)(deny file-write*)'
                   f'(allow file-write* (subpath "{d}") (literal "/dev/null") (literal "/dev/tty"))')
        # -E -s -B: ignore PYTHON* env vars and user site-packages, write no .pyc; unlike -I this keeps
        # the script's own folder on sys.path, so sibling imports (import helper) work.
        inner = ([SANDBOX, "-p", profile] if sandboxed else []) + [sys.executable, "-E", "-s", "-B", os.path.basename(path)]
        cmd = ["/bin/sh", "-c", 'ulimit -t 5; ulimit -f 4000; ulimit -n 64; exec "$@"', "sh"] + inner
        pr = subprocess.Popen(cmd, cwd=d, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding="utf-8", errors="replace", env={"PATH": "/usr/bin:/bin", "HOME": d, "TMPDIR": d},
                              start_new_session=True)
        _ACTIVE[pr.pid] = d
        try:
            out, _ = pr.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(pr.pid, signal.SIGKILL)
            except OSError:
                pr.kill()
            try:
                pr.communicate(timeout=2)  # a detached grandchild can keep the pipe open: do not wait for it
            except Exception:
                pass
            return "(timed out after 5 s)"
        return (out or "").strip()[-800:]
    except Exception as e:  # the check itself failed: say so instead of failing the whole request
        return f"(could not run: {type(e).__name__}: {e})"
    finally:
        if pr is not None:
            _ACTIVE.pop(pr.pid, None)
        shutil.rmtree(d, ignore_errors=True)


def new_adjacent_duplicate(path, content):
    """A non-trivial line that now appears twice in a row and did not before: the usual
    overlapping-edit slip (print(greet('bob')) twice). Returns the line, or None."""
    try:
        old = open(path, encoding="utf-8").read()
    except Exception:
        old = ""
    generic = {"print()", "pass", "else:", "try:", "finally:", "return", "continue", "break", "...", "}", ")", "]", '"""', "'''"}

    def pairs(t):
        ls = [l.strip() for l in t.splitlines() if l.strip()]
        return {a for a, b in zip(ls, ls[1:]) if a == b and len(a) > 3 and a not in generic}
    new = pairs(content) - pairs(old)
    return next(iter(new), None)


def judge_edit(request, path, content):
    """Ask the same local model a narrow yes/no question about the edited program's REAL output.
    Returns (ok, output). Small models check a concrete result far better than they write code."""
    if not (JUDGE and request and path.endswith(".py")):
        return True, None
    out = run_candidate(path, content)
    if out is None:  # REQUIRE_SANDBOX=1 and no sandbox: nothing was run, so nothing can be verified
        log("[judge] skipped: no sandbox and REQUIRE_SANDBOX=1")
        return True, None
    dup = None if re.search(r"\b(twice|thrice|again|repeat\w*|duplicat\w*|\w+ times|second time|another|(?:one|once) more|extra|copy|copies)\b", request, re.I) \
        else new_adjacent_duplicate(path, content)
    if dup:
        log(f"[judge] NO (duplicated line {dup!r}) output={out[:80]!r}")
        return False, out
    q = ("A user asked for a change to a Python file.\n\nRequest: " + request.strip()[:600] +
         "\n\nThe file after the change:\n" + content[:3000] +
         "\n\nWhen run, it prints exactly:\n" + (out or "(nothing)") +
         "\n\nDoes the file now do what the request asks, and is the printed output what the request expects? "
         "Answer with one word: YES or NO.")
    try:
        req = urllib.request.Request(UP + "/v1/chat/completions", json.dumps({
            "model": "system", "stream": False, "temperature": 0, "max_tokens": 5,
            "messages": [{"role": "system", "content": "You are a strict code reviewer. Answer only YES or NO."},
                         {"role": "user", "content": q}]}).encode(), {"Content-Type": "application/json"})
        ans = json.loads(urllib.request.urlopen(req, timeout=120).read())["choices"][0]["message"].get("content") or ""
    except Exception as e:
        log(f"[judge] error {type(e).__name__}: {e} -> treated as NO (unverified)")
        return False, out
    ok = ans.strip().lstrip("*\"'` ").upper().startswith("YES") and not re.search(r"\b(NO|NOT|BUT|HOWEVER)\b", ans.upper())
    log(f"[judge] {'YES' if ok else 'NO'} ({ans.strip()[:20]!r}) output={out[:80]!r}")
    return ok, out



ENGINE_TRIES = int(os.environ.get("ENGINE_TRIES", "4"))


def _pitfall_hints(code, out, original=""):
    """Generic Python slips a small model makes; only the ones that apply to this code are shown."""
    h = []
    if "range(" in code:
        h.append("In Python, range(a, b) stops BEFORE b.")
    new_lines = [n.strip() for n in code.splitlines() if n.strip()]
    # a line that was only MODIFIED (e.g. range(1, 4) -> range(1, 5)) is not "removed"
    dropped = [l.strip() for l in original.splitlines() if l.strip() and l.strip() not in new_lines
               and not any(difflib.SequenceMatcher(None, l.strip(), n).ratio() >= 0.85 for n in new_lines)]
    if dropped:
        h.append("Your version removed these original lines; keep them unless the request says to remove them: " + "; ".join(dropped[:3]) + ".")
    if not out:
        h.append("The file printed nothing: it must be Python code that prints, e.g. print(...), not the text itself.")
    return " ".join(h)


def _ask_rewrite(fname, original, request, history):
    msgs = [{"role": "system", "content": "You edit Python files. Reply with ONLY the complete new file inside one ```python code block."},
            {"role": "user", "content": f"File {fname}:\n```python\n{original}```\nChange request: {request.strip()[:600]}\n"
             "Change only what the request asks for. Keep every other line exactly as it is: names, blank lines and comments.\n"
             f"Return the complete updated {fname}."}]
    msgs += history
    req = urllib.request.Request(UP + "/v1/chat/completions", json.dumps({
        "model": "system", "stream": False, "temperature": 0 if not history else 0.7, "max_tokens": min(1800, len(original) // 2 + 300),
        "messages": msgs}).encode(), {"Content-Type": "application/json"})
    t = json.loads(urllib.request.urlopen(req, timeout=120).read())["choices"][0]["message"].get("content") or ""
    m = re.search(r"```(?:python|py)?\n(.*?)```", t, re.S)
    code = (m.group(1) if m else t).rstrip("\n") + "\n"
    return code, t


def edit_engine(request, path, model_content):
    """Make a .py edit correct on the LOCAL model: accept the agent's own edit if the judge passes it;
    otherwise generate the whole file from a small focused prompt, run it, judge the real output,
    and retry with the real output + pitfall hints. Returns content to write, or None (leave file unchanged)."""
    try:
        original = open(path, encoding="utf-8").read()
    except Exception:
        original = None
    ok, out = judge_edit(request, path, model_content)
    if ok and original is not None and model_content == original:
        log("[engine] the candidate is identical to the file on disk: a request to change a file is not met by no change")
        ok = False  # the judge saw a plausible output; nothing changed, so nothing was done
    if ok:
        return model_content
    if original is None:
        return None
    if len(original) > int(os.environ.get("ENGINE_MAX_CHARS", "4000")):
        log(f"[engine] {os.path.basename(path)} is {len(original)} chars: too big to rewrite whole on an 8K model")
        return None
    fname, history = os.path.basename(path), []
    for i in range(ENGINE_TRIES):
        try:
            code, raw = _ask_rewrite(fname, original, request, history)
        except Exception as e:
            log(f"[engine] error {type(e).__name__}: {e}"); return None
        if syntax_error(path, code):
            history += [{"role": "assistant", "content": raw}, {"role": "user", "content": "That is not valid Python. Return the complete corrected file."}]
            continue
        if code == original:
            history += [{"role": "assistant", "content": raw}, {"role": "user", "content":
                        "Your version is identical to the original file. The request asks for a change. Return the complete file with the change made."}]
            continue
        orig_n = len([l for l in original.splitlines() if l.strip()])
        if (orig_n >= 6 and len([l for l in code.splitlines() if l.strip()]) < 0.8 * orig_n
                and not re.search(r"\b(remove|delete|drop|strip|clean)\w*\b", request, re.I)):
            history += [{"role": "assistant", "content": raw}, {"role": "user", "content":
                        "Your version is missing most of the original file. Return the COMPLETE file with the change."}]
            continue
        ok, out = judge_edit(request, path, code)
        log(f"[engine] try {i}: {'ACCEPT' if ok else 'reject'} output={(out or '')[:60]!r}")
        if ok:
            return code
        history += [{"role": "assistant", "content": raw}, {"role": "user", "content":
                    f"Change request again: {request.strip()[:600]}\nYour version prints:\n{out or '(nothing)'}\n"
                    f"That does not match the request. {_pitfall_hints(code, out, original)} Return the complete corrected file."}]
    return None


def engine_fallback(body, cwd):
    """The model ended its turn without editing although the user asked for a change, and the nudges
    are used up. Find the one .py file the request names, run the edit engine on it, and return a
    synthetic write tool call (client's own tool name and argument) - or None."""
    if not (JUDGE and cwd):
        return None
    req = strip_reminders(_T.request or "")
    names = {n for n in re.findall(r"[\w./-]+\.py\b", req)}
    # a file the request says to leave alone is context, not the target ("... and leave pricing.py unchanged")
    protected = set(re.findall(r"(?:leave|keep)\s+([\w./-]+\.py)\s+(?:unchanged|as it is|as is|alone)", req, re.I)
                    + re.findall(r"(?:do not|don't|never|without)\s+(?:change|changing|modify|modifying|touch|touching|edit|editing)\s+([\w./-]+\.py)", req, re.I))
    names -= protected
    paths = [resolve(n, cwd) for n in names if os.path.isfile(resolve(n, cwd))]
    if not names and not protected and not FILE_TOKEN.search(req):  # "Fix the bug in the calculator": the folder's only .py file is the target
        try:
            only = [os.path.join(cwd, f) for f in sorted(os.listdir(cwd)) if f.endswith(".py")]
        except OSError:
            only = []
        if len(only) == 1:
            paths = only
    if len(paths) != 1:
        return None
    path = paths[0]
    if not os.path.realpath(path).startswith(os.path.realpath(cwd) + os.sep):
        log(f"[fallback] {path} is outside the working folder: not touching it")
        return None
    try:
        original = open(path, encoding="utf-8").read()
    except Exception:
        return None
    fixed = edit_engine(req, path, original)
    if not fixed or fixed == original:
        return None
    log(f"[fallback] proxy wrote the edit for {os.path.basename(path)} via the edit engine")
    return {"role": "assistant", "content": "", "tool_calls": [{"id": "fb_" + str(int(time.time() * 1000)), "type": "function",
            "function": {"name": "write", "arguments": json.dumps({_T.write_arg: path, "content": fixed})}}]}


SRC_CLOBBER = re.compile(r"(?:>>?|\btee\b(?:\s+-a)?)\s*['\"]?([^\s'\";|&]+\.(?:py|js|ts|json|go|rs|java|rb|sh))\b")


def shell_clobbers_source(command, cwd=None):
    """Name of a source file a shell command would overwrite via redirection/tee, else None.
    Small models 'verify' an edit with  echo '3' > v.py  and destroy the edit they just made."""
    for m in SRC_CLOBBER.finditer(command or ""):
        p = m.group(1)
        full = p if os.path.isabs(p) else os.path.join(cwd or os.getcwd(), p)
        if os.path.isfile(full):  # creating a new output file is fine; overwriting existing source is not
            return p
    return None

def coalesce_same_file_edits(msg, cwd):
    """When one assistant message issues multiple edit calls for the SAME file (Strands often
    does this, one call per occurrence it wants to rename), apply them in order against an
    evolving in-memory buffer -- not each against the stale on-disk original -- then verify the
    combined result once and collapse the whole group into a single write. Processing each
    independently against disk left a file with only some occurrences renamed (a NameError on
    the old or new name), because call 2's oldString was matched against text call 1 had not
    actually been written to disk yet by the time call 2 was repaired."""
    if not JUDGE:
        return
    calls = msg.get("tool_calls") or []
    by_path = {}
    for i, tc in enumerate(calls):
        f = tc.get("function", {})
        if f.get("name") != "edit":
            continue
        try:
            a = json.loads(f.get("arguments") or "{}")
        except Exception:
            continue
        if not isinstance(a, dict):
            continue
        old, new = a.get("old_str", a.get("oldString")), a.get("new_str", a.get("newString"))
        p = a.get("path") or a.get("filePath")
        if isinstance(old, str) and isinstance(new, str) and p:
            by_path.setdefault(resolve(p, cwd), []).append((i, old, new, bool(a.get("replaceAll"))))
    for rp, edits in by_path.items():
        if len(edits) < 2 or not rp.endswith(".py"):
            continue
        try:
            text = open(rp, encoding="utf-8").read()
        except Exception:
            continue
        ok_all = True
        for _, old, new, replace_all in edits:
            old_s, new_s = strip_line_numbers(old), strip_line_numbers(new)
            real = find_exact(text, old_s)
            if real is None:
                ok_all = False
                break
            text = text.replace(real, new_s) if replace_all else text.replace(real, new_s, 1)
        if not ok_all:
            continue  # leave the calls alone; the normal per-call path reports the real failure
        fixed = edit_engine(_T.request, rp, text)
        first_i = edits[0][0]
        if fixed is None:
            why = "no version passed the run-and-check, so the file was left unchanged"
            log(f"[coalesce] {len(edits)} edit calls on {os.path.basename(rp)}: combined result rejected: {why}")
            for i, _, _, _ in edits:
                if i == first_i:
                    calls[i]["function"]["name"], calls[i]["function"]["arguments"] = rejection(why)
                else:
                    calls[i]["function"]["name"], calls[i]["function"]["arguments"] = _T.shell, json.dumps({"command": "true"})
            continue
        log(f"[coalesce] merged {len(edits)} edit calls on {os.path.basename(rp)} into one verified write")
        for i, _, _, _ in edits:
            if i == first_i:
                calls[i]["function"]["name"] = "write"
                calls[i]["function"]["arguments"] = json.dumps({_T.write_arg: rp, "content": fixed})
            else:
                calls[i]["function"]["name"], calls[i]["function"]["arguments"] = _T.shell, json.dumps({"command": "true"})


def process(msg, cwd, final):
    """Translate/repair tool calls in place. Returns a retry message if the model should try again."""
    coalesce_same_file_edits(msg, cwd)
    if ELINES and msg.get("tool_calls"):
        seen_files, kept = set(), []
        for tc in msg["tool_calls"]:
            f = tc.get("function", {})
            if f.get("name") == "edit_lines":
                try:
                    fp = json.loads(f.get("arguments") or "{}").get("filePath")
                except Exception:
                    fp = None
                key = resolve(str(fp), cwd) if fp else None
                if key and key in seen_files:  # built from the same stale file, it would wipe the first edit
                    log(f"[edit_lines] dropped a second edit_lines call on {os.path.basename(key)} in one reply")
                    continue
                if key:
                    seen_files.add(key)
            kept.append(tc)
        msg["tool_calls"] = kept
    for tc in msg.get("tool_calls") or []:
        f = tc.get("function", {})
        if ELINES and f.get("name") == "edit_lines":
            try:
                a = json.loads(f.get("arguments") or "{}")
            except Exception:
                a = {}
            if not isinstance(a, dict):
                a = {}
            path, content, retry, fatal = translate_edit_lines(a, cwd)
            if retry and not final:
                return retry
            if not (retry or fatal) and JUDGE and path.endswith(".py"):
                fixed = edit_engine(_T.request, path, content)
                if fixed is None:
                    fatal = "no edit passed the run-and-check, so the file was left unchanged"
                else:
                    content = fixed
            if retry or fatal:
                log("[edit_lines] REJECTED: " + (retry or fatal))
                f["name"], f["arguments"] = rejection(retry or fatal)
                continue
            a["filePath"] = path
            tc["id"] = "el_" + str(tc.get("id") or int(time.time() * 1000))
            EL_MAP[tc["id"]] = a
            _cap(EL_MAP)
            f["name"], f["arguments"] = "write", json.dumps({_T.write_arg: path, "content": content})
            log(f"[edit_lines] applied lines {a.get('startLine')}-{a.get('endLine')} of {os.path.basename(path)}")
        elif f.get("name") in ("bash", "shell"):
            try:
                cmd = json.loads(f.get("arguments") or "{}").get("command", "")
            except Exception:
                cmd = ""
            victim = shell_clobbers_source(cmd, cwd)
            if victim:
                why = (f"that shell command would overwrite the source file {victim}. Never write to source files with "
                       "shell redirection or tee; to check your change, run the program (for example python3 file.py) and read its output")
                if not final:
                    return why
                log("[shell] REJECTED: " + why)
                f["name"], f["arguments"] = rejection(why)
        elif REPAIR:
            f["arguments"] = with_filepath_alias(repair_call, f.get("name"), f.get("arguments"), cwd)
            if JUDGE and f.get("name") == "write" and not _T.reject:
                try:
                    wa = json.loads(f["arguments"])
                except Exception:
                    wa = {}
                key = "path" if "path" in wa else "filePath"
                wp = resolve(str(wa.get(key, "")), cwd) if cwd or str(wa.get(key, "")).startswith("/") else ""
                if wp.endswith(".py") and os.path.isfile(wp) and isinstance(wa.get("content"), str):
                    fixed = edit_engine(_T.request, wp, wa["content"])
                    if fixed is None:
                        f["name"], f["arguments"] = rejection("no version passed the run-and-check, so the file was left unchanged")
                        continue
                    wa["content"] = fixed
                    f["arguments"] = json.dumps(wa)
            # A client-native edit tool (Strands: old_str/new_str; OpenCode's own "edit" is
            # replaced by edit_lines above, so this is Strands-only today). repair_call already
            # matched oldString to the real file text and rejected a syntax-breaking result, but
            # it never RUNS the result -- so a logically wrong edit (e.g. renaming a function
            # without updating its call site) passed straight through before this fix.
            # Route it through the same run-and-judge-and-fix pipeline write/edit_lines get.
            if JUDGE and f.get("name") == "edit" and not _T.reject:
                try:
                    ea = json.loads(f["arguments"])
                except Exception:
                    ea = {}
                ep = resolve(str(ea.get("filePath") or ea.get("path") or ""), cwd)
                # with_filepath_alias has already mapped the args BACK to the client's own names,
                # so a Strands edit arrives as old_str/new_str, not oldString/newString. Read both.
                old = ea.get("oldString", ea.get("old_str"))
                new = ea.get("newString", ea.get("new_str"))
                if ep.endswith(".py") and os.path.isfile(ep) and isinstance(old, str) and isinstance(new, str):
                    try:
                        original = open(ep, encoding="utf-8").read()
                    except Exception:
                        original = None
                    if original is not None:
                        replace_all = bool(ea.get("replaceAll") or ea.get("replace_all"))
                        if old and old in original:
                            # the model's edit can be applied as-is: this is what the client would do
                            client_result = original.replace(old, new) if replace_all else original.replace(old, new, 1)
                        else:
                            # empty old_str (Strands' append idiom) or no match: the client's edit would
                            # apply nothing or error. Let the engine edit from the request instead of
                            # leaving the model stuck -- same mechanism that makes OpenCode's path reliable.
                            client_result = original
                        fixed = edit_engine(_T.request, ep, client_result)
                        if fixed is None:
                            f["name"], f["arguments"] = rejection("no version passed the run-and-check, so the file was left unchanged")
                            continue
                        if fixed != client_result:
                            # either the engine corrected a logically wrong edit (e.g. a dangling
                            # reference to a renamed function), or the model's old/new pair never
                            # matched so only a whole-file write can carry the change. Write the
                            # verified file; a plain old/new replace cannot express either case.
                            f["name"], f["arguments"] = "write", json.dumps({_T.write_arg: ep, "content": fixed})
            if _T.reject:
                if not final:
                    return _T.reject
                log("[repair] REJECTED: " + _T.reject)
                f["name"], f["arguments"] = rejection(_T.reject)
    return None


# ---------- server ----------
def sse(obj):
    return ("data: " + json.dumps(obj) + "\n\n").encode()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, ctype, data):
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def host_ok(self):
        """A web page can make a browser POST to http://127.0.0.1:1977 with a foreign Host (DNS rebinding): refuse it."""
        host = (self.headers.get("Host") or "").strip().lower()
        host = host.split("]")[0].lstrip("[") if host.startswith("[") else host.rsplit(":", 1)[0] if ":" in host else host
        return host in ("127.0.0.1", "localhost", "::1", "")

    def deny(self, code, message):
        self.reply(code, "application/json", json.dumps({"error": {"message": message, "type": "proxy_error", "code": str(code)}}).encode())

    def do_GET(self):
        if not self.host_ok() or not self.path.startswith("/"):
            return self.deny(403, "bad Host header or path")
        try:
            self.reply(200, "application/json", urllib.request.urlopen(UP + self.path, timeout=30).read())
        except urllib.error.HTTPError as e:
            self.reply(e.code, "application/json", e.read())
        except Exception as e:  # upstream down: answer, do not drop the connection
            self.deny(502, f"upstream unreachable: {type(e).__name__}")

    def do_POST(self):
        if not self.host_ok():
            return self.deny(403, "bad Host header")
        try:
            self._post()
        except Exception as e:  # never drop the connection without an answer
            log(f"[error] {type(e).__name__}: {e}")
            err = json.dumps({"error": {"message": f"proxy error: {type(e).__name__}: {e}", "type": "proxy_error", "code": "502"}})
            try:
                self.reply(502, "application/json", err.encode())
            except Exception:
                pass

    def _post(self):
        body = normalize_body(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)))))
        cwd = None
        for m in body.get("messages", []):
            # OpenCode states it in the system prompt; the Strands harness in a user-message <environment> block.
            if m.get("role") in ("system", "user") and cwd is None:
                c = m.get("content")
                c = c if isinstance(c, str) else json.dumps(c)
                mm = re.search(r"Working directory:[ \t]*(.+?)[ \t]*(?:<|\\n|\n|$)", c)  # paths may contain spaces
                if mm:
                    cwd = mm.group(1)
        # Strands sends <environment> only on a run's first request: remember it per client (keyed by its tool set).
        ckey = conversation_key(body)
        if cwd:
            CWD_BY_CLIENT[ckey] = cwd
        elif body.get("tools"):
            cwd = CWD_BY_CLIENT.get(ckey)
        _T.cwd = cwd
        _T.request = strip_reminders(msgs_for_query(body))
        before = size(body)
        if MODE == "capture":
            json.dump(body, open(os.path.join(os.environ.get("DUMP_DIR", "."), "last_request.json"), "w"), indent=1)
        else:
            body = compact(body, cwd)
        want_stream = bool(body.get("stream"))
        want_usage = bool((body.get("stream_options") or {}).get("include_usage"))
        body["stream"] = False
        body.pop("stream_options", None)
        try:
            asked = int(body.get("max_tokens") or REPLY_TOKENS)
        except (TypeError, ValueError):
            asked = REPLY_TOKENS
        body["max_tokens"] = min(asked, REPLY_TOKENS)
        log(f"[{MODE}] {before} -> {size(body)} chars, tools={len(body.get('tools') or [])}, msgs={len(body['messages'])}, roles={[m.get('role') for m in body.get('messages', [])]}, msg_sizes={[len(json.dumps(m.get('content', ''))) for m in body.get('messages', [])]}")
        attempt_body = body
        for attempt in range(RETRIES + 1):
            if os.environ.get("DUMP"): json.dump(attempt_body, open(os.path.join(os.environ.get("DUMP_DIR", "."), "last_upstream.json"), "w"))
            req = urllib.request.Request(UP + self.path, json.dumps(attempt_body).encode(), {"Content-Type": "application/json"})
            try:
                data = json.loads(urllib.request.urlopen(req, timeout=300).read())
            except urllib.error.HTTPError as e:
                payload = e.read()
                if want_stream:  # streaming clients expect SSE, even for an error
                    blob = b"data: " + payload + b"\n\ndata: [DONE]\n\n"
                    self.send_response(e.code); self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(blob))); self.end_headers(); self.wfile.write(blob)
                    return
                return self.reply(e.code, "application/json", payload)
            ch = (data.get("choices") or [{}])[0]
            msg = ch.get("message", {})
            log("[model] try=%d cwd=%s content=%r tools=%s" % (attempt, cwd, (msg.get("content") or "")[:120], [
                (t["function"]["name"], t["function"]["arguments"][:200]) for t in msg.get("tool_calls") or []]))
            guard_ok = attempt < RETRIES and turn_budget(body)
            rep = repeated_call(body, msg) if guard_ok else None
            if rep:
                log(f"[resample] repeated identical {rep} call")
                spend_guard(body)
                attempt_body = {**body, "messages": body["messages"] + [{"role": "user", "content":
                    f"You already called {rep} with exactly these arguments; its result is above. Do not repeat it. "
                    "Take the next step: to change a file call " + _T.edit_tool + " or write; otherwise give the final answer."}]}
                continue
            if guard_ok and ch.get("finish_reason") == "length" and any(
                    not valid_json(tc.get("function", {}).get("arguments")) for tc in msg.get("tool_calls") or []):
                log("[resample] reply cut off in the middle of a tool call")
                spend_guard(body)
                attempt_body = {**body, "temperature": 0.7, "messages": body["messages"] + [{"role": "user", "content":
                    "Your last reply was cut off in the middle of a tool call. Make the call again, shorter: change only the lines that must change."}]}
                continue
            if not guard_ok and missing_edit(body, msg):
                fb = engine_fallback(body, cwd)
                if fb:
                    msg = fb
                    data["choices"][0]["message"] = fb
                    data["choices"][0]["finish_reason"] = "tool_calls"
                    ch = data["choices"][0]
                    break
            if os.environ.get("NOEDIT_GUARD", "1") == "1" and guard_ok and missing_edit(body, msg):
                log("[resample] final answer without any edit")
                spend_guard(body)
                attempt_body = {**body, "messages": body["messages"] + [{"role": "user", "content":
                    "You have not changed the file yet. Call the read tool on the file if needed, then call " + _T.edit_tool + " to make the change. Do not answer until the file is edited."}]}
                continue
            if not ((REPAIR or ELINES) and msg.get("tool_calls")):
                break
            try:
                retry = process(msg, cwd, final=(attempt == RETRIES))
            except Exception as e:  # a malformed tool call must not turn into a bare 502
                log(f"[process] {type(e).__name__}: {e}; the call is passed through unchanged")
                retry = None
            if not retry:
                break
            log(f"[resample] {retry}")
            attempt_body = {**body, "temperature": 0.7, "messages": body["messages"] + [{"role": "user", "content": "Problem: " + retry + (". Call edit_lines again with corrected startLine, endLine and newText." if _T.edit_tool == "edit_lines" else ". Try again.")}]}
        if not want_stream:
            return self.reply(200, "application/json", json.dumps(data).encode())
        cid, created, model = data.get("id", "chatcmpl-x"), data.get("created", int(time.time())), data.get("model", "system")
        base = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model}
        out = [sse({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}]})]
        if msg.get("content"):
            out.append(sse({**base, "choices": [{"index": 0, "delta": {"content": msg["content"]}, "finish_reason": None}]}))
        for i, tc in enumerate(msg.get("tool_calls") or []):
            f = tc.get("function", {})
            out.append(sse({**base, "choices": [{"index": 0, "delta": {"tool_calls": [{
                "index": i, "id": tc.get("id") or f"call_{i}", "type": "function",
                "function": {"name": f.get("name"), "arguments": f.get("arguments", "{}")}}]}, "finish_reason": None}]}))
        fin = "tool_calls" if msg.get("tool_calls") else (ch.get("finish_reason") or "stop")
        out.append(sse({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": fin}]}))
        if want_usage and data.get("usage"):
            out.append(sse({**base, "choices": [], "usage": data["usage"]}))
        out.append(b"data: [DONE]\n\n")
        blob = b"".join(out)
        self.send_response(200); self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(blob))); self.end_headers(); self.wfile.write(blob)


def _terminate(signum, frame):
    kill_active()
    os._exit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _terminate)
    ThreadingHTTPServer(("127.0.0.1", 1977), H).serve_forever()
