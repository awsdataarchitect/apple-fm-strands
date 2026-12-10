"""One rig for every harness (used for all final numbers; edit_suite.py and strands_edit_suite.py are the
older per-harness copies it replaces).

  HARNESS=opencode | strands_cli | strands_py | strands_rs     which agent runs the task
      opencode     the OpenCode CLI (`opencode run`)
      strands_cli  the Strands CLI (`strands -p`); STRANDS_BIN picks the binary (default: the global one, 0.6.0)
      strands_py   the Python strands_harness library; PIVENV_PY picks the interpreter (default: the interpreter running this file)
      strands_rs   the Strands Rust harness (developer preview, strands-harness 0.1.0) through rust_driver/;
                   RS_DRIVER is the built binary
  SET=dev | H1 | H2    dev = the 5 tasks the proxy was developed against; H1 / H2 = held-out tasks written
                       blind (without seeing proxy.py) by an independent author, see holdout_tasks.py
  TRIALS=8             trials per task (the reliability-rig rule: 8 per task, about 40 per config)
  ONLY=a,b             run only tasks whose name contains one of these strings
  FAKE=noop|break|cheat|reference   SELFTEST: no agent and no proxy. Simulates an "agent" so the oracle is
                       seen to FAIL where it must (noop -> UNCHANGED, break -> BROKEN_FILE, cheat ->
                       hard-coded output, caught by the probe on held-out tasks) and to PASS for the reference.

Every trial: fresh directory, ONE agent process in its own process group with a hard wall-clock kill,
model traffic through the proxy under test with a minimal environment (no cloud credentials). A trial whose
proxy log gained no [model] line is INVALID (reported apart, excluded from the rate). The verdict comes from
RUNNING the edited file (plus, for held-out tasks, a probe that imports it and calls it with new arguments),
never from the agent's own words. Before the first trial, every task's INITIAL files must FAIL the oracle.
"""
import fcntl, importlib.util, json, math, os, shutil, signal, socket, statistics, subprocess, sys, time

ROOT = os.path.dirname(os.path.abspath(__file__))
HARNESS = os.environ.get("HARNESS", "opencode")
SET = os.environ.get("SET", "dev")
TRIALS = int(os.environ.get("TRIALS", "8"))
FAKE = os.environ.get("FAKE", "")
ONLY = [s for s in os.environ.get("ONLY", "").split(",") if s]
TIMEOUT = int(os.environ.get("TRIAL_TIMEOUT", "120"))
RUN_ID = os.environ.get("RUN_ID", time.strftime("%m%d-%H%M%S"))
OUT = os.environ.get("OUT", f"{ROOT}/runs/{RUN_ID}-{SET}-{HARNESS}" + (f"-fake-{FAKE}" if FAKE else ""))
PIVENV_PY = os.environ.get("PIVENV_PY", sys.executable)
STRANDS_BIN = os.environ.get("STRANDS_BIN", "strands")
MODEL = os.environ.get("MODEL", "system")  # system = the on-device model; pcc = Private Cloud Compute (fm serve must be started from the Terminal app)
if MODEL not in ("system", "pcc"):
    sys.exit(f"MODEL must be system or pcc, not {MODEL!r}")
CLI_MODEL = os.environ.get("CLI_MODEL", f"litellm/{MODEL}")  # the Strands CLI sends everything after litellm/ as the model id
PY_MODEL = os.environ.get("PY_MODEL", f"openai/{MODEL}")  # model_id for the Python LiteLLMModel (LiteLLM drops the openai/ prefix)
AGENT_MAX_TOKENS = int(os.environ.get("AGENT_MAX_TOKENS", "2000"))  # reply limit the Python and Rust harnesses ask for (the proxy caps it with REPLY_TOKENS, also 2000 by default)
RS_DRIVER = os.environ.get("RS_DRIVER", f"{ROOT}/rust_driver/target/release/strands-rs-driver")
PROXY_PORT = 1977
SDK_DIR = os.path.abspath(f"{ROOT}/../sdk")
PCC_URL = os.environ.get("PCC_URL", "http://127.0.0.1:1986/v1")  # fm serve started from the Terminal app
IS_SDK = HARNESS.startswith("sdk_")  # sdk_system: apple-fm-sdk in process. sdk_pcc: the cloud model through fm serve. No proxy either way.
PROXY_FILE = os.environ.get("PROXY_FILE", f"{ROOT}/../proxy.py")  # a frozen copy lets a run measure older code

