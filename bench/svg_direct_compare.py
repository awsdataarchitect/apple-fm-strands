"""The same drawing requests as creative_test.py, with no agent: one plain chat request straight to fm serve.

The wording is the creative_test.py prompt without the "and save it to <file>" part; no temperature is set (the agents
do not set one either); the reply limit is 2000 tokens, as in the agent runs. The SVG is taken out of the reply, and
the same checks run as for the agent runs (parses, svg root, at least three shapes, renders).

  python3 -I svg_direct_compare.py            # 5 pelicans and 3 suns
"""
import json, os, re, subprocess, sys, time, urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("OUT", f"{ROOT}/runs/final-creative-direct")
SHAPES = ("circle", "ellipse", "path", "rect", "line", "polygon", "polyline")
PROMPTS = [
    ("pelican_code", "Write the SVG code for a drawing of a pelican riding a bicycle", 5),
    ("sun_code", "Write the SVG code for a drawing of a yellow sun above a green hill under a blue sky", 3),
]


def ask(prompt):
    body = json.dumps({"model": "system", "messages": [{"role": "user", "content": prompt}], "max_tokens": 2000, "stream": False}).encode()
    req = urllib.request.Request("http://127.0.0.1:1976/v1/chat/completions", body, {"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=240) as r:
        d = json.load(r)
    ch = d["choices"][0]
    return ch["message"].get("content") or "", ch.get("finish_reason"), d.get("usage", {}).get("completion_tokens"), round(time.time() - t0)


def main():
    os.makedirs(OUT, exist_ok=True)
    rows = []
    for key, prompt, n in PROMPTS:
        for t in range(n):
            text, fin, toks, secs = ask(prompt)
            base = f"{OUT}/{key}_{t}"
            open(base + ".txt", "w").write(text)
            m = re.search(r"<svg[\s\S]*?</svg>", text, re.I)
            row = {"prompt": key, "harness": "no_agent", "trial": t, "secs": secs, "finish": fin, "completion_tokens": toks,
                   "file_written": bool(m), "valid_svg": False, "shapes": 0, "rendered": False, "png": ""}
            if m:
                open(base + ".svg", "w").write(m.group(0))
                try:
                    root = ET.fromstring(m.group(0))
                    row["valid_svg"] = root.tag.endswith("svg")
                    row["shapes"] = sum(1 for e in root.iter() if e.tag.split("}")[-1] in SHAPES)
                except ET.ParseError:
                    pass
                r = subprocess.run(["rsvg-convert", "-w", "480", base + ".svg", "-o", base + ".png"], capture_output=True, text=True)
                row["rendered"] = r.returncode == 0
                row["png"] = base + ".png" if row["rendered"] else ""
            rows.append(row)
            open(f"{OUT}/results.jsonl", "a").write(json.dumps(row) + "\n")
            ok = row["valid_svg"] and row["rendered"] and row["shapes"] >= 3
            print(f"{'OK ' if ok else 'BAD'} {key}[{t}] shapes={row['shapes']} tokens={toks} finish={fin} {secs}s", flush=True)
    for key, _, n in PROMPTS:
        sub = [r for r in rows if r["prompt"] == key]
        print(f"  {key:14s} no agent: drawing {sum(r['valid_svg'] and r['rendered'] and r['shapes'] >= 3 for r in sub)}/{len(sub)}")
    for key, _, n in PROMPTS:
        items = [{"label": f"No agent #{r['trial'] + 1}  ({r['shapes']} shapes, {r['secs']}s)", "png": r["png"], "missing": "no drawing"}
                 for r in rows if r["prompt"] == key]
        json.dump(items, open(f"{OUT}/sheet_{key}.json", "w"), indent=1)


if __name__ == "__main__":
    main()
