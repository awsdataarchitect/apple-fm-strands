"""Objective checks on the drawings, read from the SVG source (no judgement involved).

  sun:      a yellow circle or ellipse, something blue, something green (fill colours, gradients resolved to their first stop)
  pelican:  how many shapes, whether the file contains <text> (the subject written out instead of drawn), and how many
            circles or ellipses there are (a bicycle needs at least two wheels)

  python3 -I svg_checklist.py            # prints a table per prompt and harness, and writes runs/final-creative-checklist.json
"""
import colorsys, json, os, re
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.abspath(__file__))
NAMED = {"yellow": "#ffff00", "gold": "#ffd700", "orange": "#ffa500", "blue": "#0000ff", "skyblue": "#87ceeb", "lightblue": "#add8e6",
         "deepskyblue": "#00bfff", "steelblue": "#4682b4", "royalblue": "#4169e1", "dodgerblue": "#1e90ff", "navy": "#000080", "cyan": "#00ffff",
         "green": "#008000", "darkgreen": "#006400", "forestgreen": "#228b22", "limegreen": "#32cd32", "lime": "#00ff00", "olive": "#808000",
         "seagreen": "#2e8b57", "lightgreen": "#90ee90", "yellowgreen": "#9acd32", "greenyellow": "#adff2f", "khaki": "#f0e68c", "lightyellow": "#ffffe0"}


def to_rgb(c):
    c = (c or "").strip().lower()
    c = NAMED.get(c, c)
    m = re.fullmatch(r"#([0-9a-f]{3})", c)
    if m:
        c = "#" + "".join(ch * 2 for ch in m.group(1))
    m = re.fullmatch(r"#([0-9a-f]{6})", c)
    if m:
        return tuple(int(m.group(1)[i:i + 2], 16) / 255 for i in (0, 2, 4))
    m = re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", c)
    return tuple(int(x) / 255 for x in m.groups()) if m else None


def family(rgb):
    if not rgb:
        return None
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    if s < 0.25 or v < 0.2:
        return None
    h *= 360
    if 40 <= h <= 65:
        return "yellow"
    if 20 <= h < 40:
        return "orange"
    if 75 <= h <= 165:
        return "green"
    if 175 <= h <= 260:
        return "blue"
    return None


def analyse(path):
    root = ET.parse(path).getroot()
    tag = lambda e: e.tag.split("}")[-1]
    grads = {}
    for e in root.iter():
        if tag(e) in ("linearGradient", "radialGradient") and e.get("id"):
            stops = [s for s in e if tag(s) == "stop"]
            if stops:
                grads[e.get("id")] = stops[0].get("stop-color") or re.sub(r".*stop-color:\s*([^;]+).*", r"\1", stops[0].get("style") or "")
    fams, disc = set(), False
    circles = 0
    for e in root.iter():
        t = tag(e)
        if t in ("circle", "ellipse"):
            circles += 1
        fill = e.get("fill") or re.sub(r".*fill:\s*([^;]+).*", r"\1", e.get("style") or "") if (e.get("fill") or "fill:" in (e.get("style") or "")) else None
        m = re.match(r"url\(#([^)]+)\)", fill or "")
        if m:
            fill = grads.get(m.group(1))
        f = family(to_rgb(fill))
        if f:
            fams.add(f)
            if t in ("circle", "ellipse") and f == "yellow":
                disc = True
    shapes = sum(1 for e in root.iter() if tag(e) in ("circle", "ellipse", "path", "rect", "line", "polygon", "polyline"))
    return {"yellow_disc": disc, "blue": "blue" in fams, "green": "green" in fams, "has_text": any(tag(e) == "text" for e in root.iter()),
            "circles": circles, "shapes": shapes}


def main():
    rows = []
    for run, harn_key in (("final-creative", None), ("final-creative-direct", None)):
        for l in open(f"{ROOT}/runs/{run}/results.jsonl"):
            r = json.loads(l)
            svg = (r["png"] or "")[:-4] + ".svg"
            if r["png"] and os.path.exists(svg):
                rows.append({"prompt": r["prompt"], "harness": r["harness"], "trial": r["trial"], **analyse(svg)})
    json.dump(rows, open(f"{ROOT}/runs/final-creative-checklist.json", "w"), indent=1)
    for prompt in ("sun_code", "pelican_code"):
        print(f"\n{prompt}")
        for h in ("strands_cli", "strands_py", "strands_rs", "no_agent"):
            sub = [r for r in rows if r["prompt"] == prompt and r["harness"] == h]
            if not sub:
                continue
            if prompt == "sun_code":
                full = sum(r["yellow_disc"] and r["blue"] and r["green"] for r in sub)
                print(f"  {h:12s} rendered {len(sub)}: yellow disc {sum(r['yellow_disc'] for r in sub)}, blue {sum(r['blue'] for r in sub)}, green {sum(r['green'] for r in sub)}, all three {full}")
            else:
                print(f"  {h:12s} rendered {len(sub)}: with <text> {sum(r['has_text'] for r in sub)}, two or more circles {sum(r['circles'] >= 2 for r in sub)}, median shapes {sorted(r['shapes'] for r in sub)[len(sub) // 2]}")


if __name__ == "__main__":
    main()