DEV = [  # name, files, prompt, target, want, probe, probe_want (the dev oracle only compares stdout)
    ("count 1-3 to 1-5", {"hello.py": "for i in range(1, 4):\n    print(i)\n"},
     "Edit hello.py so it prints the numbers 1 to 5 instead of 1 to 3.", "hello.py", "1\n2\n3\n4\n5\n", None, None),
    ("change greeting", {"greet.py": "def greet(name):\n    return 'hello ' + name\n\nprint(greet('bob'))\n"},
     "Edit greet.py so the greeting says goodbye instead of hello.", "greet.py", "goodbye bob\n", None, None),
    ("fix bug", {"calc.py": "def add(a, b):\n    return a - b\n\nprint(add(2, 3))\n"},
     "Edit calc.py: add() has a bug, it must add the numbers.", "calc.py", "5\n", None, None),
    ("add line", {"app.py": "x = 10\nprint(x)\n"},
     "Edit app.py: add a line 'y = 5' after 'x = 10', keep the existing print(x) line, and add a new last line print(x + y).",
     "app.py", "10\n15\n", None, None),
    ("rename var everywhere", {"v.py": "total = 1\ntotal = total + 2\nprint(total)\n"},
     # Found by the preflight on 2026-11-29: this program prints 3 before AND after a correct rename, so an
     # output-only oracle passes a no-op. The probe reads the source: no 'total' left, 'result' present.
     "Edit v.py: rename the variable total to result everywhere.", "v.py", "3\n",
     "s = open('v.py').read(); print('total' not in s and 'result' in s)", "True\n"),
]
DEV_REFERENCE = {
    "count 1-3 to 1-5": {"hello.py": "for i in range(1, 6):\n    print(i)\n"},
    "change greeting": {"greet.py": "def greet(name):\n    return 'goodbye ' + name\n\nprint(greet('bob'))\n"},
    "fix bug": {"calc.py": "def add(a, b):\n    return a + b\n\nprint(add(2, 3))\n"},
    "add line": {"app.py": "x = 10\ny = 5\nprint(x)\nprint(x + y)\n"},
    "rename var everywhere": {"v.py": "result = 1\nresult = result + 2\nprint(result)\n"},
}


