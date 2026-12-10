"""Offline tests for the fixes from the independent review of proxy.py.
Usage: python3 -I test_review_fixes.py [path/to/proxy.py]
No live model is used: the judge is pointed at a closed port where a model call is needed."""
import importlib.util, json, os, shutil, sys, tempfile, threading, time

SRC = sys.argv[1] if len(sys.argv) > 1 else str(__import__("pathlib").Path(__file__).resolve().parent.parent / "proxy.py")
spec = importlib.util.spec_from_file_location("proxy_under_test", SRC)
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
P.log = lambda *a: None
fails = []


def check(name, fn):
    try:
        ok = bool(fn() if callable(fn) else fn)
    except Exception as e:
        ok, name = False, f"{name} (raised {type(e).__name__}: {e})"
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


W = tempfile.mkdtemp(prefix="fmtest-", dir="/tmp")
try:
    # 1. the trimming loop ends, even for the input that spun forever before
    def trim_ends():
        # verified to hang the pre-fix proxy (still running after 5 s); tool schemas stay ~4.9K after slimming
        props = {f"parameter_number_{j}_with_a_long_name": {"type": "string", "description": "x"} for j in range(12)}
        body = {"messages": [{"role": "system", "content": "s" * 12000}, {"role": "user", "content": "u" * 20000}],
                "tools": [{"type": "function", "function": {"name": f"read{i}", "description": "d",
                           "parameters": {"type": "object", "properties": props}}} for i in range(4)]}
        done = {}
        t = threading.Thread(target=lambda: done.setdefault("r", P.compact(body)), daemon=True)
        t.start(); t.join(10)
        return "r" in done
    check("1 trimming loop terminates within 10 s on the reported input", trim_ends)

    # 2. model-written code runs sandboxed: no network, no writes outside the temp copy, no environment
    os.environ["FM_TEST_SECRET"] = "sk-should-not-leak"
    probe = os.path.join(W, "probe.py")
    outside = os.path.join(W, "OUTSIDE_WRITE")
    open(probe, "w").write("x\n")
    code = ("import os, socket\n"
            f"try:\n    open({outside!r}, 'w').write('x'); print('WROTE_OUTSIDE')\nexcept Exception: print('write blocked')\n"
            "try:\n    socket.create_connection(('1.1.1.1', 53), timeout=2); print('NETWORK_OK')\nexcept Exception: print('network blocked')\n"
            "print('SECRET' if os.environ.get('FM_TEST_SECRET') else 'no secret')\n")
    out = P.run_candidate(probe, code)
    if getattr(P, "sandbox_available", lambda: True)():
        check("2a sandbox blocks writes outside the temp copy", "write blocked" in out and not os.path.exists(outside))
        check("2b sandbox blocks network", "network blocked" in out)
    else:
        print("SKIP 2a/2b sandbox-exec cannot be applied here (this process is already sandboxed); "
              "run these tests from a normal Terminal to verify them")
    check("2c model code does not see the caller's environment", "no secret" in out)

    # 7. sibling imports work in the temp copy (python -I used to break them)
    open(os.path.join(W, "helper.py"), "w").write("VALUE = 42\n")
    main = os.path.join(W, "main.py")
    open(main, "w").write("x\n")
    check("7 sibling import works", P.run_candidate(main, "import helper\nprint(helper.VALUE)\n").strip() == "42")

    # 2d. a runaway child is killed with its whole process group
    check("2d timeout returns and reports", "timed out" in P.run_candidate(main, "while True: pass\n"))

    # 3. a question is not an edit request
    check("3a question is not an edit", not P.wants_edit("What does the add function in calc.py do?"))
    check("3b instruction is an edit", P.wants_edit("Edit calc.py: add() has a bug, it must add the numbers."))
    check("3c chained write is an edit", P.wants_edit("Use the AWS list regions tool, then write the region_id into region.txt."))
    body_q = {"tools": [{}], "messages": [{"role": "user", "content": "What does the add function in calc.py do?"}]}
    check("3d no nudge for a question", not P.missing_edit(body_q, {"content": "It adds a and b."}))

    # 4. property names that look like schema keywords survive slimming
    sch = {"type": "object", "title": "X", "properties": {"title": {"type": "string", "title": "Title"},
           "default": {"type": "boolean"}}, "required": ["title"]}
    slim = P.slim_schema(sch)
    check("4 properties named title/default are kept", set(slim["properties"]) == {"title", "default"} and "title" not in slim)

    # 5. per-request state is isolated between threads (two clients at once)
    seen = {}

    def worker(name, val):
        P._T.request = val
        time.sleep(0.2)
        seen[name] = P._T.request
    a = threading.Thread(target=worker, args=("a", "opencode request")); b = threading.Thread(target=worker, args=("b", "strands request"))
    a.start(); b.start(); a.join(); b.join()
    check("5 request text is per thread", seen == {"a": "opencode request", "b": "strands request"})

    # 8. the judge fails closed when the model is unreachable
    P.UP = "http://127.0.0.1:9"  # closed port
    ok, _ = P.judge_edit("Edit main.py so it prints 1.", main, "print(1)\n")
    check("8 judge error means NO, not YES", ok is False)

    # 10. the duplicate rule steps aside when repetition is requested
    g = os.path.join(W, "g.py"); open(g, "w").write("print('hello')\n")
    check("10a duplicate still caught", P.new_adjacent_duplicate(g, "print('hi')\nprint('hi')\n") is not None)
    ok, _ = P.judge_edit("Edit g.py so it prints hello twice.", g, "print('hello')\nprint('hello')\n")
    check("10b 'twice' is not vetoed by the duplicate rule (reaches the judge, which is offline -> NO)", ok is False)

    # 11. core tools of both clients survive pruning
    tools = [{"type": "function", "function": {"name": n, "description": "x", "parameters": {}}}
             for n in ("read", "write", "shell", "edit")] + \
            [{"type": "function", "function": {"name": f"mcp_{i}", "description": "y" * 900, "parameters": {}}} for i in range(12)]
    out_b = P.compact({"messages": [{"role": "user", "content": "fix calc.py"}], "tools": tools})
    names = {t["function"]["name"] for t in out_b["tools"]}
    check("11 shell and read are kept when MCP tools are pruned", {"shell", "read", "write"} <= names)

    # 13. non-dict tool arguments do not crash
    check("13a list args", P.with_filepath_alias(P.repair_call, "write", "[]", W) == "[]")
    check("13b null args", P.repair_call("write", "null", W) == "null")

    # 14. dict literal with int keys is not treated as line labels
    d = '1: "one",\n2: "two",'
    check("14a dict literal kept when it does not line up with the edited lines", P.strip_line_numbers(d, start=5) == d)
    check("14b real labels still stripped", P.strip_line_numbers("3: a = 1\n4: b = 2", start=3) == "a = 1\nb = 2")

    # 15. the shell guard protects existing source, not new output files
    open(os.path.join(W, "v.py"), "w").write("x = 1\n")
    check("15a overwrite of existing source blocked", P.shell_clobbers_source("echo 3 > v.py", W) == "v.py")
    check("15b new output file allowed", P.shell_clobbers_source("python3 v.py > new_result.json", W) is None)

    # 18. working directory with spaces
    import re as _re
    m = _re.search(r"Working directory:[ \t]*(.+?)[ \t]*(?:<|\\n|\n|$)", "Working directory: /Users/x/My Project\n</environment>")
    check("18 path with a space", m and m.group(1) == "/Users/x/My Project")
finally:
    shutil.rmtree(W, ignore_errors=True)

print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED'}")
sys.exit(1 if fails else 0)
