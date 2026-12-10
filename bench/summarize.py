"""Turn the run folders in bench/runs/ into the results tables. Nothing is typed by hand.

  python3 -I summarize.py > ../results/RESULTS.md

Rows are harness x model: the three Strands harnesses on the on-device model (`system`, run folders final-*) and on
Private Cloud Compute (`pcc`, run folders final-pcc-*). The first section checks that every run used the same code.
"""
import importlib.util, json, math, os, statistics
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.abspath(__file__))
RUNS = f"{ROOT}/runs"
HARNESS = [("strands_cli", "CLI 0.7.0"), ("strands_py", "Python 0.7.0"), ("strands_rs", "Rust 0.1.0")]
MODELS = [("system", "final"), ("pcc", "final-pcc")]  # (model, run folder prefix)
ROWS = [(m, p, h, l) for m, p in MODELS for h, l in HARNESS]
OUTCOMES = ["PASS", "WRONG_OUTPUT", "BROKEN_FILE", "UNCHANGED", "TIMEOUT", "FAIL", "INVALID"]

_spec = importlib.util.spec_from_file_location("attribution", f"{ROOT}/attribution.py")
attribution = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(attribution)


def rows(run):
    p = f"{RUNS}/{run}/results.jsonl"
    if not os.path.exists(p):
        return None
    return [json.loads(l) for l in open(p) if l.strip()]


def meta(run):
    p = f"{RUNS}/{run}/meta.json"
    return json.load(open(p)) if os.path.exists(p) else None


def wilson(k, n, z=1.96):
    if n == 0:
        return "-"
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return f"{round(100 * max(0, c - h))}% to {round(100 * min(1, c + h))}%"


def score(rs):
    ok = [r for r in rs if r["cat"] != "INVALID"]
    return sum(r["cat"] == "PASS" for r in ok), len(ok)


def cell(rs):
    k, n = score(rs)
    return f"{k}/{n}"


def table(header, body):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in body]
    return "\n".join(out)


def per_group(run, key):
    rs = rows(run)
    if rs is None:
        return None
    g = defaultdict(list)
    for r in rs:
        g[r[key]].append(r)
    return g


def who(run):
    """Of the PASS trials in a practice or new-edit run: how many were the agent's own edit, how many the proxy's rewrite."""
    try:
        t = attribution.compute(f"{RUNS}/{run}").get("PASS", Counter())
    except OSError:
        return None
    return t["agent"], t["engine"] + t["fallback"]


def name(model, harness_label):
    return f"{harness_label}, `{model}`"


print("# Results\n")
print("Generated from `bench/runs/` by `bench/summarize.py`. Edits are judged by running the file the agent left. The capability checks\n"
      "look at the files it wrote and, for the read and MCP checks, at its final answer. A trial in which the proxy saw no model request\n"
      "is INVALID and left out.\n")

# 1. same code, same installs, same server for every run
print("## Baseline\n")
print("One table row per suite. Every column except the suite name, the model and the harness install should be identical down the table. "
      "The drawings (`final-creative`) are not in it: they ran the same `proxy.py`, but their `meta.json` has fewer fields and the no-agent control asks `fm serve` directly. "
      "The `repo commit` ids come from the history before it was squashed into one commit, so they are not in this repository; check the `proxy.py` column instead.\n")
base = []
for model, prefix, h, label in ROWS:
    for sname, run in (("caps", f"{prefix}-caps-{h}"), ("dev", f"{prefix}-dev-{h}"), ("H2", f"{prefix}-H2-{h}")):
        m = meta(run)
        if m is None:
            base.append([run, "not run", "", "", "", "", ""])
            continue
        libs = m.get("strands_py_libs") or m.get("strands_cli") or (m.get("rs_driver_sha256") or "")[:8]
        base.append([run, m.get("model"), m.get("repo_commit"), "dirty" if m.get("repo_dirty") else "clean", (m.get("proxy_sha256") or "")[:8],
                     m.get("up_url"), libs])
print(table(["run", "model", "repo commit", "tree", "proxy.py sha256", "fm serve", "harness install"], base) + "\n")
seen = {tuple(r[2:6]) for r in base if r[1] != "not run"}
print(f"Distinct (commit, tree, proxy, fm serve) combinations across the runs: **{len(seen)}**\n")

# 2. headline
print("## Headline\n")
print("Trials per cell: capability checks 27, practice edits 40, new edits 32 (8 tasks x 4). "
      "`own edit` and `proxy rewrite` split the correct new edits by who wrote the file that passed.\n")
