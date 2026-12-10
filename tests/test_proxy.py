import importlib.util, json, os, sys, tempfile

spec = importlib.util.spec_from_file_location("proxy", __import__("os").environ.get("PROXY", str(__import__("pathlib").Path(__file__).resolve().parent.parent / "proxy.py")))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

fails = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails.append(name)

# strip_line_numbers
check("strips consecutive prefixes", P.strip_line_numbers("1: a\n2: b\n3: c") == "a\nb\nc")
check("strips from non-1 start", P.strip_line_numbers("7: x\n8: y") == "x\ny")
check("keeps non-consecutive", P.strip_line_numbers("1: a\n3: c") == "1: a\n3: c")
check("keeps normal code", P.strip_line_numbers("print(1)\nprint(2)") == "print(1)\nprint(2)")
check("keeps dict-like lines", P.strip_line_numbers('{\n1: "a",\n}') == '{\n1: "a",\n}')
check("keeps mixed", P.strip_line_numbers("1: a\nplain") == "1: a\nplain")

# find_exact
T = "def f():\n    print(1)\n    print(2)\n    print(3)\n"
check("exact", P.find_exact(T, "    print(2)") == "    print(2)")
check("indent differs", P.find_exact(T, "print(2)") == "print(2)")  # substring exact
check("ws-insensitive multiline", P.find_exact(T, "print(2)\n  print(3)") == "    print(2)\n    print(3)")
check("absent -> None", P.find_exact(T, "print(99)") is None)
check("ambiguous -> None", P.find_exact("x = 1\nx = 1\n", " x  =  1") is None)

# repair_call edit end to end on a real file
d = tempfile.mkdtemp(prefix="fmproxy-test-")
fp = os.path.join(d, "hello.py")
open(fp, "w").write("print(1)\nprint(2)\nprint(3)\n")
r = json.loads(P.repair_call("edit", json.dumps({"filePath": "hello.py", "oldString": "3: print(3)", "newString": "3: print(3)\n4: print(4)"}), d))
check("edit prefixes stripped", r["oldString"] == "print(3)" and r["newString"] == "print(3)\nprint(4)")
r = json.loads(P.repair_call("edit", json.dumps({"filePath": fp, "oldString": "  print(2)", "newString": "  print(20)"}), d))
check("wrong indent fixed and newString reindented", r["oldString"] == "print(2)" and r["newString"] == "print(20)")
open(fp, "w").write("if x:\n    a = 1\n    b = 2\n")
r = json.loads(P.repair_call("edit", json.dumps({"filePath": fp, "oldString": "a = 1\nb = 2", "newString": "a = 1\nb = 3"}), d))
check("multiline fixed to real indentation", r["oldString"] == "a = 1\n    b = 2" or r["oldString"] == "    a = 1\n    b = 2")
r = json.loads(P.repair_call("edit", json.dumps({"filePath": fp, "oldString": "zzz", "newString": "q"}), d))
check("no match left alone", r["oldString"] == "zzz")
r = json.loads(P.repair_call("write", json.dumps({"filePath": fp, "content": "1: print(1)\n2: print(2)"}), d))
check("write prefixes stripped", r["content"] == "print(1)\nprint(2)")

# prefix mode: polluted newString (the real corruption seen live)
open(fp, "w").write("for i in range(1, 4):\n    print(i)\n")
r = json.loads(P.repair_call("edit", json.dumps({"filePath": fp, "oldString": "1: for i in range(1, 4):\n2:     print(i)",
    "newString": "1 to 5: for i in range(1, 6):\n2:     print(i)"}), d))
check("prefix-mode newString cleaned", r["newString"] == "for i in range(1, 6):\n    print(i)" and P._T.reject is None)

# path repair
sub = os.path.join(d, "proj"); os.makedirs(sub); open(os.path.join(sub, "greet.py"), "w").write("x = 1\n")
r = json.loads(P.repair_call("read", json.dumps({"filePath": "/nonexistent/greet.py"}), sub))
check("mangled path fixed by unique basename", r["filePath"] == os.path.join(sub, "greet.py"))
anc = os.path.dirname(sub)
r = json.loads(P.repair_call("write", json.dumps({"filePath": os.path.join(anc, "new.py"), "content": "y = 2\n"}), sub))
check("write to ancestor dir redirected into cwd", r["filePath"] == os.path.join(sub, "new.py"))
r = json.loads(P.repair_call("read", json.dumps({"filePath": "ok.py"}), sub))
check("nonexistent unique-less path left alone", r["filePath"].endswith("ok.py"))

# syntax guard
open(fp, "w").write("def f():\n    return 1\n")
P.repair_call("edit", json.dumps({"filePath": fp, "oldString": "return 1", "newString": "return (1"}), d)
check("edit that breaks python is rejected", P._T.reject is not None)
P.repair_call("edit", json.dumps({"filePath": fp, "oldString": "return 1", "newString": "return 2"}), d)
check("valid edit not rejected", P._T.reject is None)
P.repair_call("write", json.dumps({"filePath": fp, "content": "def ("}), d)
check("write of invalid python rejected", P._T.reject is not None)
m = {"tool_calls": [{"function": {"name": "edit", "arguments": json.dumps({"filePath": fp, "oldString": "return 1", "newString": "return (1"})}}]}
P.repair_message(m, d)
check("rejected call swapped for bash message", m["tool_calls"][0]["function"]["name"] == "bash" and "EDIT REJECTED" in m["tool_calls"][0]["function"]["arguments"])

