"""Build the two pictures for the post from the run folders: every pelican attempt and every sun attempt, one row per
agent (CLI, Python, Rust, and the model alone with no agent). Failed attempts stay in the picture as a grey box.

  uv run --no-project --with pillow python -I make_sheets.py ../images
"""
import json, os, subprocess, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else f"{ROOT}/../images")
os.makedirs(OUT, exist_ok=True)
LIVE = {"strands_cli": "Strands CLI", "strands_py": "Strands Python", "strands_rs": "Strands Rust", "no_agent": "No agent"}
cr = [json.loads(l) for l in open(f"{ROOT}/runs/final-creative/results.jsonl")]
dr = [json.loads(l) for l in open(f"{ROOT}/runs/final-creative-direct/results.jsonl")]
rows = cr + dr
for key, name, cols, n in (("pelican_code", "apple-fm-pelicans.png", 5, 5), ("sun_code", "apple-fm-suns.png", 3, 3)):
    items = []
    for h in ("strands_cli", "strands_py", "strands_rs", "no_agent"):
        for t in range(n):
            r = next((x for x in rows if x["prompt"] == key and x["harness"] == h and x["trial"] == t), None)
            if r is None:
                items.append({"label": f"{LIVE[h]} #{t + 1}", "png": "", "missing": "not run"})
                continue
            miss = "no file" if not r["file_written"] else "does not render"
            items.append({"label": f"{LIVE[h]} #{t + 1}", "png": r["png"] if r["rendered"] and r["shapes"] >= 3 else "", "missing": miss})
    mf = f"{OUT}/_manifest_{key}.json"
    json.dump(items, open(mf, "w"), indent=1)
    subprocess.run([sys.executable, "-I", f"{ROOT}/contact_sheet.py", mf, f"{OUT}/{name}", str(cols), "300"], check=True)
    os.remove(mf)