head = []
for model, prefix, h, label in ROWS:
    caps, dev, h2 = rows(f"{prefix}-caps-{h}"), rows(f"{prefix}-dev-{h}"), rows(f"{prefix}-H2-{h}")
    kc, nc = score(caps) if caps else (0, 0)
    kd, nd = score(dev) if dev else (0, 0)
    kh, nh = score(h2) if h2 else (0, 0)
    w = who(f"{prefix}-H2-{h}") if h2 else None
    head.append([name(model, label),
                 f"{kc}/{nc}" if caps else "not run", f"{kd}/{nd}" if dev else "not run",
                 f"**{kh}/{nh}** ({wilson(kh, nh)})" if h2 else "not run",
                 w[0] if w else "-", w[1] if w else "-"])
print(table(["row", "capability checks", "practice edits", "new edits correct", "own edit", "proxy rewrite"], head) + "\n")

print("### Why the new edits that were not correct failed\n")
body = []
for model, prefix, h, label in ROWS:
    rs = rows(f"{prefix}-H2-{h}")
    if rs is None:
        body.append([name(model, label)] + ["not run"] * 6)
        continue
    c = Counter(r["cat"] for r in rs)
    body.append([name(model, label), c["PASS"], c["WRONG_OUTPUT"], c["BROKEN_FILE"], c["UNCHANGED"], c["TIMEOUT"], c["INVALID"]])
print(table(["row", "correct", "changed, wrong result", "left a broken file", "file left unchanged", "timed out (120 s)", "invalid"], body) + "\n")

# 3. detail per set
for title, suffix, key, blurb in (
    ("Capability checks", "caps", "check", "3 trials per check, 6 for the two MCP checks."),
    ("Practice edits (5 tasks, 8 trials each)", "dev", "task", "The five tasks the proxy was built against."),
    ("New edits (8 tasks, 4 trials each)", "H2", "task", "Eight tasks written by a separate AI session that never saw `proxy.py`."),
):
    print(f"## {title}\n\n{blurb}\n")
    data = {(m, h): per_group(f"{p}-{suffix}-{h}", key) for m, p, h, _ in ROWS}
    names = list(dict.fromkeys(n for d in data.values() if d for n in d))
    cols = [(m, h, f"{l} `{m}`") for m, _, h, l in ROWS]
    body = [[n] + [cell(data[(m, h)][n]) if data[(m, h)] and n in data[(m, h)] else "not run" for m, h, _ in cols] for n in names]
    tot, med = ["**all**"], ["median seconds"]
    for m, p, h, _ in ROWS:
        rs = rows(f"{p}-{suffix}-{h}")
        if rs is None:
            tot.append("not run"); med.append("-"); continue
        k, n = score(rs)
        tot.append(f"**{k}/{n}** ({wilson(k, n)})")
        med.append(statistics.median(r["secs"] for r in rs if r["cat"] != "INVALID") if rs else "-")
    print(table(["task"] + [c[2] for c in cols], body + [tot, med]) + "\n")
    bad = {(m, h): Counter(r["cat"] for r in (rows(f"{p}-{suffix}-{h}") or []) if r["cat"] not in ("PASS", "INVALID")) for m, p, h, _ in ROWS}
    print("Other outcomes: " + "; ".join(f"{l} `{m}`: " + (", ".join(f"{c} {n}" for c, n in bad[(m, h)].most_common()) or "none") for m, p, h, l in ROWS) + "\n")

print("## Drawings\n")
cr, dr = rows("final-creative"), rows("final-creative-direct")
if cr is None:
    print("not run\n")
else:
    allr = cr + (dr or [])
    body = []
    for prompt in dict.fromkeys(r["prompt"] for r in allr):
        for h in [h for h, _ in HARNESS] + ["no_agent"]:
            sub = [r for r in allr if r["prompt"] == prompt and r["harness"] == h]
            if sub:
                body.append([prompt, dict(HARNESS).get(h, "model alone"), len(sub), sum(r["refused"] for r in sub if "refused" in r),
                             sum(r["file_written"] for r in sub), sum(r["valid_svg"] for r in sub), sum(r["rendered"] for r in sub)])
    print(table(["prompt", "run by", "attempts", "refused", "file written", "valid SVG", "renders"], body) + "\n")
    p = f"{RUNS}/final-creative-checklist.json"
    if os.path.exists(p):
        ck = json.load(open(p))
        print("Objective checks on the drawings (read from the SVG source):\n")
        body = []
        for prompt in dict.fromkeys(c["prompt"] for c in ck):
            sub = [c for c in ck if c["prompt"] == prompt]
            if prompt.startswith("sun"):
                body.append([prompt, len(sub), f"{sum(c['yellow_disc'] and c['blue'] and c['green'] for c in sub)} with a yellow disc, blue and green"])
            else:
                body.append([prompt, len(sub), f"{sum(c['has_text'] for c in sub)} write the word as text, {sum(c['circles'] >= 2 for c in sub)} have two or more circles"])
        print(table(["prompt", "drawings", "check"], body) + "\n")
