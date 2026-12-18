"""Derive the dark artboards from the light ones by swapping theme tokens.

Only UI-token colours are remapped. The "artwork" palette — the paper of a
scanned label, a document page render, a photo thumbnail — is deliberately
disjoint from the token palette and is left untouched: a photograph of a
paper label is light in both themes.
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent

# light -> dark, applied in ONE pass so nothing cascades
TOKENS = {
    # surfaces
    "#f4f2ee": "#1a1918",   # paper / page ground  (and ink-on-dark-pill, which inverts correctly)
    "#ebe8e2": "#302e2b",   # sunk
    "#e0ddd6": "#35332f",   # line
    "#f0ede7": "#2c2a28",   # line soft / chip ground
    "#f2eee6": "#2c2a28",
    "#e6e2da": "#141312",   # document-viewer backdrop
    "#dad5cb": "#2c2a28",
    "#e3ded4": "#3a3733",   # avatar ground
    # ink
    "#1b1d1f": "#f0ede7",
    "#55595e": "#c4c0b8",
    "#6b6f74": "#aaa59d",
    "#83878c": "#96918a",
    "#9b9fa4": "#8a8680",
    "#a3a7ac": "#77736d",
    "#b4b8bd": "#6b6862",
    "#c9ccd1": "#565350",
    # WCAG retune used by app/static/css/v2.css. Body text clears 4.5:1 on
    # paper / dark surface; disabled clears 3:1. Kept after the original
    # pairs so existing light artboards still convert.
    "#5c6268": "#9c978f",   # muted
    "#62686e": "#948f87",   # tab inactive
    "#666c72": "#908b83",   # faint
    "#7e858c": "#74716c",   # disabled
    "#d7d3cb": "#3d3a36",
    # accent
    "#2f5d7c": "#7fb0d1",
    "#1f4358": "#a8cbe3",
    "#eef4f8": "#1e2b33",
    "#dbe7ef": "#2c3f4b",
    "#4a7391": "#8fb9d6",
    "#6b8fa8": "#8fb9d6",
    "#d5e1e9": "#32424c",
    # matched
    "#2f7a52": "#57b183",
    "#eff6f2": "#1b2a22",
    "#cfe4d8": "#2a4436",
    # needs attention
    "#a8620f": "#d99a4e",
    "#fdf8f1": "#2e2418",
    "#ecd9bf": "#4a3a24",
    "#d8c3a0": "#4a3a24",
    "#8f6a3a": "#c9a271",
    # expired
    "#b0332e": "#e8756e",
    "#fdf5f4": "#2e1d1c",
    "#e8cdcb": "#4d2f2d",
    "#8f2622": "#f09a94",
    "#8f5250": "#d1a19d",
    "#a8706e": "#b8827e",
}

RGBA = {
    # Icon-button fill. A 6% black wash disappears on the dark ground, so the
    # dark theme keeps a light wash instead of dropping the fill.
    "rgba(27, 29, 31, 0.06)": "rgba(240, 237, 231, 0.12)",
    "rgba(27, 29, 31, 0.28)": "rgba(0, 0, 0, 0.55)",
    "rgba(27, 29, 31, 0.12)": "rgba(0, 0, 0, 0.5)",
    "rgba(47, 122, 82, 0.08)": "rgba(87, 177, 131, 0.16)",
    "rgba(168, 98, 15, 0.14)": "rgba(217, 154, 78, 0.2)",
    "rgba(168, 98, 15, 0.18)": "rgba(217, 154, 78, 0.25)",
    "rgba(47, 93, 124, 0.07)": "rgba(127, 176, 209, 0.14)",
}

SURFACE = "#232220"      # what a white card becomes
ON_ACCENT = "#1a1918"    # ink that sits on a filled accent/status control

HEX = re.compile(r"#[0-9a-fA-F]{6}")


def convert_line(line: str) -> str:
    # #ffffff has two jobs in the light files: it is the card surface, and it is
    # the ink printed on a filled button or badge. They invert in opposite
    # directions, so resolve it by context before the generic pass.
    if line.lstrip().startswith("<circle"):
        # chart markers punch out of the card they sit on
        line = line.replace("#ffffff", SURFACE)
    else:
        line = line.replace("color: #ffffff", f"color: {ON_ACCENT}")
        line = line.replace('stroke="#ffffff"', f'stroke="{ON_ACCENT}"')
        line = line.replace('fill="#ffffff"', f'fill="{ON_ACCENT}"')
        line = line.replace("#ffffff", SURFACE)

    for old, new in RGBA.items():
        line = line.replace(old, new)

    return HEX.sub(lambda m: TOKENS.get(m.group(0).lower(), m.group(0)), line)


def main(names):
    for name in names:
        src = HERE / f"{name}.dc.html"
        dst = HERE / f"Dark{name}.dc.html"
        out = "".join(convert_line(line) for line in src.read_text(encoding="utf-8").splitlines(keepends=True))
        dst.write_text(out, encoding="utf-8")
        print(f"{src.name} -> {dst.name}")


if __name__ == "__main__":
    main(sys.argv[1:])
