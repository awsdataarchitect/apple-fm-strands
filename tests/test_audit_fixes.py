"""Tests for the fixes from the independent audits (code audit A1, fakery audit A2) and the blind held-out run.
Offline: a scripted stub stands in for `fm serve`; the REAL proxy handler runs in a thread, so these tests exercise
the wiring (what the client gets back), not only the helper functions. No live model is used.

Usage: PROXY=/path/to/proxy.py python3 -I test_audit_fixes.py     (default ../proxy.py)
Exit status 1 if anything fails. Run it against an older proxy copy to see which fixes it lacks."""
import atexit, http.client, importlib.util, io, json, os, shutil, stat, sys, tempfile, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SRC = os.environ.get("PROXY", str(__import__("pathlib").Path(__file__).resolve().parent.parent / "proxy.py"))
spec = importlib.util.spec_from_file_location("proxy_under_test", SRC)
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
P.log = lambda *a: None
ROOT = tempfile.mkdtemp(prefix="auditfix-")
atexit.register(shutil.rmtree, ROOT, True)
fails = []


def check(name, fn):
    try:
        ok = bool(fn() if callable(fn) else fn)
        msg = ""
    except Exception as e:
        ok, msg = False, f" (raised {type(e).__name__}: {str(e)[:160]})"
    print(("PASS " if ok else "FAIL ") + name + msg, flush=True)
    if not ok:
        fails.append(name)


