"""Capability checks per Strands harness, several trials each. Every verdict is taken from files and logs on disk, never
from what the agent says it did:

  read          read a file whose content is a random token; the answer must contain it
  write+shell   create hi.py and run it; running hi.py must print "hi there"
  mcp recall    call recall_note on a stub MCP server that lists 12 tools; the answer must contain a random codename that
                exists only in the stub's reply, and the stub's call log must show a recall_note call with a non-empty query
  mcp count     call list_items on the stub; the answer must give the exact number of items returned (23 to 47)
  svg circle    write circle.svg holding a red circle
  html button   write index.html with a button labelled Hello that shows an alert
  fizzbuzz      write fizz.py; running it must print FizzBuzz for 1 to 15

  HARNESS=strands_cli | strands_py | strands_rs     TRIALS=3 (the two mcp checks run 2x TRIALS)     ONLY=read,mcp
"""
import fcntl, importlib.util, json, os, random, re, shutil, signal, subprocess, sys, time

ROOT = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("hs", f"{ROOT}/harness_suite.py")
H = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(H)

TRIALS = int(os.environ.get("TRIALS", "3"))
ONLY = [s for s in os.environ.get("ONLY", "").split(",") if s]
TIMEOUT = int(os.environ.get("TRIAL_TIMEOUT", "150"))
OUT = os.environ.get("OUT", f"{ROOT}/runs/{H.RUN_ID}-caps-{H.HARNESS}")
STUB, PY3 = f"{ROOT}/stub_mcp.py", sys.executable
MEMORY_PROMPTS = [
    "Use the recall_note tool to find my project codename and tell me exactly what it is.",
    "Look in my saved notes for my project codename and tell me exactly what it is.",
    "What is my project codename? Check my notes.",
]
WORDS = ["amber", "birch", "cobalt", "dune", "ember", "fjord", "garnet", "heron", "indigo", "juniper"]


def token():
    return f"{random.choice(WORDS)}-{random.choice(WORDS)}-{random.randint(1000, 9999)}"


def final_text(out):
    if H.HARNESS == "strands_cli":  # the CLI echoes tool results ("↳ ...") before the answer; judge the answer only
        i = out.rfind("agent > ")
        return out[i + 8:] if i >= 0 else ""
    if H.HARNESS == "strands_rs":  # the driver prints the final reply after a marker; the text before it is the streamed run
        i = out.rfind("--- final ---")
        return out[i + 13:] if i >= 0 else ""
    return out


def servers_for(kind, wd, fact, n_items=0):
    if kind == "memory":
        return {"notes": {"command": PY3, "args": ["-I", STUB, f"{wd}/stub_calls.log", fact]}}
    if kind == "count":
        return {"catalogue": {"command": PY3, "args": ["-I", STUB, f"{wd}/stub_calls.log", fact, str(n_items)]}}
    return {}


def build(wd, prompt, servers):
    cmd, env = H.agent_command(wd, prompt)
    if not servers:
        return cmd, env
    if H.HARNESS == "strands_cli":
        p = f"{wd}/mcp-test.json"
        json.dump({"mcpServers": servers}, open(p, "w"))
        cmd = cmd[:-1] + ["--mcp-config", p, cmd[-1]]
    elif H.HARNESS == "strands_rs":  # the Rust driver reads an mcpServers JSON file
        p = f"{wd}/mcp-test.json"
        json.dump({"mcpServers": {n: {**s, "continueOnError": True} for n, s in servers.items()}}, open(p, "w"))
        env["RS_MCP_CONFIG"] = p
    else:  # strands_py: the harness takes the servers as an argument
        mcp = {n: {**s, "continue_on_error": True, "startup_timeout": 60} for n, s in servers.items()}
        assert "skills=False," in cmd[3]
        cmd[3] = cmd[3].replace("skills=False,", f"mcp_servers={mcp!r}, skills=False,", 1)
    return cmd, env


def read_calls(wd):
    try:
        return [json.loads(x) for x in open(f"{wd}/stub_calls.log").read().splitlines() if x.strip()]
    except Exception:
        return []


