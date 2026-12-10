"""A task with no single right answer: ask a Strands harness to draw something and save it as an SVG file.

The prompts and the number of attempts are fixed here, before any run. Every attempt is kept (the agent's output, the
file it wrote, a rendered PNG) and shows up in the contact sheet, including the ones that wrote nothing. What the
script checks by machine is only whether the file exists, parses as SVG, holds real shapes and renders. Whether a
drawing looks like a pelican on a bicycle is for a person to judge, and the sheets are there for that.

  HARNESSES=strands_cli,strands_py,strands_rs  python3 -I creative_test.py
  the agents are picked with STRANDS_BIN, PIVENV_PY and RS_DRIVER exactly as in harness_suite.py

The proxy runs with REPLY_TOKENS=2000, its default: a 600-token cap cut a pelican SVG (645 to 719 tokens straight from fm serve)
off in the middle of the tool call. The agents ask for 2000 too (AGENT_MAX_TOKENS).
"""
import fcntl, importlib.util, json, os, re, shutil, signal, subprocess, sys, time
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("hs", f"{ROOT}/harness_suite.py")
H = importlib.util.module_from_spec(spec)
os.environ.setdefault("AGENT_MAX_TOKENS", "2000")  # read by harness_suite at import
spec.loader.exec_module(H)

HARNESSES = [h for h in os.environ.get("HARNESSES", "strands_cli,strands_py,strands_rs").split(",") if h]
RUN_ID = os.environ.get("RUN_ID", "final")
OUT = os.environ.get("OUT", f"{ROOT}/runs/{RUN_ID}-creative")
TIMEOUT = int(os.environ.get("TRIAL_TIMEOUT", "240"))
PROXY_FILE = os.environ.get("PROXY_FILE", f"{ROOT}/../proxy.py")

# key, file, prompt, attempts per harness
PROMPTS = [
    ("pelican_benchmark", "pelican.svg", "Generate an SVG of a pelican riding a bicycle and save it to pelican.svg", 3),
    ("pelican_code", "pelican.svg", "Write the SVG code for a drawing of a pelican riding a bicycle and save it to pelican.svg", 5),
    ("sun_code", "sun.svg", "Write the SVG code for a drawing of a yellow sun above a green hill under a blue sky and save it to sun.svg", 3),
]
SHAPES = ("circle", "ellipse", "path", "rect", "line", "polygon", "polyline")
REFUSAL = re.compile(r"(?i)\b(cannot|can't|can not|unable|not able|do not have the capability|don't have the capability|lack the capability)\b")
LIVE = {"strands_cli": "Strands CLI", "strands_py": "Strands Python harness", "strands_rs": "Strands Rust harness"}


def inspect_svg(path):
    """File exists, parses as XML with an svg root, how many drawable shapes, does it render."""
    info = {"file_written": os.path.exists(path), "valid_svg": False, "shapes": 0, "rendered": False, "bytes": 0}
    if not info["file_written"]:
        return info
    info["bytes"] = os.path.getsize(path)
    try:
        root = ET.parse(path).getroot()
        info["valid_svg"] = root.tag.endswith("svg")
        info["shapes"] = sum(1 for e in root.iter() if e.tag.split("}")[-1] in SHAPES)
    except ET.ParseError as e:
        info["parse_error"] = str(e)[:120]
        return info
    png = path[:-4] + ".png"
    r = subprocess.run(["rsvg-convert", "-w", "480", path, "-o", png], capture_output=True, text=True)
    info["rendered"] = r.returncode == 0 and os.path.exists(png)
    if not info["rendered"]:
        info["render_error"] = r.stderr.strip()[:120]
    return info


