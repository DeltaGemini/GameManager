"""Draw GameManager's icon and make the files that use it, in gamemanager/static/app-icons/.

It's RetroManager's sibling: the same night sky and square stars, but a game
controller instead of a cartridge, in cyan-to-purple instead of orange-to-purple
(so the two tell apart side by side in a tab bar), with "GM" on its label in the
same block letters. Shapes alone: no font and nobody's artwork.

    icon.svg              the full icon (home screens, the manifest)
    favicon.svg           the browser tab's: the header's controller and GM (base.html), in the default
                          Midnight theme's colours
    icon-192.png, icon-512.png, apple-touch-icon.png (180, no transparency)
    favicon.ico           48 px with GM; 32 and 16 px a simplified glyph (no letters)

Run after changing the drawing:  python scripts/make_icon.py
The .png files need rsvg-convert, or Node with Playwright (and its Chromium);
the .ico needs Pillow. tests/test_web.py fails if the .svg files are out of date.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "gamemanager" / "static" / "app-icons"

G = ["01111", "10000", "10000", "10011", "10001", "10001", "01111"]
M = ["10001", "11011", "10101", "10101", "10001", "10001", "10001"]

# The controller: a wide body with a grip on each side, centred on the square
BODY = (
    "M170 136 H342 C398 136 428 166 440 226 L460 326 C468 368 442 390 412 380 "
    "C390 374 376 356 360 332 L344 306 H168 L152 332 C136 356 122 374 100 380 "
    "C70 390 44 368 52 326 L72 226 C84 166 114 136 170 136 Z"
)


def letters(left: float, top: float, cell: float) -> str:
    """ "GM" in blocks: each filled square a little wide, so the strokes are heavy."""
    out = []
    for i, letter in enumerate((G, M)):
        for row, line in enumerate(letter):
            for col, on in enumerate(line):
                if on == "1":
                    out.append(
                        f'<rect x="{left + (i * 6.4 + col) * cell:.1f}" y="{top + row * cell:.1f}" '
                        f'width="{cell * 1.45:.1f}" height="{cell + 0.4:.1f}"/>'
                    )
    return "".join(out)


def icon() -> str:
    """The full icon, for home screens and the manifest."""
    behind = f'''<rect width="512" height="512" fill="url(#night)"/>
  <rect width="512" height="512" fill="url(#glow)"/>
  <!-- Stars, as squares -->
  <g fill="#fff"><rect x="66" y="78" width="10" height="10" opacity="0.7"/><rect x="432" y="96" width="8" height="8" opacity="0.5"/><rect x="88" y="430" width="8" height="8" opacity="0.45"/><rect x="418" y="424" width="10" height="10" opacity="0.6"/><rect x="250" y="44" width="7" height="7" opacity="0.4"/></g>
  <!-- Its shadow -->
  <path d="{BODY}" transform="translate(0 14)" fill="#000" opacity="0.35"/>'''
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-label="GameManager">
  <!-- GameManager's icon (scripts/make_icon.py): a controller, with GM in RetroManager's block letters -->
  <defs>
    <linearGradient id="night" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#1b2150"/><stop offset="1" stop-color="#070a1c"/></linearGradient>
    <radialGradient id="glow" cx="0.5" cy="0.47" r="0.5"><stop offset="0" stop-color="#3fc8ff" stop-opacity="0.5"/><stop offset="0.6" stop-color="#6a4fe0" stop-opacity="0.16"/><stop offset="1" stop-color="#6a4fe0" stop-opacity="0"/></radialGradient>
    <linearGradient id="shell" gradientUnits="userSpaceOnUse" x1="60" y1="136" x2="452" y2="390"><stop offset="0" stop-color="#22d3ee"/><stop offset="0.5" stop-color="#4f6dff"/><stop offset="1" stop-color="#9a3bd6"/></linearGradient>
    <linearGradient id="ink" gradientUnits="userSpaceOnUse" x1="206" y1="180" x2="306" y2="240"><stop offset="0" stop-color="#bff6ff"/><stop offset="0.5" stop-color="#ffffff"/><stop offset="1" stop-color="#e9c8ff"/></linearGradient>
    <clipPath id="in"><path d="{BODY}"/></clipPath>
  </defs>
  {behind}
  <path d="{BODY}" fill="url(#shell)"/>
  <g clip-path="url(#in)">
    <!-- Light across it, and shade along the bottom -->
    <path d="M40 136 H250 L170 400 H40 Z" fill="#fff" opacity="0.13"/>
    <rect x="40" y="290" width="432" height="110" fill="#000" opacity="0.16"/>
  </g>
  <!-- The d-pad -->
  <path d="M130 186 H162 V218 H194 V250 H162 V282 H130 V250 H98 V218 H130 Z" fill="#0b0f2a"/>
  <!-- The four buttons -->
  <circle cx="380" cy="198" r="17" fill="#ffd27a"/><circle cx="414" cy="234" r="17" fill="#ff6a9a"/>
  <circle cx="346" cy="234" r="17" fill="#7cf0c8"/><circle cx="380" cy="270" r="17" fill="#e9c8ff"/>
  <!-- The label -->
  <rect x="204" y="176" width="104" height="76" rx="10" fill="#0b0f2a"/>
  <rect x="204" y="176" width="104" height="76" rx="10" fill="none" stroke="#fff" stroke-opacity="0.22" stroke-width="3"/>
  <g fill="url(#ink)">{letters(212.5, 187.5, 7.5)}</g>
</svg>
'''


def header_logo() -> str:
    """The header logo (templates/base.html): the icon's controller and GM, in the theme's own colours."""
    return (
        f'<svg class="rm-logo" viewBox="40 124 432 272" aria-hidden="true">'
        f'<path d="{BODY}" class="logo-fg"></path>'
        '<path d="M130 186 H162 V218 H194 V250 H162 V282 H130 V250 H98 V218 H130 Z" class="logo-bg"></path>'
        '<circle cx="380" cy="198" r="17" class="logo-bg"></circle><circle cx="414" cy="234" r="17" class="logo-bg"></circle>'
        '<circle cx="346" cy="234" r="17" class="logo-bg"></circle><circle cx="380" cy="270" r="17" class="logo-bg"></circle>'
        '<rect x="204" y="176" width="104" height="76" rx="10" class="logo-bg"></rect>'
        f'<g class="logo-fg">{letters(212.5, 187.5, 7.5)}</g></svg>'
    )


# The tab's icon: the header logo's controller in Midnight's colours on a rounded tile
TAB_BG, TAB_FG, TAB_INK = "#14194f", "#ff6b9d", "#0b0f2a"  # Midnight's --bg-tertiary, --accent-pink
TAB_SIZES = (48, 32, 16)


def tab_icon(lettered: bool = True) -> str:
    """The browser tab's icon: the header logo (controller, buttons, GM label) on a square tile.

    `lettered=False` is the simplified glyph for 32 and 16 px: the same controller with a plain
    label, since the block letters turn to mush that small.
    """
    label = f'<g fill="{TAB_FG}">{letters(212.5, 187.5, 7.5)}</g>' if lettered else ""
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-label="GameManager">
  <!-- GameManager's tab icon (scripts/make_icon.py): the header's controller and GM -->
  <rect width="512" height="512" rx="88" fill="{TAB_BG}"/>
  <g transform="translate(256 256) scale(1.08) translate(-256 -260)">
    <path d="{BODY}" fill="{TAB_FG}"/>
    <g fill="{TAB_INK}">
      <path d="M130 186 H162 V218 H194 V250 H162 V282 H130 V250 H98 V218 H130 Z"/>
      <circle cx="380" cy="198" r="17"/><circle cx="414" cy="234" r="17"/>
      <circle cx="346" cy="234" r="17"/><circle cx="380" cy="270" r="17"/>
      <rect x="204" y="176" width="104" height="76" rx="10"/>
    </g>
    {label}
  </g>
</svg>
'''


def render(svg: Path, size: int, out: Path, background: str | None = None) -> None:
    """One .png of `svg` at `size`, with rsvg-convert or else Chromium through Node Playwright."""
    if shutil.which("rsvg-convert"):
        cmd = ["rsvg-convert", "-w", str(size), "-h", str(size), str(svg), "-o", str(out)]
        if background:
            cmd[1:1] = ["-b", background]
        subprocess.run(cmd, check=True)
        return
    js = """
