#!/usr/bin/env python3
"""Draws every diagram in diagrams/src/*.json to an SVG, then renders a PNG preview with headless Chrome.

Usage:
  python3 tools/build_diagrams.py build      draw SVG and PNG for every source file
  python3 tools/build_diagrams.py check      confirm layout and render (exit 1 on a problem)

A source file lists boxes ("nodes") and arrows ("edges"). Edit the numbers to move a box.
Optional per-arrow label nudges: "lx" and "ly" shift the label sideways and up or down.
Optional "notes": [{"text", "x", "y"}] adds a bold caption, used to group boxes.

The check has two parts:
  layout  no box overlaps another, no arrow crosses another, no label sits on a box or on another arrow
  render  every box is visible in the PNG and the legend strip at the bottom is painted
"""
import json, os, subprocess, sys, tempfile, shutil
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "diagrams", "src")
OUT = os.path.join(ROOT, "diagrams")
SCALE = 2
def find_chrome():
    """Finds a Chrome or Chromium to render with. Set the CHROME environment variable to choose one."""
    for c in (os.environ.get("CHROME", ""), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if c and (os.path.isfile(c) or shutil.which(c)): return c
    sys.exit("Could not find Chrome or Chromium. Install one, or set the CHROME environment variable to its path.")

# One distinct colour pair per kind of box. Text is always near-black for contrast.
KINDS = {
    "person":   ("#DBEAFE", "#1D4ED8", "Person or device"),
    "app":      ("#CCFBF1", "#0F766E", "Application or service"),
    "data":     ("#FEF3C7", "#B45309", "Stored data"),
    "control":  ("#EDE9FE", "#6D28D9", "Security or control step"),
    "external": ("#E5E7EB", "#374151", "Outside provider"),
}
FONT = "Helvetica Neue, Helvetica, Arial, sans-serif"
CHAR_W = 6.6  # rough width of one 12px label character


def hex_rgb(h): return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def clip(c, other, hw, hh):
    """Point where the line from centre c towards other leaves a box of half-size hw, hh."""
    dx, dy = other[0] - c[0], other[1] - c[1]
    if dx == 0 and dy == 0: return c
    t = min(hw / abs(dx) if dx else 1e9, hh / abs(dy) if dy else 1e9)
    return (c[0] + dx * t, c[1] + dy * t)


def geometry(spec):
    """Returns (segments, labels): each segment is (edge, p1, p2), each label is (edge, x0, y0, x1, y1)."""
    nodes = {n["id"]: n for n in spec["nodes"]}
    segs, labels = [], []
    for e in spec["edges"]:
        a, b = nodes[e["from"]], nodes[e["to"]]
        ca = (a["x"] + a["w"] / 2, a["y"] + a["h"] / 2); cb = (b["x"] + b["w"] / 2, b["y"] + b["h"] / 2)
        p1 = clip(ca, cb, a["w"] / 2 + 2, a["h"] / 2 + 2); p2 = clip(cb, ca, b["w"] / 2 + 6, b["h"] / 2 + 6)
        segs.append((e, p1, p2))
        if e.get("label"):
            mx = (p1[0] + p2[0]) / 2 + e.get("lx", 0); my = (p1[1] + p2[1]) / 2 + e.get("ly", -8)
            w = CHAR_W * len(e["label"]) + 6
            labels.append((e, mx - w / 2, my - 12, mx + w / 2, my + 4, mx, my))
    return segs, labels


def draw(spec):
    W, H = spec["width"], spec["height"]
    segs, labels = geometry(spec)
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="{FONT}">',
         f'<title>{escape(spec["title"])}</title>',
         '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
         '<path d="M0,0 L10,5 L0,10 z" fill="#374151"/></marker></defs>',
         f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>',
         f'<text x="40" y="38" font-size="22" font-weight="700" fill="#111827">{escape(spec["title"])}</text>',
         f'<text x="40" y="60" font-size="13" fill="#4B5563">{escape(spec.get("subtitle", ""))}</text>']
    for e, p1, p2 in segs:
        dash = ' stroke-dasharray="6 4"' if e.get("dashed") else ""
        s.append(f'<line x1="{p1[0]:.1f}" y1="{p1[1]:.1f}" x2="{p2[0]:.1f}" y2="{p2[1]:.1f}" stroke="#374151" stroke-width="1.8"{dash} marker-end="url(#arrow)"/>')
    used = []
    for n in spec["nodes"]:
        fill, stroke, _ = KINDS[n["kind"]]
        if n["kind"] not in used: used.append(n["kind"])
        s.append(f'<rect x="{n["x"]}" y="{n["y"]}" width="{n["w"]}" height="{n["h"]}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
        lines = n["label"].split("\n"); lh = 16
        y0 = n["y"] + n["h"] / 2 - (len(lines) - 1) * lh / 2 + 4.5
        for i, ln in enumerate(lines):
            weight = "700" if i == 0 else "400"
            s.append(f'<text x="{n["x"] + n["w"] / 2}" y="{y0 + i * lh:.1f}" font-size="13" font-weight="{weight}" text-anchor="middle" fill="#111827">{escape(ln)}</text>')
    for e, x0, y0, x1, y1, mx, my in labels:  # labels last, so no box can cover one
        s.append(f'<text x="{mx:.1f}" y="{my:.1f}" font-size="12" text-anchor="middle" fill="#1F2937" stroke="#FFFFFF" stroke-width="4" paint-order="stroke" stroke-linejoin="round">{escape(e["label"])}</text>')
    for note in spec.get("notes", []):  # plain captions that group the boxes
        s.append(f'<text x="{note["x"]}" y="{note["y"]}" font-size="13" font-weight="700" letter-spacing="0.6" fill="#4B5563">{escape(note["text"])}</text>')
    x = 40
    for k in used:
        fill, stroke, name = KINDS[k]
        s.append(f'<rect x="{x}" y="{H - 34}" width="16" height="16" rx="4" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
        s.append(f'<text x="{x + 22}" y="{H - 21}" font-size="12" fill="#374151">{escape(name)}</text>')
        x += 22 + len(name) * 7 + 26
    s.append("</svg>")
    return "\n".join(s)


def specs():
    for f in sorted(os.listdir(SRC)):
        if f.endswith(".json"): yield f[:-5], json.load(open(os.path.join(SRC, f)))


def render_png(svg, png, W, H):
    prof = tempfile.mkdtemp(prefix="diagram-chrome-")
    try:
        cmd = [find_chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={prof}",
               f"--force-device-scale-factor={SCALE}", f"--window-size={W},{H}", f"--screenshot={png}", "file://" + svg]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=True)
    finally:
        shutil.rmtree(prof, ignore_errors=True)


def build():
    for name, spec in specs():
        svg = os.path.join(OUT, name + ".svg"); png = os.path.join(OUT, name + ".png")
        open(svg, "w").write(draw(spec) + "\n")
        render_png(svg, png, spec["width"], spec["height"])
        print("built", name)


# ---- checks ----------------------------------------------------------------------------------

def _ccw(a, b, c): return (c[1] - a[1]) * (b[0] - a[0]) > (b[1] - a[1]) * (c[0] - a[0])
def _cross(p1, p2, p3, p4): return _ccw(p1, p3, p4) != _ccw(p2, p3, p4) and _ccw(p1, p2, p3) != _ccw(p1, p2, p4)
def _hits_rect(p1, p2, r):
    for i in range(0, 101):  # sample along the segment
        x = p1[0] + (p2[0] - p1[0]) * i / 100; y = p1[1] + (p2[1] - p1[1]) * i / 100
        if r[0] <= x <= r[2] and r[1] <= y <= r[3]: return True
    return False


def layout_problems(spec):
    bad = []
    W, H = spec["width"], spec["height"]
    ns = spec["nodes"]
    for i, a in enumerate(ns):
        if a["x"] < 0 or a["y"] < 80 or a["x"] + a["w"] > W or a["y"] + a["h"] > H - 44:
            bad.append(f"box {a['id']} leaves the canvas or touches the title or legend")
        for b in ns[i + 1:]:
            if a["x"] < b["x"] + b["w"] + 8 and b["x"] < a["x"] + a["w"] + 8 and a["y"] < b["y"] + b["h"] + 8 and b["y"] < a["y"] + a["h"] + 8:
                bad.append(f"boxes {a['id']} and {b['id']} overlap or touch")
    for n in ns:  # text must fit inside its box
        widest = max((7.0 if i == 0 else 6.2) * len(t) for i, t in enumerate(n["label"].split("\n")))  # bold first line, regular below
        if widest + 20 > n["w"]: bad.append(f"box {n['id']}: text too wide for the box")
    for note in spec.get("notes", []):
        x0, y0, x1, y1 = note["x"], note["y"] - 14, note["x"] + 8.2 * len(note["text"]), note["y"] + 4
        if x1 > W: bad.append(f"caption '{note['text']}' runs off the canvas")
        for n in ns:
            if x0 < n["x"] + n["w"] and n["x"] < x1 and y0 < n["y"] + n["h"] and n["y"] < y1: bad.append(f"caption '{note['text']}' overlaps box {n['id']}")
    segs, labels = geometry(spec)
    for i, (e1, a1, a2) in enumerate(segs):
        for e2, b1, b2 in segs[i + 1:]:
            if _cross(a1, a2, b1, b2): bad.append(f"arrows {e1['from']}>{e1['to']} and {e2['from']}>{e2['to']} cross")
        for n in ns:
            if n["id"] not in (e1["from"], e1["to"]):
                if _hits_rect(a1, a2, (n["x"], n["y"], n["x"] + n["w"], n["y"] + n["h"])): bad.append(f"arrow {e1['from']}>{e1['to']} passes through box {n['id']}")
    for e, x0, y0, x1, y1, _, _ in labels:
        tag = f"label '{e['label']}'"
        if x0 < 0 or x1 > spec["width"]: bad.append(f"{tag} runs off the canvas")
        for n in ns:
            if x0 < n["x"] + n["w"] and n["x"] < x1 and y0 < n["y"] + n["h"] and n["y"] < y1: bad.append(f"{tag} overlaps box {n['id']}")
        for e2, p1, p2 in segs:
            if e2 is not e and _hits_rect(p1, p2, (x0, y0, x1, y1)): bad.append(f"{tag} sits on arrow {e2['from']}>{e2['to']}")
    for e, x0, y0, x1, y1, _, _ in labels:
        for e2, x2, y2, x3, y3, _, _ in labels:
            if e is not e2 and x0 < x3 and x2 < x1 and y0 < y3 and y2 < y1 and id(e) < id(e2): bad.append(f"labels '{e['label']}' and '{e2['label']}' overlap")
    return bad


def render_problems(name, spec, png):
    from PIL import Image
    if not os.path.isfile(png): return [f"no PNG at {png}"]
    im = Image.open(png).convert("RGB")
    if im.size != (spec["width"] * SCALE, spec["height"] * SCALE): return [f"PNG size {im.size}, wanted {(spec['width'] * SCALE, spec['height'] * SCALE)}"]
    miss = []
    for n in spec["nodes"]:  # a pixel just inside each box's top-left corner must be that box's fill colour
        want = hex_rgb(KINDS[n["kind"]][0]); got = im.getpixel(((n["x"] + 14) * SCALE, (n["y"] + 14) * SCALE))
        if max(abs(a - b) for a, b in zip(want, got)) > 4: miss.append(n["id"])
    raw = im.crop((0, im.size[1] - 40 * SCALE, im.size[0], im.size[1])).tobytes()
    painted = sum(1 for i in range(0, len(raw), 3) if raw[i:i + 3] != b"\xff\xff\xff")
    out = [f"box not visible in the PNG: {m}" for m in miss]
    if painted < 200: out.append("legend strip at the bottom is blank (the render may have stopped early)")
    return out


def check(png_override=None):
    bad = 0
    for name, spec in specs():
        problems = layout_problems(spec) + render_problems(name, spec, os.path.join(OUT, (png_override or name) + ".png"))
        if problems:
            bad += 1; print(f"FAIL {name}")
            for p in problems: print("     -", p)
        else: print(f"ok   {name}: {len(spec['nodes'])} boxes, {len(spec['edges'])} arrows, layout clean, render verified")
    return bad


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    if cmd == "build": build()
    elif cmd == "check": sys.exit(1 if check() else 0)
    else: sys.exit("usage: build_diagrams.py build|check")