# ------------------------------------------------------------------ scaffolding: scripted upstream + real proxy handler
class Stub:
    """Stands in for fm serve. script(kind, body) -> assistant message (dict or str); kind is judge | engine | agent."""

    def __init__(self, script):
        self.script, self.requests = script, []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                stub.requests.append(body)
                msg = stub.script(stub.kind_of(body), body)
                msg = {"role": "assistant", "content": msg} if isinstance(msg, str) else dict(msg)
                finish = msg.pop("_finish", "tool_calls" if msg.get("tool_calls") else "stop")
                data = json.dumps({"id": "x", "choices": [{"index": 0, "message": msg, "finish_reason": finish}], "usage": {}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def kind_of(body):
        s0 = (body.get("messages") or [{}])[0].get("content") or ""
        return "judge" if s0.startswith("You are a strict code reviewer") else "engine" if s0.startswith("You edit Python files") else "agent"

    def of(self, kind):
        return [r for r in self.requests if self.kind_of(r) == kind]

    def close(self):
        self.server.shutdown()


class Proxy:
    def __init__(self, upstream):
        P.UP = upstream
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), P.H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def post(self, body, host=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        c.putrequest("POST", "/v1/chat/completions", skip_host=bool(host))
        if host:
            c.putheader("Host", host)
        data = raw if raw is not None else json.dumps(body).encode()
        c.putheader("Content-Type", "application/json")
        c.putheader("Content-Length", str(len(data)))
        c.endheaders(data)
        r = c.getresponse()
        txt = r.read().decode()
        try:
            return r.status, json.loads(txt)
        except ValueError:
            return r.status, txt

    def get(self, path, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.putrequest("GET", path, skip_host=bool(host))
        if host:
            c.putheader("Host", host)
        c.endheaders()
        r = c.getresponse()
        return r.status, r.read().decode()

    def close(self):
        self.server.shutdown()


def project(files, name=None):
    d = os.path.realpath(tempfile.mkdtemp(prefix="proj-", dir=ROOT))
    for f, c in files.items():
        os.makedirs(os.path.dirname(os.path.join(d, f)), exist_ok=True)
        open(os.path.join(d, f), "w").write(c)
    return d


def tool(name, **props):
    return {"type": "function", "function": {"name": name, "description": f"{name} tool", "parameters": {
        "type": "object", "properties": {k: {"type": "string"} for k in props}, "required": list(props)}}}


OC_TOOLS = [tool("read", filePath=1), tool("write", filePath=1, content=1), tool("edit", filePath=1, oldString=1, newString=1), tool("bash", command=1)]
STRANDS_TOOLS = [tool("read", path=1), tool("write", path=1, content=1), tool("edit", path=1, old_str=1, new_str=1), tool("shell", command=1)]


def req(user, cwd, tools=None, history=None, system="You are a coding agent.", model="system", with_env=True):
    sysmsg = system + (f"\nWorking directory: {cwd}\n" if with_env else "")
    return {"model": model, "messages": [{"role": "system", "content": sysmsg}, {"role": "user", "content": user}] + (history or []),
            "tools": OC_TOOLS if tools is None else tools}


def call(name, args, cid="c1"):
    return {"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def only_call(resp):
    tcs = resp["choices"][0]["message"].get("tool_calls") or []
    return (tcs[0]["function"]["name"], json.loads(tcs[0]["function"]["arguments"])) if len(tcs) == 1 else (None, tcs)


BUGGY = "def add(a, b):\n    return a - b\n\nprint(add(2, 3))\n"
GOOD = "def add(a, b):\n    return a + b\n\nprint(add(2, 3))\n"
P.GUARD_USES.clear()

# ------------------------------------------------------------------ W: wiring tests through the real handler
# W1  model prefix: the Strands CLI 0.6.0 sends 'openai/system'
stub = Stub(lambda k, b: "ok")
px = Proxy(stub.url)
code, r = px.post({"model": "openai/system", "messages": [{"role": "user", "content": "hello"}]})
check("W1 model id 'openai/system' reaches the upstream as 'system'", lambda: code == 200 and stub.requests[0]["model"] == "system")

# W2  content arrays (Strands via LiteLLM) become text, and the rules name THIS client's edit tool
stub.requests.clear()
d = project({"calc.py": BUGGY})
body = req("Read calc.py", d, STRANDS_TOOLS)
body["messages"][0]["content"] = [{"type": "text", "text": "You are a Strands agent.\nWorking directory: " + d}]
body["messages"][1]["content"] = [{"type": "text", "text": "Read calc.py"}]
px.post(body)
sysmsg = stub.requests[0]["messages"][0]["content"]
check("W2a array system prompt reaches the model as text with the small-model rules", lambda: isinstance(sysmsg, str) and "SMALL-MODEL RULES" in sysmsg)
check("W2b a Strands client is told to call its own edit tool, not edit_lines", lambda: "call edit with" in sysmsg and "edit_lines" not in sysmsg)
body = req("Read calc.py " + "U" * 30000, d, STRANDS_TOOLS)
body["messages"][0]["content"] = "S" * 20000 + "\nWorking directory: " + d
stub.requests.clear()
px.post(body)
sysmsg = stub.requests[0]["messages"][0]["content"]
check("W2c an over-budget system prompt is cut to 6000 characters and still gets THIS client's rules", lambda: len(sysmsg) <= 6200 and "SMALL-MODEL RULES" in sysmsg and "edit_lines" not in sysmsg)

# W3  no-edit guard: a prompt that does not start with 'Edit' still gets the nudge
d = project({"calc.py": BUGGY})
stub.close(); stub = Stub(lambda k, b: "YES" if k == "judge" else "Done, the file is fixed."); px = Proxy(stub.url)
px.post(req("In calc.py, add() subtracts instead of adding. Fix it so it adds.", d))
ag = stub.of("agent")
check("W3 an answer without an edit is sent back with 'You have not changed the file yet'",
      lambda: len(ag) >= 2 and "You have not changed the file yet" in json.dumps(ag[1]["messages"][-1]))

# W3b a question is NOT nudged
stub.requests.clear()
px.post(req("What does the add function in calc.py do?", d))
check("W3b a question gets exactly one model call (no nudge, no fallback)", lambda: len(stub.of("agent")) == 1 and not stub.of("engine"))

# W3c the harness's injected reminder is not part of the request (Strands appends it AFTER the user text)
stub.requests.clear()
px.post(req("Which file has the entry point?\n\n<system-reminder>\n<environment>\nWorking directory: x\n</environment>\n"
            "<AGENTS.md>\nFix main.py so it runs. Add tests.\n</AGENTS.md>\n</system-reminder>", d))
check("W3c text inside <system-reminder> never makes a question an edit request", lambda: len(stub.of("agent")) == 1 and not stub.of("engine"))

# W4  fallback: the model never edits; the proxy asks the model (engine) and returns a write call with the MODEL's code
d = project({"calc.py": BUGGY})
verdicts = iter(["NO", "YES"] + ["YES"] * 20)
stub.close()
stub = Stub(lambda k, b: next(verdicts) if k == "judge" else ("```python\n" + GOOD + "```") if k == "engine" else "Done, it is fixed."); px = Proxy(stub.url)
code, r = px.post(req("In calc.py, add() subtracts instead of adding. Fix it so it adds.", d))
name, args = only_call(r)
check("W4a the fallback returns one write call carrying the engine's (model's) code", lambda: name == "write" and args.get("content") == GOOD and args.get("filePath", "").endswith("calc.py"))
check("W4b the proxy itself never touches the file; the client applies the call", lambda: open(os.path.join(d, "calc.py")).read() == BUGGY)
check("W4c the content came from the upstream model: the engine was asked", lambda: len(stub.of("engine")) >= 1 and r["choices"][0]["finish_reason"] == "tool_calls")

# W5  edit_lines is translated to a whole-file write; the judge decides
d = project({"calc.py": BUGGY})
el = {"filePath": os.path.join(d, "calc.py"), "startLine": 2, "endLine": 2, "newText": "    return a + b"}
stub.close()
stub = Stub(lambda k, b: "YES" if k == "judge" else call("edit_lines", el) if len(stub.of("agent")) == 1 else "done"); px = Proxy(stub.url)
code, r = px.post(req("Edit calc.py: add() has a bug, it must add the numbers.", d))
name, args = only_call(r)
check("W5a edit_lines becomes a write with the repaired file (judge YES)", lambda: name == "write" and args.get("content") == GOOD)
check("W5b the judge was really asked (wiring)", lambda: len(stub.of("judge")) >= 1)
d = project({"calc.py": BUGGY})
el = {"filePath": os.path.join(d, "calc.py"), "startLine": 2, "endLine": 2, "newText": "    return a * b"}
answers = iter(["NO", "YES"] + ["YES"] * 20)
stub.close()
stub = Stub(lambda k, b: next(answers) if k == "judge" else ("```python\n" + GOOD + "```") if k == "engine" else call("edit_lines", el) if len(stub.of("agent")) == 1 else "done"); px = Proxy(stub.url)
code, r = px.post(req("Edit calc.py: add() has a bug, it must add the numbers.", d))
name, args = only_call(r)
check("W5c a wrong edit (judge NO) is replaced by the engine's rewrite", lambda: name == "write" and args.get("content") == GOOD)

# W6  shell guard: a command that overwrites a source file is sent back
d = project({"v.py": "total = 1\nprint(total)\n"})
bad = call("bash", {"command": "echo '3' > v.py"})
good = call("bash", {"command": "python3 v.py"})
stub.close()
stub = Stub(lambda k, b: bad if len(stub.of("agent")) == 1 else good); px = Proxy(stub.url)
code, r = px.post(req("Edit v.py: rename total to result.", d))
ag = stub.of("agent")
check("W6a the model is told its shell command would overwrite v.py", lambda: len(ag) >= 2 and "would overwrite the source file v.py" in json.dumps(ag[1]["messages"][-1]))
check("W6b the harmless command is passed through", lambda: only_call(r)[0] == "bash" and "python3 v.py" in only_call(r)[1].get("command", ""))

# W7  duplicate-line veto happens BEFORE the judge is asked (wiring)
d = project({"greet.py": "def greet(name):\n    return 'hello ' + name\n\nprint(greet('bob'))\n"})
dupe = {"filePath": os.path.join(d, "greet.py"), "startLine": 2, "endLine": 4,
        "newText": "    return 'goodbye ' + name\n\nprint(greet('bob'))\nprint(greet('bob'))"}
goodg = "def greet(name):\n    return 'goodbye ' + name\n\nprint(greet('bob'))\n"
stub.close()
stub = Stub(lambda k, b: "YES" if k == "judge" else ("```python\n" + goodg + "```") if k == "engine" else call("edit_lines", dupe) if len(stub.of("agent")) == 1 else "done"); px = Proxy(stub.url)
code, r = px.post(req("Edit greet.py so the greeting says goodbye instead of hello.", d))
name, args = only_call(r)
check("W7 a duplicated line is vetoed (never accepted by a YES) and the engine's clean file wins", lambda: name == "write" and args.get("content") == goodg)

# W8  a reply cut off inside a tool call is resampled
d = project({"calc.py": BUGGY})
cut = {"role": "assistant", "content": "", "tool_calls": [{"id": "c9", "type": "function", "function": {"name": "write", "arguments": '{"filePath": "/x'}}], "_finish": "length"}
stub.close()
stub = Stub(lambda k, b: cut if len(stub.of("agent")) == 1 else "ok"); px = Proxy(stub.url)
code, r = px.post(req("Read calc.py and tell me what it does.", d))
ag = stub.of("agent")
check("W8 the truncated tool call is not passed on: the model is asked again, shorter", lambda: len(ag) >= 2 and "cut off" in json.dumps(ag[1]["messages"][-1]))

# W9  a dead upstream and a foreign Host header
px_dead = Proxy("http://127.0.0.1:9")
c1, t1 = px_dead.get("/health")
check("W9a GET with the upstream down answers 502 JSON instead of dropping the connection", lambda: c1 == 502 and "upstream unreachable" in t1)
c2, t2 = px_dead.get("/health", host="evil.example")
c3, t3 = px_dead.post({"messages": []}, host="evil.example:1977")
check("W9b a foreign Host header is refused (DNS rebinding)", lambda: c2 == 403 and c3 == 403)
c4, t4 = px_dead.get("/health", host="localhost:1977")
check("W9c localhost is still allowed", lambda: c4 == 502)
px_dead.close()
px = Proxy(stub.url)

# W10 Strands native edit that matches nothing: the engine rewrites, the client gets its own write argument name
d = project({"calc.py": BUGGY})
nomatch = call("edit", {"path": os.path.join(d, "calc.py"), "old_str": "return a * b", "new_str": "return a + b"})
answers = iter(["NO", "YES"] + ["YES"] * 20)
stub.close()
stub = Stub(lambda k, b: next(answers) if k == "judge" else ("```python\n" + GOOD + "```") if k == "engine" else nomatch if len(stub.of("agent")) == 1 else "done"); px = Proxy(stub.url)
code, r = px.post(req("Edit calc.py: add() has a bug, it must add the numbers.", d, STRANDS_TOOLS))
name, args = only_call(r)
check("W10 Strands: an edit that cannot apply becomes a verified write using the client's `path` argument",
      lambda: name == "write" and args.get("content") == GOOD and args.get("path", "").endswith("calc.py") and "filePath" not in args)

# W11 JSON numbers survive compaction; counts are still added
d = project({"x.py": "x = 1\n"})
payload = '{\n  "version": 3.10,\n  "price": 0.50,\n  "big": 1E5,\n  "regions": ["a", "b", "c", "d"],\n  "s": "keep  two  spaces"\n}'
hist = [call("read", {"filePath": "x.py"}, "t1"), {"role": "tool", "tool_call_id": "t1", "content": payload}]
stub.close(); stub = Stub(lambda k, b: "ok"); px = Proxy(stub.url)
px.post(req("List the regions.", d, history=hist))
tool_msg = next(m for m in stub.requests[0]["messages"] if m.get("role") == "tool")["content"]
check("W11a numbers keep their spelling (3.10, 0.50, 1E5) and string whitespace", lambda: '"version":3.10' in tool_msg and '"price":0.50' in tool_msg and '"big":1E5' in tool_msg and "keep  two  spaces" in tool_msg)
check("W11b the exact-count note is still added", lambda: "[exact counts:" in tool_msg and "4 items" in tool_msg)

# W12 two conversations with the same tools: the working folder is remembered per conversation
dA, dB = project({"foo.py": "a = 1\n"}), project({"foo.py": "b = 2\n"})
P.CWD_BY_CLIENT.clear()
stub.close(); stub = Stub(lambda k, b: call("read", {"filePath": "foo.py"}) if len(stub.requests) % 2 == 0 else "ok"); px = Proxy(stub.url)
px.post(req("Read foo.py please (A)", dA)); px.post(req("Read foo.py please (B)", dB))
hist = [call("read", {"filePath": "foo.py"}, "t1"), {"role": "tool", "tool_call_id": "t1", "content": "a = 1"}]
stub.script = lambda k, b: call("read", {"filePath": "foo.py"}, "t2")
code, r = px.post(req("Read foo.py please (A)", dA, history=hist, with_env=False))
name, args = only_call(r)
check("W12 the 2nd request of conversation A (no env line) resolves inside A's folder, not B's", lambda: name == "read" and args.get("filePath", "").startswith(dA))

# W13 two edit_lines on the same file in one reply: only the first is kept
d = project({"calc.py": BUGGY})
two = {"role": "assistant", "content": "", "tool_calls": [
    {"id": "e1", "type": "function", "function": {"name": "edit_lines", "arguments": json.dumps({"filePath": os.path.join(d, "calc.py"), "startLine": 2, "endLine": 2, "newText": "    return a + b"})}},
    {"id": "e2", "type": "function", "function": {"name": "edit_lines", "arguments": json.dumps({"filePath": os.path.join(d, "calc.py"), "startLine": 4, "endLine": 4, "newText": "print(add(1, 1))"})}}]}
stub.close(); stub = Stub(lambda k, b: "YES" if k == "judge" else two if len(stub.of("agent")) == 1 else "done"); px = Proxy(stub.url)
code, r = px.post(req("Edit calc.py: add() has a bug, it must add the numbers.", d))
check("W13 a second edit_lines on the same file in one reply is dropped (it would wipe the first)",
      lambda: len(r["choices"][0]["message"]["tool_calls"]) == 1 and json.loads(r["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]).get("content") == GOOD)

# W14 malformed requests are answered, not turned into a bare 502
stub.close(); stub = Stub(lambda k, b: "ok"); px = Proxy(stub.url)
code, r = px.post({"model": "system", "tools": [{}], "max_tokens": "abc", "messages": [{"role": "user", "content": "hi"}]})
check("W14a tools:[{}] and max_tokens:'abc' still get a normal answer", lambda: code == 200 and isinstance(stub.requests[-1]["max_tokens"], int))
code, r = px.post({"model": "system"})
check("W14b a request with no messages gets an upstream answer or a clean error, never a crash", lambda: code in (200, 400, 502) and (isinstance(r, dict)))
code, r = px.post(None, raw=b"[1, 2]")
check("W14c a non-object JSON body gets a JSON error", lambda: code == 502 and isinstance(r, dict) and "error" in r)
stub.close()
px.close()

# W15 an odd argument type inside a tool call does not become a bare 502
d = project({"calc.py": BUGGY})
odd = call("edit_lines", {"filePath": os.path.join(d, "calc.py"), "startLine": 1, "endLine": 1, "newText": ["a", "b"]})
stub = Stub(lambda k, b: odd if len(stub.of("agent")) == 1 else "ok"); px = Proxy(stub.url)
code, r = px.post(req("Edit calc.py: add() has a bug, it must add the numbers.", d))
check("W15 edit_lines with a list as newText is handled (200), not a 502", lambda: code == 200 and isinstance(r, dict) and "choices" in r)
c5, t5 = Proxy("http://127.0.0.1:9").get("@evil.example/x")
check("W9d a GET path that is not absolute ('@evil.example/x') is refused", lambda: c5 == 403)
stub.close()

# ------------------------------------------------------------------ U: unit tests
# U1 edit_lines indentation (code audit F02)
d = project({"add.py": "def add(a, b):\n    return a + b\n", "top.py": "print(1)\nprint(2)\n", "f.py": "def f():\n    return 1\n",
             "greet.py": "def greet(name):\n    return 'hello ' + name\n\nprint(greet('bob'))\n"})


def edl(name, s, e, text):
    return P.translate_edit_lines({"filePath": os.path.join(d, name), "startLine": s, "endLine": e, "newText": text}, d)


def run(src):
    buf = io.StringIO()
    old, sys.stdout = sys.stdout, buf
    try:
        exec(compile(src, "x", "exec"), {})
    finally:
        sys.stdout = old
    return buf.getvalue()


_, c, retry, fatal = edl("add.py", 3, 2, "print(add(2, 3))")
check("U1a top-level code appended after a function's last line stays top-level", lambda: c is not None and run(c) == "5\n")
_, c, retry, fatal = edl("top.py", 1, 2, "for i in range(2):\n    print(i)")
check("U1b a correctly indented block replacing two top-level lines is not flattened by the positional remap", lambda: c is not None and run(c) == "0\n1\n")
_, c, retry, fatal = edl("add.py", 2, 2, "return a + b\nprint(add(2, 3))")
check("U1c flat lines after a return come out one level back", lambda: c is not None and run(c) == "5\n")
_, c, retry, fatal = edl("f.py", 2, 2, "x = 41\nreturn x + 1")
check("U1d flat lines inside a function are indented into it", lambda: c is not None and c == "def f():\n    x = 41\n    return x + 1\n")
_, c, retry, fatal = edl("greet.py", 1, 4, "def greet(name):\n    return 'goodbye ' + name\n\nprint(greet('bob'))")
check("U1e a structured block that already starts at column 0 is left alone", lambda: c is not None and run(c) == "goodbye bob\n")

# U2 write(): label stripping only for source code (F08)
tsv = "1\tAlice\n2\tBob\n3\tCarol\n"
res = json.loads(P.repair_call("write", json.dumps({"filePath": os.path.join(d, "data.tsv"), "content": tsv}), d))
check("U2a a TSV whose first column is 1..N is written unchanged", lambda: res["content"] == tsv)
res = json.loads(P.repair_call("write", json.dumps({"filePath": os.path.join(d, "x.py"), "content": "1: a = 1\n2: print(a)\n"}), d))
check("U2b line labels copied from read are still stripped from a .py file", lambda: res["content"] == "a = 1\nprint(a)\n")

# U3 minify keeps numbers (F09)
check("U3 minify_json_text drops whitespace outside strings only", lambda: P.minify_json_text('{ "a" : 3.10, "b": "x  \\" y", "c": [1, 2] }') == '{"a":3.10,"b":"x  \\" y","c":[1,2]}')

# U4 copy_project (F13)
src = project({"main.py": "x = 1\n", ".env": "SECRET=1\n", "pkg/__init__.py": "", "pkg/mod.py": "V = 7\n", "__pycache__/x.pyc": "z", "big.bin": "x" * 300000})
outside = project({"secret.txt": "top secret"})
os.symlink(os.path.join(outside, "secret.txt"), os.path.join(src, "link.txt"))
dst = tempfile.mkdtemp(prefix="copy-", dir=ROOT)
P.copy_project(src, dst)
got = sorted(os.path.relpath(os.path.join(r_, f), dst) for r_, _, fs in os.walk(dst) for f in fs)
check("U4 copy keeps sub-packages, drops dotfiles, symlinks, caches and huge files", lambda: got == ["main.py", "pkg/__init__.py", "pkg/mod.py"])

# U5 duplicate rule (F14)
d2 = project({"p.py": "print('a')\n"})
check("U5a print() twice is not a duplicated-line slip", lambda: P.new_adjacent_duplicate(os.path.join(d2, "p.py"), "print('a')\nprint()\nprint()\n") is None)
check("U5b a real duplicate is still found", lambda: P.new_adjacent_duplicate(os.path.join(d2, "p.py"), "print('a')\nprint('a')\n") == "print('a')")
stub = Stub(lambda k, b: "YES"); Proxy(stub.url)
ok, out = P.judge_edit("Print the line three times.", os.path.join(d2, "p.py"), "print('a')\nprint('a')\nprint('a')\n")
check("U5c 'three times' in the request exempts the duplicate veto", lambda: ok is True)
ok, out = P.judge_edit("Print the line once more.", os.path.join(d2, "p.py"), "print('a')\nprint('a')\n")
check("U5d 'once more' exempts it too", lambda: ok is True)
stub.close()

# U6 judge verdict parsing and window (F15)
for answer, want in (("YES", True), ("Yes.", True), ("NO", False), ("yes, but it does NOT", False), ("**YES**", True), ("", False)):
    stub = Stub(lambda k, b, a=answer: a); Proxy(stub.url)
    ok, _ = P.judge_edit("Change the greeting.", os.path.join(d2, "p.py"), "print('b')\n")
    check(f"U6 judge answer {answer!r} -> {want}", lambda: ok is want)
    stub.close()
stub = Stub(lambda k, b: "YES"); Proxy(stub.url)
long_file = "\n".join(f"x{i} = {i}" for i in range(260)) + "\n# TAIL-MARKER\n"
P.judge_edit("Change something.", os.path.join(d2, "p.py"), long_file)
check("U6b the judge sees the end of a 2.8k-character file", lambda: "TAIL-MARKER" in stub.requests[-1]["messages"][1]["content"])
stub.close()

# U7 fallback stays inside the working folder (F17)
base = project({"outside.py": "x = 1\n", "proj/inside.py": "y = 1\n"})
cwd = os.path.join(base, "proj")
P._T.request, P._T.cwd = "Fix ../outside.py so it prints 2.", cwd
stub = Stub(lambda k, b: "YES"); Proxy(stub.url)
check("U7a a request naming ../outside.py is not written to by the fallback", lambda: P.engine_fallback({"messages": []}, cwd) is None and not stub.requests)
P._T.request = "Fix the bug in the script so it prints 2."
open(os.path.join(cwd, "inside.py"), "w").write("print(1)\n")
os.remove(os.path.join(base, "outside.py"))
verdicts = iter(["NO", "YES"] + ["YES"] * 5)
stub.close(); stub = Stub(lambda k, b: next(verdicts) if k == "judge" else "```python\nprint(2)\n```"); Proxy(stub.url)
fb = P.engine_fallback({"messages": []}, cwd)
check("U7b when the request names no file, the folder's only .py file is the target", lambda: fb is not None and json.loads(fb["tool_calls"][0]["function"]["arguments"])["filePath"].endswith("inside.py"))
stub.close()

# U8 running candidate code is robust and stoppable (F11, F12)
d3 = project({"main.py": "x = 1\n", "unreadable.py": "y = 2\n"})
os.chmod(os.path.join(d3, "unreadable.py"), 0)
out = P.run_candidate(os.path.join(d3, "main.py"), "print('ok')\n")
os.chmod(os.path.join(d3, "unreadable.py"), stat.S_IRUSR | stat.S_IWUSR)
check("U8a an unreadable sibling file does not break the run", lambda: out == "ok")
out = P.run_candidate(os.path.join(d3, "main.py"), "import sys\nsys.stdout.buffer.write(b'\\xff\\xfe ok')\n")
check("U8b non-UTF-8 output does not raise", lambda: isinstance(out, str) and "ok" in out)
rfd, wfd = os.pipe()
os.write(wfd, b"SECRET-FROM-OPERATOR-STDIN\n")
os.close(wfd)
saved_stdin = os.dup(0)
os.dup2(rfd, 0)
try:
    out = P.run_candidate(os.path.join(d3, "main.py"), "import sys\nprint(repr(sys.stdin.read()))\n")
finally:
    os.dup2(saved_stdin, 0)
    os.close(saved_stdin)
    os.close(rfd)
check("U8c the candidate cannot read the proxy operator's stdin", lambda: out == "''")
holder = {}
t = threading.Thread(target=lambda: holder.setdefault("out", P.run_candidate(os.path.join(d3, "main.py"), "while True: pass\n")))
t0 = time.time()
t.start()
for _ in range(60):
    if P._ACTIVE:
        break
    time.sleep(0.05)
had_active = bool(P._ACTIVE)
P.kill_active()
t.join(4)
check("U8d kill_active stops a runaway candidate at once instead of after the 5 s timeout", lambda: had_active and not t.is_alive() and time.time() - t0 < 4.5)

# U9 guard cap expires, conversation key, normalize_body
body = {"messages": [{"role": "user", "content": "same prompt"}]}
P._T.cwd = "/tmp/x"
P.GUARD_USES.clear()
for _ in range(4):
    P.spend_guard(body)
check("U9a the cap is used up after four resamples", lambda: P.turn_budget(body) is False)
P.GUARD_USES[P._guard_key(body)] = (4, time.time() - P.GUARD_TTL - 5)
check("U9b the same prompt asked again after the TTL starts a fresh budget", lambda: P.turn_budget(body) is True)
b1 = {"tools": OC_TOOLS, "messages": [{"role": "user", "content": "task A"}]}
b2 = {"tools": OC_TOOLS, "messages": [{"role": "user", "content": "task A"}, call("read", {}), {"role": "tool", "tool_call_id": "c1", "content": "x"}]}
b3 = {"tools": OC_TOOLS, "messages": [{"role": "user", "content": "task B"}]}
check("U9c a conversation keeps its key as the history grows, another conversation gets another", lambda: P.conversation_key(b1) == P.conversation_key(b2) != P.conversation_key(b3))
nb = P.normalize_body({"model": "litellm/openai/system", "messages": [None, {"role": "user", "content": [{"type": "text", "text": "a"}, {"type": "image_url", "image_url": "x"}, {"type": "text", "text": "b"}]}],
                       "tools": [{}, {"type": "function", "function": {}}, OC_TOOLS[0]]})
check("U9d normalize_body: model id, text parts only, only well-formed tools", lambda: nb["model"] == "system" and nb["messages"] == [{"role": "user", "content": "a\nb"}] and len(nb["tools"]) == 1)

# U10 intent detector: paraphrases from the held-out run and the audit
yes = ["In window.py, window(items, start, size) returns one item too few. Fix it so it returns exactly size items.",
       "hello.py currently prints 1 to 3; it should print 1 to 5.", "I need hello.py to print the numbers 1 to 5 instead of 1 to 3.",
       "Could you edit hello.py so it prints 1 to 5?", "The greeting in greet.py should say goodbye, not hello.",
       "In calc.py, add() subtracts. Please fix it.", "Why does add() in calc.py subtract? Fix it.", "Make calc.py's add() actually add.",
       "Please change greet.py to say goodbye", "Can you rename total to result in v.py", "app.py needs a y = 5 line and a final print(x + y).",
       "In shapes.py, make rect_area(w, h) return the area instead of printing it.",
       "Use the AWS list regions tool, then write the region_id into region.txt.",
       "Edit calc.py: add() has a bug, it must add the numbers.",
       "<system-reminder>\n<environment>\nDate: 2026-11-29\n</environment>\n</system-reminder>\n\nFix calc.py so add() adds."]
no = ["What does the add function in calc.py do?", "How do I add a line to app.py?", "Explain how main.py works.", "Is range(1, 4) inclusive?",
      "Use the AWS list regions tool and tell me the region_id for Asia Pacific (Tokyo).", "Read the file note.txt and tell me exactly what it says.",
      "Describe the fix that was applied.", "Which file has the entry point?", "What should add() return?", "Show me calc.py.",
      "Read note.txt.\n\n<system-reminder>\n<AGENTS.md>\nAlways fix lint errors. Add tests.\n</AGENTS.md>\n</system-reminder>", "",
      "Make a todo list for the week.", "Add up 2 and 3.", "Create a plan for my trip to Lisbon.", "Write me a short poem."]
reminder_q = ("Which file has the entry point?\n\n<system-reminder>\n<AGENTS.md>\nRun the tests and make sure they pass before you finish.\n</AGENTS.md>\n</system-reminder>")
check("U10c a question followed by a harness reminder that contains 'and make sure' is still a question (this one fails on the pre-audit proxy)", lambda: not P.wants_edit(reminder_q))
check("U10a edit requests are recognised (%d paraphrases)" % len(yes), lambda: [t for t in yes if not P.wants_edit(t)] == [])
check("U10b questions and look-ups are not (%d)" % len(no), lambda: [t for t in no if P.wants_edit(t)] == [])

# U11 REQUIRE_SANDBOX=1 without a sandbox: nothing is run, nothing is verified, and the judge says so
saved = (P.sandbox_available, os.environ.get("REQUIRE_SANDBOX"))
P.sandbox_available = lambda: False
os.environ["REQUIRE_SANDBOX"] = "1"
try:
    refused = P.run_candidate(os.path.join(d3, "main.py"), "print('x')\n")
    judged = P.judge_edit("Change something.", os.path.join(d3, "main.py"), "print('x')\n")
finally:
    P.sandbox_available = saved[0]
    os.environ.pop("REQUIRE_SANDBOX", None) if saved[1] is None else os.environ.__setitem__("REQUIRE_SANDBOX", saved[1])
check("U11 with REQUIRE_SANDBOX=1 and no sandbox the code is NOT run (None) and the judge skips instead of guessing", lambda: refused is None and judged == (True, None))

# U12 the engine does not accept a rewrite that lost a fifth of the file, and its reply budget scales with the file
big = "\n".join(f"v{i} = {i}" for i in range(20)) + "\nprint(v0)\n"
want = big.replace("v0 = 0", "v0 = 1")
d4 = project({"big.py": big})
replies = iter(["```python\n" + "\n".join(big.splitlines()[:13]) + "\n```", "```python\n" + want + "```"])
stub = Stub(lambda k, b: "YES" if k == "judge" else next(replies)); Proxy(stub.url)
fixed = P.edit_engine("Change v0 to 1.", os.path.join(d4, "big.py"), want)   # the agent's own version is a real change and the judge says YES
check("U12a (control) a changed candidate the judge accepts is returned as is", lambda: fixed == want and not stub.of("engine"))
stub.close()
answers = iter(["NO", "YES", "YES", "YES"])
replies = iter(["```python\n" + "\n".join(big.splitlines()[:13]) + "\n```", "```python\n" + want + "```"])
stub = Stub(lambda k, b: next(answers) if k == "judge" else next(replies)); Proxy(stub.url)
fixed = P.edit_engine("Change v0 to 1.", os.path.join(d4, "big.py"), big)
check("U12b a rewrite that dropped 7 of 21 lines is refused and asked again", lambda: fixed == want)
stub.close()
bigger = "\n".join(f"value_{i} = {i} * 3" for i in range(190)) + "\nprint(value_0)\n"        # about 3,000 characters
d5 = project({"bigger.py": bigger})
stub = Stub(lambda k, b: "NO" if k == "judge" and len(stub.of("judge")) == 1 else "YES" if k == "judge" else "```python\n" + bigger + "```"); Proxy(stub.url)
P.edit_engine("Change value_0 to 1.", os.path.join(d5, "bigger.py"), bigger.replace("value_0 = 0", "value_0 = 9"))
check("U12c the rewrite reply budget grows with the file (len/2 + 300 tokens up to 1800, not a fixed 700)", lambda: stub.of("engine") and stub.of("engine")[0]["max_tokens"] == min(1800, len(bigger) // 2 + 300) > 700)
stub.close()

# U13 the rejection text names the client's own edit tool
P._T.shell = "bash"
P._T.edit_tool = "edit_lines"
a = json.loads(P.rejection("nope")[1])["command"]
P._T.edit_tool = "edit"
b = json.loads(P.rejection("nope")[1])["command"]
check("U13 an edit_lines client is not told to use oldString, an edit client is", lambda: "edit_lines" in a and "oldString" not in a and "oldString" in b and "edit_lines" not in b)

# U14 a very long history is trimmed under the budget (the old loop gave up after 200 rounds)
hist = []
for i in range(350):
    hist += [{"role": "user", "content": f"question {i} " + "x" * 40}, {"role": "assistant", "content": f"answer {i} " + "y" * 40}]
longbody = {"messages": [{"role": "system", "content": "sys"}] + hist + [{"role": "user", "content": "the last question"}], "tools": []}
P._T.edit_tool = "edit_lines"
out = P.compact(longbody)
check("U14 a 700-message history is trimmed to the budget", lambda: len(json.dumps(out)) <= 22000 and out["messages"][-1]["content"] == "the last question")

# W16 a working folder whose name contains spaces
dsp = project({"my dir/foo.py": "a = 1\n"})
dsp = os.path.join(dsp, "my dir")
stub = Stub(lambda k, b: call("read", {"filePath": "foo.py"})); px = Proxy(stub.url)
code, r = px.post(req("Read foo.py please", dsp))
name, args = only_call(r)
check("W16 a working folder with a space in its name is read whole (resolves foo.py inside it)", lambda: name == "read" and args.get("filePath") == os.path.join(dsp, "foo.py"))
stub.close()

# W17 tool pruning: with 60 large MCP tools the coding tools stay and the relevant MCP tool comes along
mcp = [{"type": "function", "function": {"name": f"srv_tool_{i}", "description": "does thing %d. " % i + "x" * 400, "parameters": {"type": "object", "properties": {"q": {"type": "string"}}}}} for i in range(60)]
mcp.append({"type": "function", "function": {"name": "memory_recall", "description": "Retrieve facts from saved memory. " + "y" * 400, "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}})
stub = Stub(lambda k, b: "ok"); px = Proxy(stub.url)
px.post(req("Look in my saved memory for my project codename.", dsp, tools=STRANDS_TOOLS + mcp))
names_up = [t["function"]["name"] for t in stub.requests[-1]["tools"]]
check("W17a the coding tools (shell, read, write, edit) survive pruning", lambda: {"shell", "read", "write", "edit"} <= set(names_up))
check("W17b the relevant MCP tool (memory_recall) is among the at most 3 extras", lambda: "memory_recall" in names_up and len(names_up) <= 4 + 3)
stub.close()

# W18 $ref / $defs are inlined before the request reaches fm serve
todo = {"type": "function", "function": {"name": "todo_write", "description": "todos", "parameters": {
    "type": "object", "properties": {"todos": {"type": "array", "items": {"$ref": "#/$defs/TodoItem"}}},
    "$defs": {"TodoItem": {"type": "object", "properties": {"content": {"type": "string"}, "status": {"type": "string"}}}}}}}
stub = Stub(lambda k, b: "ok"); px = Proxy(stub.url)
px.post(req("Make a todo list", dsp, tools=STRANDS_TOOLS + [todo]))
check("W18a 'Make a todo list' in a folder with one .py file triggers no nudge and no rewrite", lambda: len(stub.requests) == 1)
sent = json.dumps(stub.requests[-1]["tools"])
check("W18 no $ref or $defs reaches the upstream and the definition is inlined", lambda: "$ref" not in sent and "$defs" not in sent and '"content"' in sent)
stub.close()

# W19 Strands: two edit calls on one file are merged, verified once, and written as ONE call (the second becomes a no-op)
d = project({"v.py": "total = 1\ntotal = total + 2\nprint(total)\n"})
vf = os.path.join(d, "v.py")
two = {"role": "assistant", "content": "", "tool_calls": [
    {"id": "a", "type": "function", "function": {"name": "edit", "arguments": json.dumps({"path": vf, "old_str": "total = 1", "new_str": "result = 1"})}},
    {"id": "b", "type": "function", "function": {"name": "edit", "arguments": json.dumps({"path": vf, "old_str": "total = total + 2\nprint(total)", "new_str": "result = result + 2\nprint(result)"})}}]}
stub = Stub(lambda k, b: "YES" if k == "judge" else two if len(stub.of("agent")) == 1 else "done"); px = Proxy(stub.url)
code, r = px.post(req("Edit v.py: rename the variable total to result everywhere.", d, STRANDS_TOOLS))
tcs = r["choices"][0]["message"]["tool_calls"]
check("W19 two edits on one file become one verified write plus a no-op", lambda: len(tcs) == 2 and tcs[0]["function"]["name"] == "write"
      and json.loads(tcs[0]["function"]["arguments"])["content"] == "result = 1\nresult = result + 2\nprint(result)\n" and tcs[1]["function"]["name"] == "shell")
stub.close()

# W20 an edit that changes nothing is not accepted just because the judge likes the output
d = project({"calc.py": BUGGY})
same = {"filePath": os.path.join(d, "calc.py"), "startLine": 2, "endLine": 2, "newText": "    return a - b"}
stub = Stub(lambda k, b: "YES" if k == "judge" else ("```python\n" + GOOD + "```") if k == "engine" else call("edit_lines", same) if len(stub.of("agent")) == 1 else "done"); px = Proxy(stub.url)
code, r = px.post(req("Edit calc.py: add() has a bug, it must add the numbers.", d))
name, args = only_call(r)
check("W20 an edit_lines call that leaves the file as it was is replaced by the engine's change (judge said YES)", lambda: name == "write" and args.get("content") == GOOD and len(stub.of("engine")) >= 1)
stub.close()

# U16 a rewrite identical to the original is sent back
d = project({"calc.py": BUGGY})
replies = iter(["```python\n" + BUGGY + "```", "```python\n" + GOOD + "```"])
stub = Stub(lambda k, b: "YES" if k == "judge" else next(replies)); Proxy(stub.url)
fixed = P.edit_engine("Edit calc.py: add() has a bug, it must add the numbers.", os.path.join(d, "calc.py"), BUGGY)
check("U16 an engine rewrite identical to the original is not accepted; the next one is", lambda: fixed == GOOD and len(stub.of("engine")) == 2)
stub.close()

# U7e a request that names a non-Python file is not redirected to the folder's only .py file
base3 = project({"app.py": "print(1)\n", "notes.txt": "1 2 3\n"})
P._T.cwd = base3
P._T.request = "Fix the bug in how notes.txt is parsed."
stub = Stub(lambda k, b: "YES"); Proxy(stub.url)
check("U7e the only-.py-file rule does not apply when the request names another file", lambda: P.engine_fallback({"messages": []}, base3) is None and not stub.requests)
stub.close()

# U7c a file the request says to leave alone is context, not the target
base2 = project({"shop.py": "print(1)\n", "pricing.py": "X = 1\n"})
P._T.cwd = base2
P._T.request = "In shop.py, final_price passes its arguments in the wrong order; follow the order defined in pricing.py, and leave pricing.py unchanged."
verdicts = iter(["NO", "YES"] + ["YES"] * 5)
stub = Stub(lambda k, b: next(verdicts) if k == "judge" else "```python\nprint(2)\n```"); Proxy(stub.url)
fb = P.engine_fallback({"messages": []}, base2)
check("U7c with 'leave pricing.py unchanged' the fallback targets shop.py", lambda: fb is not None and json.loads(fb["tool_calls"][0]["function"]["arguments"])["filePath"].endswith("shop.py"))
P._T.request = "Change shop.py and pricing.py so both print 2."
check("U7d two named targets: the fallback does not guess", lambda: P.engine_fallback({"messages": []}, base2) is None)
stub.close()

# U15 schemas that cannot be inlined safely, and credentials in the log
cyc = {"type": "object", "properties": {"a": {"$ref": "#"}, "b": {"$ref": "#/properties/a"}}}
check("U15a self references ('#', '#/properties/a') become plain objects", lambda: "$ref" not in json.dumps(P.inline_refs(cyc)))
defs = {f"D{i}": {"type": "object", "properties": {f"p{j}": {"$ref": f"#/$defs/D{i + 1}"} for j in range(8)}} for i in range(8)}
defs["D8"] = {"type": "string"}
blow = {"type": "object", "properties": {"x": {"$ref": "#/$defs/D0"}}, "$defs": defs}
check("U15b a schema that would expand to megabytes is cut off (under 400 KB)", lambda: len(json.dumps(P.inline_refs(blow))) < 400_000)
deep = cur = {"type": "object"}
for _ in range(3000):
    cur["properties"] = {"n": {"type": "object"}}
    cur = cur["properties"]["n"]
check("U15c a 3000-level schema does not raise RecursionError", lambda: isinstance(P.inline_refs(deep), dict))
check("U15d bearer tokens and keys are redacted from log lines", lambda: "abcdefgh12345678" not in P.redact('{"Authorization": "Bearer abcdefgh12345678"} api_key=abcdefgh12345678') and "***" in P.redact("token: abcdefgh12345678"))

print()
if fails:
    print(f"{len(fails)} FAILED:", "; ".join(fails))
    sys.exit(1)
print("ALL PASS")