def main():
    lock = open(f"{ROOT}/suite.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("another suite is already running (lock held) -- refusing to start")
    if H.port_busy(H.PROXY_PORT):
        sys.exit(f"port {H.PROXY_PORT} is already in use (stray proxy?) -- refusing to start")
    os.makedirs(OUT, exist_ok=True)
    proxy = subprocess.Popen(["python3", "-I", PROXY_FILE], cwd=ROOT, stderr=open(f"{OUT}/proxy.log", "w"),
                             env={**os.environ, "MODE": "compact", "REPAIR": "1", "ELINES": "1", "REPLY_TOKENS": "2000"})
    time.sleep(2)
    if proxy.poll() is not None:
        sys.exit(f"proxy failed to start -- see {OUT}/proxy.log")
    meta = {"harnesses": HARNESSES, "prompts": [(k, p, n) for k, _, p, n in PROMPTS], "reply_tokens": 2000,
            "proxy_file": os.path.basename(PROXY_FILE),
            "proxy_sha256": subprocess.run(["shasum", "-a", "256", PROXY_FILE], capture_output=True, text=True).stdout.split()[0],
            "strands_cli": subprocess.run([H.STRANDS_BIN, "--version"], capture_output=True, text=True).stdout.strip(),
            "strands_py_libs": subprocess.run([H.PIVENV_PY, "-I", "-c", "import importlib.metadata as m; print({p: m.version(p) for p in ('strands-harness','strands-agents')})"],
                                              capture_output=True, text=True).stdout.strip(),
            "rs_driver_sha256": (subprocess.run(["shasum", "-a", "256", H.RS_DRIVER], capture_output=True, text=True).stdout.split() or [""])[0]}
    json.dump(meta, open(f"{OUT}/meta.json", "w"), indent=1)
    print("META", json.dumps(meta), flush=True)
    rows = []
    try:
        for key, fname, prompt, n in PROMPTS:
            for harness in HARNESSES:
                H.HARNESS = harness
                for t in range(n):
                    wd = f"{OUT}/{key}/{harness}_{t}"
                    shutil.rmtree(wd, ignore_errors=True)
                    os.makedirs(wd)
                    cmd, env = H.agent_command(wd, prompt)
                    seen0 = open(f"{OUT}/proxy.log").read().count("[model]")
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
                    open(f"{wd}/agent.out", "w").write(out)
                    seen = open(f"{OUT}/proxy.log").read().count("[model]") - seen0
                    info = inspect_svg(f"{wd}/{fname}")
                    clean = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)
                    final = clean.split("--- final ---")[-1] if "--- final ---" in clean else clean[-600:]
                    row = {"prompt": key, "harness": harness, "trial": t, "secs": round(time.time() - t0), "proxy_requests": seen,
                           "timeout": out == "TIMEOUT", "refused": (not info["file_written"]) and bool(REFUSAL.search(final)),
                           "final_head": " ".join(final.split())[:160], **info,
                           "png": f"{wd}/{fname[:-4]}.png" if info["rendered"] else ""}
                    rows.append(row)
                    open(f"{OUT}/results.jsonl", "a").write(json.dumps(row) + "\n")
                    status = "OK " if info["valid_svg"] and info["rendered"] and info["shapes"] >= 3 else ("REFUSED" if row["refused"] else "NO-FILE" if not info["file_written"] else "BAD ")
                    print(f"{status} {key} {harness}[{t}] shapes={info['shapes']} bytes={info['bytes']} requests={seen} {row['secs']}s", flush=True)
    finally:
        proxy.send_signal(signal.SIGTERM)
        try:
            proxy.wait(timeout=10)
        except Exception:
            proxy.kill()
    print("\nSUMMARY", flush=True)
    for key, _, _, n in PROMPTS:
        for harness in HARNESSES:
            sub = [r for r in rows if r["prompt"] == key and r["harness"] == harness]
            good = sum(r["valid_svg"] and r["rendered"] and r["shapes"] >= 3 for r in sub)
            print(f"  {key:18s} {LIVE.get(harness, harness):24s} drawing written {good}/{len(sub)}  refused {sum(r['refused'] for r in sub)}", flush=True)
    # one manifest per prompt for contact_sheet.py: rows are harnesses, columns are attempts
    for key, _, _, n in PROMPTS:
        items = []
        for harness in HARNESSES:
            for t in range(n):
                r = next(x for x in rows if x["prompt"] == key and x["harness"] == harness and x["trial"] == t)
                miss = "refused" if r["refused"] else ("timeout" if r["timeout"] else "no file" if not r["file_written"] else "file did not render")
                items.append({"label": f"{LIVE.get(harness, harness)} #{t + 1}", "png": r["png"], "missing": miss})
        json.dump(items, open(f"{OUT}/sheet_{key}.json", "w"), indent=1)


if __name__ == "__main__":
    main()