# ---- edit_lines ----
def tl(content, **a):
    open(fp, "w").write(content)
    return P.translate_edit_lines({"filePath": fp, **a}, d)

p_, c_, retry, fatal = tl("a = 1\nb = 2\nc = 3\n", startLine=2, endLine=2, newText="b = 20")
check("replace one line", c_ == "a = 1\nb = 20\nc = 3\n" and not retry and not fatal)
p_, c_, retry, fatal = tl("a = 1\nb = 2\n", startLine=3, endLine=2, newText="c = 3")
check("insert at end (start=n+1,end=n)", c_ == "a = 1\nb = 2\nc = 3\n")
p_, c_, retry, fatal = tl("a = 1\nb = 2\nc = 3\n", startLine=2, endLine=1, newText="x = 0")
check("insert after line 1", c_ == "a = 1\nx = 0\nb = 2\nc = 3\n")
p_, c_, retry, fatal = tl("a = 1\nb = 2\nc = 3\n", startLine=2, endLine=2, newText="")
check("delete a line", c_ == "a = 1\nc = 3\n")
p_, c_, retry, fatal = tl("a = 1\n", startLine=5, endLine=9, newText="z")
check("invalid range is fatal", fatal is not None and c_ is None)
p_, c_, retry, fatal = tl("def f():\n    return 1\n", startLine=2, endLine=2, newText="return 2")
check("indent restored for dropped indentation", c_ == "def f():\n    return 2\n")
p_, c_, retry, fatal = tl("def f():\n    x = 1\n", startLine=3, endLine=2, newText="y = 2")
check("insert indentation taken from previous line", c_ == "def f():\n    x = 1\n    y = 2\n")
p_, c_, retry, fatal = tl("def f():\n    x = 1\n", startLine=2, endLine=1, newText="y = 2")
check("insert after block-opening colon is indented", c_ == "def f():\n    y = 2\n    x = 1\n")
p_, c_, retry, fatal = tl("a = 1\nb = 2\n", startLine=1, endLine=2, newText="1: a = 10\n2: b = 20")
check("line labels stripped from newText", c_ == "a = 10\nb = 20\n")
p_, c_, retry, fatal = tl("def f():\n    return 1\n", startLine=2, endLine=2, newText="    return (1")
check("syntax break -> retry message, file untouched", retry is not None and "unchanged" in retry and open(fp).read() == "def f():\n    return 1\n")
# process(): translation + EL_MAP + final fallback
open(fp, "w").write("x = 1\ny = 2\n")
m = {"tool_calls": [{"id": "abc", "function": {"name": "edit_lines", "arguments": json.dumps({"filePath": fp, "startLine": 2, "endLine": 2, "newText": "y = 3"})}}]}
check("process returns None on success", P.process(m, d, final=False) is None)
tc = m["tool_calls"][0]
check("process turns into write with full content", tc["function"]["name"] == "write" and json.loads(tc["function"]["arguments"])["content"] == "x = 1\ny = 3\n")
check("process records EL_MAP", tc["id"] == "el_abc" and tc["id"] in P.EL_MAP)
msgs = [{"role": "assistant", "tool_calls": [{"id": "el_abc", "function": {"name": "write", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "el_abc", "content": "Wrote file successfully."}]
open(fp, "w").write("x = 1\ny = 3\n")
P.rewrite_history(msgs, d)
check("history shows edit_lines + updated numbered file", msgs[0]["tool_calls"][0]["function"]["name"] == "edit_lines" and "2: y = 3" in msgs[1]["content"])
bad = {"tool_calls": [{"id": "z", "function": {"name": "edit_lines", "arguments": json.dumps({"filePath": fp, "startLine": 1, "endLine": 1, "newText": "x = ("})}}]}
check("syntax error -> resample requested", P.process(bad, d, final=False) is not None)
check("syntax error on final try -> bash rejection", P.process(bad, d, final=True) is None and bad["tool_calls"][0]["function"]["name"] == "bash")

# ---- tool pruning for real sessions with many MCP tools ----
def mk(n): return {"type": "function", "function": {"name": n, "description": "d " * 40, "parameters": {"type": "object", "properties": {"a": {"type": "string", "description": "x " * 30}}, "required": ["a"]}}}
names = ["bash", "read", "write", "edit", "glob", "grep", "webfetch", "task", "todowrite", "skill"] + [f"mcp_tool_{i}" for i in range(80)]
body = {"messages": [{"role": "system", "content": "sys Working directory: /x"}, {"role": "user", "content": "hi"}], "tools": [mk(n) for n in names]}
out = P.compact(body, "/x")
got = [t["function"]["name"] for t in out["tools"]]
check("many MCP tools pruned to coding tools", "edit_lines" in got and "bash" in got and not any(n.startswith("mcp_tool_") for n in got))
check("pruned request fits the on-device budget", P.size(out) < 17000)
small = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], "tools": [mk("bash"), mk("read"), mk("mcp_x")]}
out2 = P.compact(small, "/x")
check("small tool set is left alone", "mcp_x" in [t["function"]["name"] for t in out2["tools"]])

print("\nFAILED:" if fails else "\nALL PASS", fails or "")
sys.exit(1 if fails else 0)