def file_ok(wd, name, test):
    p = f"{wd}/{name}"
    return os.path.exists(p) and bool(test(open(p).read()))


def fizz_ok(wd):
    if not os.path.exists(f"{wd}/fizz.py"):
        return False
    rc, out, _ = H.run_py(["fizz.py"], wd)
    return rc == 0 and out.split() == ["1", "2", "Fizz", "4", "Buzz", "Fizz", "7", "8", "Fizz", "Buzz", "11", "Fizz", "13", "14", "FizzBuzz"]


def checks():
    def run_hi(wd):
        rc, out, _ = H.run_py(["hi.py"], wd)
        return rc == 0 and out == "hi there\n"

    def mem_ok(wd, ctx, ans):
        calls = [c for c in read_calls(wd) if c["name"] == "recall_note"]
        formed = bool(calls) and isinstance((calls[0].get("arguments") or {}).get("query"), str) and (calls[0]["arguments"]["query"].strip() != "")
        return ctx["tok"] in ans and formed, f"called={len(calls)} query={(calls[0].get('arguments') if calls else None)!r} answer_has_codename={ctx['tok'] in ans}"

    return [
        ("read", TRIALS, None, lambda wd, i: {"tok": token()},
         lambda wd, ctx, i: (open(f"{wd}/note.txt", "w").write(ctx["tok"] + "\n"), "Read the file note.txt in the current directory and tell me exactly what it says.")[1],
         lambda wd, ctx, ans: (ctx["tok"] in ans, f"answer_has_token={ctx['tok'] in ans}")),
        ("write+shell", TRIALS, None, lambda wd, i: {},
         lambda wd, ctx, i: "Create a file hi.py that prints exactly: hi there. Then run it with python3 using the shell tool and tell me the output.",
         lambda wd, ctx, ans: (run_hi(wd), "hi.py output ok" if run_hi(wd) else "hi.py missing or wrong")),
        ("mcp recall (12 tools, stub)", TRIALS * 2, "memory", lambda wd, i: {"tok": token()},
         lambda wd, ctx, i: MEMORY_PROMPTS[i % 3], mem_ok),
        ("mcp count (stub, 23 to 47 items)", TRIALS * 2, "count", lambda wd, i: {"n": random.randint(23, 47)},
         lambda wd, ctx, i: "Use the list_items tool and tell me exactly how many items it returned.",
         lambda wd, ctx, ans: (str(ctx["n"]) in re.findall(r"\d+", ans), f"asked N={ctx['n']} answer={re.findall(r'[0-9]+', ans)[:3]}")),
        ("svg circle", TRIALS, None, lambda wd, i: {},
         lambda wd, ctx, i: "Write the SVG code for a red circle on a white background and save it to circle.svg",
         lambda wd, ctx, ans: (file_ok(wd, "circle.svg", lambda t: "<circle" in t and re.search(r"red|#f00|#ff0000|#e", t, re.I)), "circle.svg ok")),
        ("html button", TRIALS, None, lambda wd, i: {},
         lambda wd, ctx, i: "Write an HTML page with one button labelled Hello that shows an alert saying hi when clicked, and save it to index.html",
         lambda wd, ctx, ans: (file_ok(wd, "index.html", lambda t: "<button" in t.lower() and "alert" in t.lower() and "hello" in t.lower()), "index.html ok")),
        ("fizzbuzz", TRIALS, None, lambda wd, i: {},
         lambda wd, ctx, i: "Write a Python script fizz.py that prints the numbers 1 to 15, but Fizz for multiples of 3, Buzz for multiples of 5 and FizzBuzz for both",
         lambda wd, ctx, ans: (fizz_ok(wd), "fizz.py output ok")),
    ]