const { chromium } = require('playwright');
const [svg, size, out, bg] = JSON.parse(process.argv[1]);
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: size, height: size } });
  const body = `<html><body style="margin:0;background:${bg || 'transparent'}">` +
    `<img src="data:image/svg+xml;base64,${Buffer.from(require('fs').readFileSync(svg)).toString('base64')}" width="${size}" height="${size}" style="display:block"></body></html>`;
  await p.setContent(body);
  await p.screenshot({ path: out, omitBackground: !bg });
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
"""
    subprocess.run(["node", "-e", js, json.dumps([str(svg), size, str(out), background])], check=True)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "icon.svg").write_text(icon(), encoding="utf-8")
    (OUT / "favicon.svg").write_text(tab_icon(), encoding="utf-8")
    print(f"Wrote {OUT / 'icon.svg'} and favicon.svg")
    try:
        for size in (192, 512):
            render(OUT / "icon.svg", size, OUT / f"icon-{size}.png")
        render(OUT / "icon.svg", 180, OUT / "apple-touch-icon.png", background="#0a0e27")
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            simple = Path(tmp) / "simple.svg"
            simple.write_text(tab_icon(lettered=False), encoding="utf-8")
            sizes = []
            for n in TAB_SIZES:
                png = Path(tmp) / f"tab-{n}.png"
                render(OUT / "favicon.svg" if n == 48 else simple, n, png)
                sizes.append(Image.open(png).convert("RGBA"))
        buf = io.BytesIO()
        sizes[0].save(buf, format="ICO", sizes=[(48, 48), (32, 32), (16, 16)], append_images=sizes[1:])
        (OUT / "favicon.ico").write_bytes(buf.getvalue())
    except (OSError, subprocess.CalledProcessError, ImportError) as exc:
        print(f"The .png and .ico files weren't made: {exc}")
        return 1
    print("Made icon-192.png, icon-512.png, apple-touch-icon.png and favicon.ico")
    return 0


if __name__ == "__main__":
    sys.exit(main())
