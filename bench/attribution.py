"""Who produced the edit that passed? Reads a finished run (its proxy.log and results.jsonl) and sorts every trial
into the path that wrote the file, because a passing trial is not always "the agent's own edit":

  agent     the agent's own edit tool call was applied (possibly after the proxy's deterministic line-number /
            indentation / path repair) and the check accepted it as it was
  engine    the agent's edit was rejected or could not be applied, and the proxy used a REWRITE of the file that the
            same on-device model produced from a small focused prompt (the proxy chose the prompt, the model wrote the code)
  fallback  the agent never edited; after the nudges the proxy asked the model for the rewrite and returned a write call

Usage: python3 -I attribution.py RUN_DIR      (RUN_DIR holds proxy.log and results.jsonl)"""
import collections, json, os, re, sys

def compute(run):
    """{result category: {'agent': n, 'engine': n, 'fallback': n}} for a finished run folder."""
    trial_of = None
    marks = collections.defaultdict(collections.Counter)
    for line in open(f"{run}/proxy.log", errors="replace"):
        m = re.match(r"\[model\] try=\d+ cwd=(\S+)", line)
        if m:
            trial_of = os.path.basename(m.group(1).rstrip("/"))
            continue
        if trial_of is None:
            continue
        if line.startswith("[fallback] proxy wrote"):
            marks[trial_of]["fallback"] += 1
        elif re.match(r"\[engine\] try \d+: ACCEPT", line):
            marks[trial_of]["engine"] += 1
    table = collections.defaultdict(collections.Counter)
    for r in (json.loads(l) for l in open(f"{run}/results.jsonl")):
        key = f"{r['task'].replace(' ', '_')}_{r['trial']}"
        c = marks.get(key, {})
        table[r["cat"]]["fallback" if c.get("fallback") else "engine" if c.get("engine") else "agent"] += 1
    return table


if __name__ == "__main__":
    table = compute(sys.argv[1])
    print(f"{'result':14s} {'agent':>6s} {'engine':>7s} {'fallback':>9s}")
    for cat in sorted(table):
        print(f"{cat:14s} {table[cat]['agent']:6d} {table[cat]['engine']:7d} {table[cat]['fallback']:9d}")