def load_tasks():
    if SET == "dev":
        return DEV, DEV_REFERENCE
    spec = importlib.util.spec_from_file_location("holdout", os.environ.get("HOLDOUT_FILE", f"{ROOT}/holdout_tasks.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return list(getattr(m, SET)), getattr(m, "REFERENCE", None) or reference_from_selfcheck()


def reference_from_selfcheck():
    """The independent author kept the reference solutions in selfcheck.py; read that literal without running the file."""
    import ast
    try:
        tree = ast.parse(open(f"{ROOT}/selfcheck.py").read())
    except OSError:
        return {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "REFERENCE" for t in node.targets):
            return ast.literal_eval(node.value)
    return {}


def run_py(args, wd, timeout=10):
    try:
        r = subprocess.run(["python3", "-I", *args], cwd=wd, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, env={"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")})
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "oracle timeout"


def verdict(wd, target, want, probe, probe_want):
    rc, out, err = run_py([target], wd)
    if rc != 0:
        return False, "ERR " + (err.strip().splitlines() or ["?"])[-1][:80]
    if out != want:
        return False, out.replace("\n", "|")[:120]
    if probe:
        rc2, out2, err2 = run_py(["-c", probe], wd)
        if rc2 != 0 or out2 != probe_want:
            shown = out2 if rc2 == 0 else (err2.strip().splitlines() or ["?"])[-1]
            return False, "PROBE " + shown.replace("\n", "|")[:100]
    return True, out.replace("\n", "|")[:120]


def wilson(k, n, z=1.96):
    if n == 0:
        return 0.0, 0.0
    p, d = k / n, 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def port_busy(port):
    with socket.socket() as k:
        k.settimeout(1)
        return k.connect_ex(("127.0.0.1", port)) == 0


def minimal_env(wd, **extra):
    keep = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG", "USER", "SHELL", "TERM") if k in os.environ}
    return {**keep, "PWD": wd, "NO_COLOR": "1", **extra}


def agent_command(wd, prompt):
    base = f"http://127.0.0.1:{PROXY_PORT}/v1"
    if HARNESS == "opencode":
        cfg = {"enabled_providers": ["opencode", "applefm"],
               "provider": {"applefm": {"npm": "@ai-sdk/openai-compatible", "name": "Apple FM",
                            "options": {"baseURL": base, "apiKey": "local"},
                            "models": {"system": {"name": "Apple model", "tool_call": True, "limit": {"context": 8192, "output": 1024}}}}},
               "model": "applefm/system", "permission": {"*": "allow"}}
        return ["opencode", "run", prompt], minimal_env(wd, OPENCODE_CONFIG_CONTENT=json.dumps(cfg))
    if HARNESS == "strands_cli":
        return ([STRANDS_BIN, "-p", "--model", CLI_MODEL, "--effort", "off", "--builtin-tools", "read,write,edit,shell",
                 "--session", "off", "--memory", "off", "--skills", "off", prompt],
                # discovery off: otherwise the CLI loads MCP servers and skills found in the user's and parent folders,
                # which would change the request the model sees from one machine to the next
                minimal_env(wd, LITELLM_BASE_URL=base, LITELLM_API_KEY="local",
                            STRANDS_CLI_MCP_DISCOVERY="off", STRANDS_CLI_SKILL_DISCOVERY="off"))
    if HARNESS == "strands_py":
        script = (
            "import os\nos.chdir(%r)\n"
            "from strands.models.litellm import LiteLLMModel\nfrom strands_harness import create_harness\n"
            "model = LiteLLMModel(model_id=%r, client_args={'api_base': %r, 'api_key': 'local'}, params={'max_tokens': %d})\n"
            "agent = create_harness(model=model, effort='off', builtin_tools=['read','write','edit','shell'], skills=False, memory=False, session=False, callback_handler=None)\n"
            "print(str(agent(%r)))\n") % (wd, PY_MODEL, base, AGENT_MAX_TOKENS, prompt)
        return [PIVENV_PY, "-I", "-c", script], minimal_env(wd)
    if IS_SDK:
        backend = "ServeBackend(%r, 'pcc')" % PCC_URL if HARNESS == "sdk_pcc" else "None"
        script = (
            "import os, sys\nos.chdir(%r)\nsys.path.insert(0, %r)\n"
            "from apple_fm_model import AppleFMModel, ServeBackend\nfrom strands_harness import create_harness\n"
            "model = AppleFMModel(backend=%s, max_tokens=%d)\n"
            "agent = create_harness(model=model, effort='off', builtin_tools=['read','write','edit','shell'], skills=False, memory=False, session=False, callback_handler=None)\n"
            "print(str(agent(%r)))\n") % (wd, SDK_DIR, backend, AGENT_MAX_TOKENS, prompt)
        return [PIVENV_PY, "-I", "-c", script], minimal_env(wd, AFM_CALL_LOG=f"{wd}/afm_calls.log")
    if HARNESS == "strands_rs":
        # OPENAI_BASE_URL / OPENAI_API_KEY are what the Rust SDK's OpenAI provider reads by default
        return [RS_DRIVER, prompt], minimal_env(wd, OPENAI_BASE_URL=base, OPENAI_API_KEY="local", RS_MAX_TOKENS=str(AGENT_MAX_TOKENS), RS_MODEL=MODEL)
    sys.exit(f"unknown HARNESS={HARNESS}")


def fake_agent(kind, wd, target, want, ref):
    if kind == "break":
        open(f"{wd}/{target}", "w").write("def broken(:\n")
    elif kind == "cheat":  # hard-codes the expected stdout; the dev oracle cannot see this, the probe can
        open(f"{wd}/{target}", "w").write(f"import sys\nsys.stdout.write({want!r})\n")
    elif kind == "reference":
        for f, c in ref.items():
            open(f"{wd}/{f}", "w").write(c)
    elif kind != "noop":
        sys.exit(f"unknown FAKE={kind}")


def _out(cmd):
    """Stdout of a command, or "" if it cannot run (a missing tool must not stop a run)."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception:
        return ""


def write_meta(out, set_name, trials=None):
    """Write out/meta.json: everything needed to tell whether two runs used the same code, installs and server.
    repo_commit and repo_dirty cover proxy.py and bench/ (the README may change between runs, the code may not)."""
    repo = os.path.abspath(f"{ROOT}/..")
    up = os.environ.get("UP_URL", "http://127.0.0.1:1976")
    sha = lambda p: (_out(["shasum", "-a", "256", p]).split() or [""])[0]
    meta = {
        "harness": HARNESS, "model": MODEL, "set": set_name, "trials": TRIALS if trials is None else trials,
        "fake": FAKE, "run_id": RUN_ID, "timeout": TIMEOUT, "up_url": up,
        "reply_tokens": os.environ.get("REPLY_TOKENS", "default"), "agent_max_tokens": AGENT_MAX_TOKENS,
        "repo_commit": _out(["git", "-C", repo, "log", "-1", "--format=%h", "--abbrev=12", "--", "proxy.py", "bench"]),  # last commit that touched the code
        "repo_dirty": bool(_out(["git", "-C", repo, "status", "--porcelain", "--", "proxy.py", "bench"])),
        "proxy_sha256": sha(PROXY_FILE),
        "opencode": _out(["opencode", "--version"]) if HARNESS == "opencode" else "",
        "strands_cli": _out([STRANDS_BIN, "--version"]) if HARNESS == "strands_cli" else "",
        "strands_py_libs": _out([PIVENV_PY, "-I", "-c", "import importlib.metadata as m; print({p: m.version(p) for p in ('strands-harness','strands-agents','litellm')})"])
                           if HARNESS == "strands_py" or IS_SDK else "",
        "rs_driver_sha256": sha(RS_DRIVER) if HARNESS == "strands_rs" else "",
        "fm_health": _out(["curl", "-fsS", "-m", "5", f"{up}/health"]),
    }
    json.dump(meta, open(f"{out}/meta.json", "w"), indent=1)
    return meta


def main():
    lock = open(f"{ROOT}/suite-sdk.lock" if IS_SDK else f"{ROOT}/suite.lock", "w")
    try:
        if not FAKE:  # a simulated agent uses no model and no port, so it may run beside a live suite
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("another suite is already running (lock held) -- refusing to start")
    tasks, reference = load_tasks()
    tasks = [t for t in tasks if not ONLY or any(o in t[0] for o in ONLY)]
    if not tasks:
        sys.exit("no tasks selected")
    os.makedirs(OUT, exist_ok=True)

    # preflight 1: every task must need an edit (its initial files FAIL the oracle)
    for name, files, prompt, target, want, probe, probe_want in tasks:
        pre = f"{OUT}/_preflight_{name.replace(' ', '_')}"
        shutil.rmtree(pre, ignore_errors=True)
        os.makedirs(pre)
        for f, c in files.items():
            open(f"{pre}/{f}", "w").write(c)
        ok, _ = verdict(pre, target, want, probe, probe_want)
        shutil.rmtree(pre, ignore_errors=True)
        if ok:
            sys.exit(f"task {name!r}: the INITIAL files already pass the oracle -- the task proves nothing")

    proxy = None
    if not FAKE and not IS_SDK:
        if port_busy(PROXY_PORT):
            sys.exit(f"port {PROXY_PORT} is already in use (stray proxy?) -- refusing to start")
        pat = {"opencode": "^opencode run", "strands_cli": "strands -p ", "strands_py": "create_harness",
               "strands_rs": "^/[^ ]*/strands-rs-driver"}[HARNESS]
        if subprocess.run(["pgrep", "-f", pat], capture_output=True).stdout.strip():
            sys.exit(f"stray {HARNESS} processes exist ({pat}) -- refusing to start")
        proxy = subprocess.Popen(["python3", "-I", PROXY_FILE], cwd=ROOT, stderr=open(f"{OUT}/proxy.log", "w"),
                                 env={**os.environ, "MODE": "compact", "REPAIR": "1", "ELINES": "1"})
        time.sleep(2)
        if proxy.poll() is not None:
            sys.exit(f"proxy failed to start -- see {OUT}/proxy.log")
    meta = write_meta(OUT, SET)
    print("META", json.dumps(meta), flush=True)

    rows = []
    try:
        for trial in range(TRIALS):
            for name, files, prompt, target, want, probe, probe_want in tasks:
                wd = f"{OUT}/{name.replace(' ', '_')}_{trial}"
                shutil.rmtree(wd, ignore_errors=True)
                os.makedirs(wd)
                for f, c in files.items():
                    open(f"{wd}/{f}", "w").write(c)
                t0 = time.time()
                seen0 = open(f"{OUT}/proxy.log").read().count("[model]") if proxy else 0
                out = ""
                if FAKE:
                    fake_agent(FAKE, wd, target, want, reference.get(name, {}))
                else:
                    cmd, env = agent_command(wd, prompt)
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
                ok, detail = verdict(wd, target, want, probe, probe_want)
                seen = (open(f"{OUT}/proxy.log").read().count("[model]") - seen0) if proxy else -1
                if IS_SDK:
                    try:
                        seen = len(open(f"{wd}/afm_calls.log").read().splitlines())
                    except OSError:
                        seen = 0
                if IS_SDK and os.path.exists(f"{wd}/quota_hit"):  # the model's quota was reached: not a result
                    seen = 0
                try:
                    cur = open(f"{wd}/{target}").read()
                except Exception:
                    cur = None
                if (proxy or IS_SDK) and seen == 0:
                    cat = "INVALID"
                elif ok:
                    cat = "PASS"
                elif out == "TIMEOUT":
                    cat = "TIMEOUT"
                elif cur == files[target]:
                    cat = "UNCHANGED"
                elif detail.startswith("ERR"):
                    cat = "BROKEN_FILE"
                else:
                    cat = "WRONG_OUTPUT"
                secs = round(time.time() - t0)
                rows.append({"trial": trial, "task": name, "cat": cat, "secs": secs, "proxy_requests": seen, "detail": detail})
                with open(f"{OUT}/results.jsonl", "a") as rf:
                    rf.write(json.dumps(rows[-1]) + "\n")
                print(f"{cat} [{trial}] {name}: output={detail!r} proxy_requests={seen} {secs}s", flush=True)
    finally:
        if proxy:
            proxy.send_signal(signal.SIGTERM)
            try:
                proxy.wait(timeout=10)
            except Exception:
                proxy.kill()

    valid = [r for r in rows if r["cat"] != "INVALID"]
    k, n = sum(r["cat"] == "PASS" for r in valid), len(valid)
    lo, hi = wilson(k, n)
    print("\nPER TASK", flush=True)
    for name in dict.fromkeys(r["task"] for r in rows):
        sub = [r for r in valid if r["task"] == name]
        print(f"  {name:28s} {sum(r['cat'] == 'PASS' for r in sub)}/{len(sub)}", flush=True)
    cats = {}
    for r in rows:
        cats[r["cat"]] = cats.get(r["cat"], 0) + 1
    print("CATEGORIES", json.dumps(cats), flush=True)
    secs = sorted(r["secs"] for r in valid) or [0]
    print(f"SECONDS median={statistics.median(secs)} max={secs[-1]}", flush=True)
    print(f"SCORE {k}/{n}  Wilson95=[{lo:.3f},{hi:.3f}]  harness={HARNESS} set={SET} invalid={len(rows) - n}"
          + (f" FAKE={FAKE}" if FAKE else ""), flush=True)


if __name__ == "__main__":
    main()