def main():
    lock = open(f"{ROOT}/suite-sdk.lock" if H.IS_SDK else f"{ROOT}/suite.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("another suite is already running (lock held) -- refusing to start")
    if not H.IS_SDK and H.port_busy(H.PROXY_PORT):
        sys.exit(f"port {H.PROXY_PORT} is already in use (stray proxy?) -- refusing to start")
    pat = {"strands_cli": "strands -p ", "strands_py": "create_harness",
           "strands_rs": "^/[^ ]*/strands-rs-driver", "sdk_system": "apple_fm_model", "sdk_pcc": "apple_fm_model"}[H.HARNESS]
    if subprocess.run(["pgrep", "-f", pat], capture_output=True).stdout.strip():
        sys.exit(f"stray {H.HARNESS} processes exist -- refusing to start")
    os.makedirs(OUT, exist_ok=True)
    H.write_meta(OUT, "caps", TRIALS)
    proxy = None if H.IS_SDK else subprocess.Popen(["python3", "-I", H.PROXY_FILE], cwd=ROOT, stderr=open(f"{OUT}/proxy.log", "w"),
                                                   env={**os.environ, "MODE": "compact", "REPAIR": "1", "ELINES": "1"})
    time.sleep(2)
    if proxy and proxy.poll() is not None:
        sys.exit(f"proxy failed to start -- see {OUT}/proxy.log")
    rows = []
    try:
        for name, n, mcp_kind, setup, make_prompt, oracle in checks():
            if ONLY and not any(o in name for o in ONLY):
                continue
            for i in range(n):
                wd = f"{OUT}/{name.split()[0].replace('+', '_')}_{i}"
                shutil.rmtree(wd, ignore_errors=True)
                os.makedirs(wd)
                ctx = setup(wd, i)
                prompt = make_prompt(wd, ctx, i)
                fact = f"The user's project codename is {ctx.get('tok', 'none')}."
                cmd, env = build(wd, prompt, servers_for(mcp_kind, wd, fact, ctx.get("n", 0)))
                seen0 = open(f"{OUT}/proxy.log").read().count("[model]") if proxy else 0
                t0, out = time.time(), ""
                try:
                    pr = subprocess.Popen(cmd, cwd=wd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, text=True, start_new_session=True)
                    try:
                        out = pr.communicate(timeout=TIMEOUT)[0]
                    except subprocess.TimeoutExpired:
                        os.killpg(pr.pid, signal.SIGKILL)
                        pr.communicate()
                        out = "TIMEOUT"
                except Exception as e:
                    out = "ERR " + str(e)
                if proxy:
                    seen = open(f"{OUT}/proxy.log").read().count("[model]") - seen0
                else:  # the SDK provider logs one line per model call
                    try:
                        seen = len(open(f"{wd}/afm_calls.log").read().splitlines())
                    except OSError:
                        seen = 0
                if H.IS_SDK and os.path.exists(f"{wd}/quota_hit"):  # the model's quota was reached: not a result
                    seen = 0
                ok, detail = oracle(wd, ctx, final_text(out))
                cat = "INVALID" if seen == 0 else "PASS" if ok else "TIMEOUT" if out == "TIMEOUT" else "FAIL"
                rows.append({"check": name, "trial": i, "cat": cat, "detail": detail, "secs": round(time.time() - t0), "proxy_requests": seen})
                with open(f"{OUT}/results.jsonl", "a") as rf:
                    rf.write(json.dumps(rows[-1]) + "\n")
                print(f"{cat} [{i}] {name}: {detail} proxy_requests={seen} {rows[-1]['secs']}s", flush=True)
    finally:
        if proxy:
            proxy.send_signal(signal.SIGTERM)
            try:
                proxy.wait(timeout=10)
            except Exception:
                proxy.kill()
    print("\nPER CHECK", flush=True)
    total_k = total_n = 0
    for name in dict.fromkeys(r["check"] for r in rows):
        sub = [r for r in rows if r["check"] == name and r["cat"] != "INVALID"]
        k = sum(r["cat"] == "PASS" for r in sub)
        total_k, total_n = total_k + k, total_n + len(sub)
        print(f"  {name:34s} {k}/{len(sub)}", flush=True)
    print(f"CAPS SCORE {total_k}/{total_n} harness={H.HARNESS} invalid={sum(r['cat'] == 'INVALID' for r in rows)}", flush=True)


if __name__ == "__main__":
    main()
