"""Put rendered PNGs side by side with a label under each, so every attempt can be looked at in one picture.

  uv run --no-project --with pillow python -I contact_sheet.py manifest.json out.png [cols] [cell_px]

manifest.json is a list of {"label": "...", "png": "/path/to/file.png"}; a missing png is drawn as a grey box that
says so (a failed attempt stays visible instead of disappearing from the sheet).
"""
import json, os, sys
from PIL import Image, ImageDraw, ImageFont

manifest = json.load(open(sys.argv[1]))
out = sys.argv[2]
cols = int(sys.argv[3]) if len(sys.argv) > 3 else 3
cell = int(sys.argv[4]) if len(sys.argv) > 4 else 360
label_h = 34
rows = (len(manifest) + cols - 1) // cols
sheet = Image.new("RGB", (cols * cell, rows * (cell + label_h)), "white")
draw = ImageDraw.Draw(sheet)
try:
    font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 15)
except OSError:
    font = ImageFont.load_default()
for n, item in enumerate(manifest):
    cx, cy = (n % cols) * cell, (n // cols) * (cell + label_h)
    path = item.get("png")
    if path and os.path.exists(path):
        im = Image.open(path).convert("RGBA")
        bg = Image.new("RGBA", im.size, "white")
        bg.alpha_composite(im)  # transparent SVG backgrounds show as white, as in a browser
        im = bg.convert("RGB")
        im.thumbnail((cell - 8, cell - 8))
        sheet.paste(im, (cx + (cell - im.width) // 2, cy + (cell - im.height) // 2))
    else:
        draw.rectangle([cx + 4, cy + 4, cx + cell - 4, cy + cell - 4], fill=(235, 235, 235))
        draw.text((cx + 14, cy + cell // 2 - 8), item.get("missing", "no image"), fill=(90, 90, 90), font=font)
    draw.rectangle([cx, cy, cx + cell - 1, cy + cell + label_h - 1], outline=(190, 190, 190))
    draw.text((cx + 8, cy + cell + 8), item["label"][:48], fill=(20, 20, 20), font=font)
sheet.save(out)
print(out, sheet.size)
