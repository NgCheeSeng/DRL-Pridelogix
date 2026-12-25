#!/usr/bin/env python3
"""Render each 1920x1080 HTML slide via headless Chrome, build contact.png, and optionally export PDF."""
import os
import pathlib
import subprocess
import sys
from PIL import Image

CANDIDATES = [
    os.environ.get("CHROME", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
]
CHROME = next((c for c in CANDIDATES if c and pathlib.Path(c).exists()), None)
if not CHROME:
    sys.exit("Chrome/Edge binary not found; set CHROME env variable.")

deck = pathlib.Path(sys.argv[1]).resolve()
n = int(sys.argv[2])
out = pathlib.Path(sys.argv[3]).resolve()
out.mkdir(parents=True, exist_ok=True)
scale = sys.argv[4] if len(sys.argv) > 4 else "1"
pdf_out = pathlib.Path(sys.argv[5]).resolve() if len(sys.argv) > 5 else None

for i in range(1, n + 1):
    png = out / f"slide-{i:02d}.png"
    if png.exists():
        png.unlink()
    res = subprocess.run(
        [
            CHROME,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--virtual-time-budget=4000",
            f"--force-device-scale-factor={scale}",
            f"--screenshot={png}",
            "--window-size=1920,1080",
            deck.as_uri() + f"#{i}",
        ],
        capture_output=True,
        check=False,
    )
    if res.returncode != 0 or not png.exists():
        sys.exit(f"Chrome failed on slide {i} (rc={res.returncode}): {res.stderr.decode(errors='ignore')[:300]}")
    print(png.name, png.stat().st_size, flush=True)

tiles = [Image.open(out / f"slide-{i:02d}.png").convert("RGB") for i in range(1, n + 1)]
tw, th, cols, gap = 480, 270, 4, 10
rows = (n + cols - 1) // cols
sheet = Image.new("RGB", (cols * tw + (cols + 1) * gap, rows * th + (rows + 1) * gap), (200, 205, 212))
for k, t in enumerate(tiles):
    r, c = divmod(k, cols)
    sheet.paste(t.resize((tw, th), Image.LANCZOS), (gap + c * (tw + gap), gap + r * (th + gap)))
sheet.save(out / "contact.png")
print("contact", sheet.size, flush=True)

if pdf_out is not None:
    pdf_out.parent.mkdir(parents=True, exist_ok=True)
    tiles[0].save(pdf_out, "PDF", resolution=144.0, save_all=True, append_images=tiles[1:])
    print("pdf", pdf_out, pdf_out.stat().st_size, flush=True)
