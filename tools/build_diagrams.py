#!/usr/bin/env python3
"""Draws diagram sources (JSON) to SVG and PNG in a chosen visual theme, and checks them.

  python3 tools/build_diagrams.py build [--src DIR] [--out DIR] [--theme FILE]
  python3 tools/build_diagrams.py check [--src DIR] [--out DIR] [--theme FILE]
  python3 tools/build_diagrams.py thumbs [--src DIR] [--out DIR] [--theme FILE] [--size 800x450]

Defaults: sources in diagrams/src, pictures in diagrams, and the theme in diagrams/theme.json when that file exists
(otherwise the plain white look is drawn). A theme is a JSON file (see THEME.md) that restyles the canvas, the panel
frame, the boxes, the arrows, the labels and the legend. The diagram source files never change.

The check has two parts:
  layout  no box overlaps another, no arrow crosses another, no label sits on a box or on another arrow, and the text
          fits its box. Text widths come from the theme's fonts, so a wide mono face is measured as wide.
  render  every box is visible in the PNG, in the theme's own colour, and the bottom strip is painted.
Every PNG is fully opaque (solid background), so it looks the same on GitHub's light and dark themes.
"""
import argparse, copy, json, os, shutil, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from xml.sax.saxutils import escape

SCALE = 2
KIND_NAMES = {"person": "Person or device", "app": "Application or service", "data": "Stored data",
              "control": "Security or control step", "external": "Outside provider"}

DEFAULT_THEME = {
    "name": "current",
    "font": {"sans": "Helvetica Neue, Helvetica, Arial, sans-serif", "mono": "Menlo, ui-monospace, monospace"},
    "canvas": {"bg": "#FFFFFF", "grid": None, "decor": ""},
    "tag": {"show": False, "font": "mono", "size": 10, "fill": "#4B5563", "tracking": 2.4, "caps": True, "prefix": "// "},
    "title": {"font": "sans", "size": 22, "weight": 700, "fill": "#111827", "caps": False, "tracking": 0},
    "subtitle": {"font": "sans", "size": 13, "weight": 400, "fill": "#4B5563", "caps": False, "tracking": 0},
    "panel": {"show": False, "inset": 14, "stroke": "#CBD5E1", "width": 1, "fill": "none", "corner": 13, "cornerStroke": "#94A3B8", "cornerWidth": 1.5, "glow": 0},
    "node": {"radius": 10, "width": 2, "font": "sans", "size": 13, "weight": 700, "fill": "#111827", "caps": False, "tracking": 0,
             "subFont": "sans", "subSize": 13, "subFill": "#111827", "subCaps": False, "marks": 0, "marksStroke": "#111827", "glow": 0},
    "kinds": {"person": {"fill": "#DBEAFE", "stroke": "#1D4ED8"}, "app": {"fill": "#CCFBF1", "stroke": "#0F766E"},
              "data": {"fill": "#FEF3C7", "stroke": "#B45309"}, "control": {"fill": "#EDE9FE", "stroke": "#6D28D9"},
              "external": {"fill": "#E5E7EB", "stroke": "#374151"}},
    "edge": {"stroke": "#374151", "width": 1.8, "dash": "6 4"},
    "edgeLabel": {"font": "sans", "size": 12, "weight": 400, "fill": "#1F2937", "caps": False, "tracking": 0},
    "note": {"font": "sans", "size": 13, "weight": 700, "fill": "#4B5563", "caps": True, "tracking": 0.6},
    "legend": {"font": "sans", "size": 12, "fill": "#374151", "caps": False, "tracking": 0, "swatch": 16, "radius": 4},
}


def deep(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        out[k] = deep(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_theme(path):
    return deep(DEFAULT_THEME, json.load(open(path)) if path else {})


def fam(theme, which): return theme["font"]["mono" if which == "mono" else "sans"]


def tw(text, st, bold=False, theme=None, mono=None):
    """Estimated width of a text run in px. Mono faces are wide, capitals are wider, tracking adds per letter."""
    is_mono = (st.get("font") == "mono") if mono is None else mono
    per = 0.62 if is_mono else (0.62 if st.get("caps") else 0.47)
    if bold or st.get("weight", 400) >= 600: per *= 1.12 if not is_mono else 1.0
    return len(text) * (st["size"] * per + st.get("tracking", 0)) + 2


def txt(x, y, text, st, theme, anchor="start", extra=""):
    s = text.upper() if st.get("caps") else text
    track = f' letter-spacing="{st["tracking"]}"' if st.get("tracking") else ""
    return (f'<text x="{x}" y="{y}" font-family="{escape(fam(theme, st.get("font")), {chr(34): "&quot;"})}" font-size="{st["size"]}" '
            f'font-weight="{st.get("weight", 400)}" fill="{st["fill"]}" text-anchor="{anchor}"{track}{extra}>{escape(s)}</text>')


def node_scale(n, theme):
    """How much a box's text must shrink to fit (1.0 = none, never below 0.8)."""
    nd = theme["node"]; lines = n["label"].split("\n")
    first = {"font": nd["font"], "size": nd["size"], "weight": nd["weight"], "caps": nd["caps"], "tracking": nd["tracking"]}
    sub = {"font": nd["subFont"], "size": nd["subSize"], "weight": 400, "caps": nd["subCaps"], "tracking": nd.get("subTracking", 0)}
    widest = max(tw(t, first if i == 0 else sub, theme=theme) for i, t in enumerate(lines))
    return widest, max(0.8, min(1.0, (n["w"] - 20) / widest))


def clip(c, other, hw, hh):
    dx, dy = other[0] - c[0], other[1] - c[1]
    if dx == 0 and dy == 0: return c
    t = min(hw / abs(dx) if dx else 1e9, hh / abs(dy) if dy else 1e9)
    return (c[0] + dx * t, c[1] + dy * t)


def _rect_clear(spec, segs, labels, me, r, own_edge_ok):
    """True if a label rectangle r touches no box, no other arrow (and not its own, when asked), no other label, and stays on the canvas."""
    x0, y0, x1, y1 = r
    if x0 < 0 or x1 > spec["width"] or y0 < 80 or y1 > spec["height"] - (40 if spec.get("legend", True) else 6): return False
    for n in spec["nodes"]:
        if x0 < n["x"] + n["w"] + 3 and n["x"] - 3 < x1 and y0 < n["y"] + n["h"] + 3 and n["y"] - 3 < y1: return False
    for e2, a, c in segs:
        if (e2 is not me or not own_edge_ok) and _hits_rect(a, c, (x0 - 3, y0 - 3, x1 + 3, y1 + 3)): return False
    for l in labels:
        if l[0] is not me and x0 < l[3] and l[1] < x1 and y0 < l[4] and l[2] < y1: return False
    return True


def geometry(spec, theme):
    """Arrow end points, and a position for every label. A label that would touch something is moved to the nearest clear spot."""
    nodes = {n["id"]: n for n in spec["nodes"]}
    segs, labels = [], []
    lab = theme["edgeLabel"]
    for e in spec["edges"]:
        a, b = nodes[e["from"]], nodes[e["to"]]
        ca = (a["x"] + a["w"] / 2, a["y"] + a["h"] / 2); cb = (b["x"] + b["w"] / 2, b["y"] + b["h"] / 2)
        p1 = clip(ca, cb, a["w"] / 2 + 2, a["h"] / 2 + 2); p2 = clip(cb, ca, b["w"] / 2 + 6, b["h"] / 2 + 6)
        segs.append((e, p1, p2))
    for e, p1, p2 in segs:
        if not e.get("label"): continue
        mx0 = (p1[0] + p2[0]) / 2; my0 = (p1[1] + p2[1]) / 2; w = tw(e["label"], lab, theme=theme) + 6
        def rect(dx, dy): return (mx0 + dx - w / 2, my0 + dy - lab["size"], mx0 + dx + w / 2, my0 + dy + 4)
        dx, dy = e.get("lx", 0), e.get("ly", -8)
        if not _rect_clear(spec, segs, labels + [(e, *rect(dx, dy))], e, rect(dx, dy), False):
            best = None
            for ddx in range(-220, 221, 4):
                for ddy in range(-90, 91, 4):
                    if _rect_clear(spec, segs, labels, e, rect(ddx, ddy), False):
                        d = (ddx - dx) ** 2 + (ddy - dy) ** 2
                        if best is None or d < best[0]: best = (d, ddx, ddy)
            if best: dx, dy = best[1], best[2]
        r = rect(dx, dy); labels.append((e, r[0], r[1], r[2], r[3], mx0 + dx, my0 + dy))
    return segs, labels


def legend_total(spec, theme, used, ls=1.0):
    lg = theme["legend"]; small = dict(lg, size=lg["size"] * ls, tracking=lg["tracking"] * ls)
    return 40 + sum(lg["swatch"] * ls + 6 + tw(KIND_NAMES[k], small, theme=theme) + 26 * ls for k in used) - 26 * ls


def legend_scale(spec, theme, used):
    """1.0 normally; smaller (never below 0.7) when the legend would run past the right edge."""
    room = spec["width"] - 40
    for ls in (1.0, 0.92, 0.84, 0.77, 0.7):
        if legend_total(spec, theme, used, ls) <= room: return ls
    return 0.7


def defs(theme):
    n, g = theme["node"], theme["panel"]
    glow = max(n["glow"], g["glow"])
    f = (f'<filter id="glow" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="{glow}"/></filter>' if glow else "")
    return (f'<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
            f'<path d="M0,0 L10,5 L0,10 z" fill="{theme["edge"]["stroke"]}"/></marker>{f}</defs>')


def canvas_svg(W, H, theme):
    c = theme["canvas"]; s = [f'<rect width="{W}" height="{H}" fill="{c["bg"]}"/>']
    g = c.get("grid")
    if g:
        step = g["size"]
        s.append(f'<g stroke="{g["color"]}" stroke-width="{g.get("width", 1)}">' +
                 "".join(f'<line x1="{x}" y1="0" x2="{x}" y2="{H}"/>' for x in range(0, W, step)) +
                 "".join(f'<line x1="0" y1="{y}" x2="{W}" y2="{y}"/>' for y in range(0, H, step)) + "</g>")
    if c.get("decor"): s.append(c["decor"].replace("{W}", str(W)).replace("{H}", str(H)))
    p = theme["panel"]
    if p["show"]:
        i = p["inset"]; w, h = W - 2 * i, H - 2 * i
        if p["glow"]: s.append(f'<rect x="{i}" y="{i}" width="{w}" height="{h}" fill="none" stroke="{p["cornerStroke"]}" stroke-width="2" opacity=".5" filter="url(#glow)"/>')
        s.append(f'<rect x="{i}" y="{i}" width="{w}" height="{h}" fill="{p["fill"]}" stroke="{p["stroke"]}" stroke-width="{p["width"]}"/>')
        c2 = p["corner"]
        if c2:
            for (x, y, dx, dy) in ((i, i, 1, 1), (W - i, i, -1, 1), (i, H - i, 1, -1), (W - i, H - i, -1, -1)):
                s.append(f'<path d="M{x},{y + dy * c2} L{x},{y} L{x + dx * c2},{y}" fill="none" stroke="{p["cornerStroke"]}" stroke-width="{p["cornerWidth"]}"/>')
    return "".join(s)


def content(spec, theme, tag=None):
    """Everything that belongs to the diagram itself: heading, arrows, boxes, labels, captions, legend."""
    W, H = spec["width"], spec["height"]
    segs, labels = geometry(spec, theme)
    out = []
    t, st, tg = theme["title"], theme["subtitle"], theme["tag"]
    ty, sy = 38, 60
    tagtext = tag if tag is not None else spec.get("tag")
    if tg["show"] and tagtext:
        out.append(txt(40, 31, tg["prefix"] + tagtext, tg, theme)); ty, sy = 55, 75
    out.append(txt(40, ty, spec["title"], t, theme))
    if spec.get("subtitle"): out.append(txt(40, sy, spec["subtitle"], st, theme))
    ed = theme["edge"]
    for e, p1, p2 in segs:
        dash = f' stroke-dasharray="{ed["dash"]}"' if e.get("dashed") else ""
        out.append(f'<line x1="{p1[0]:.1f}" y1="{p1[1]:.1f}" x2="{p2[0]:.1f}" y2="{p2[1]:.1f}" stroke="{ed["stroke"]}" stroke-width="{ed["width"]}"{dash} marker-end="url(#arrow)"/>')
    nd = theme["node"]; used = []
    for n in spec["nodes"]:
        k = theme["kinds"][n["kind"]]
        if n["kind"] not in used: used.append(n["kind"])
        x, y, w, h = n["x"], n["y"], n["w"], n["h"]
        if nd["glow"]: out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{nd["radius"]}" fill="none" stroke="{k["stroke"]}" stroke-width="3" opacity=".55" filter="url(#glow)"/>')
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{nd["radius"]}" fill="{k["fill"]}" stroke="{k["stroke"]}" stroke-width="{nd["width"]}"/>')
        m = nd["marks"]
        if m:
            for (cx, cy, dx, dy) in ((x, y, 1, 1), (x + w, y, -1, 1), (x, y + h, 1, -1), (x + w, y + h, -1, -1)):
                out.append(f'<path d="M{cx},{cy + dy * m} L{cx},{cy} L{cx + dx * m},{cy}" fill="none" stroke="{k.get("marks", k["stroke"])}" stroke-width="1.6"/>')
        lines = n["label"].split("\n"); _, sc = node_scale(n, theme); lh = nd["size"] * sc + 3
        y0 = y + h / 2 - (len(lines) - 1) * lh / 2 + nd["size"] * sc * 0.35
        for i, ln in enumerate(lines):
            style = {"font": nd["font"], "size": round(nd["size"] * sc, 2), "weight": nd["weight"], "fill": k.get("text", nd["fill"]), "caps": nd["caps"], "tracking": nd["tracking"] * sc} if i == 0 else \
                    {"font": nd["subFont"], "size": round(nd["subSize"] * sc, 2), "weight": 400, "fill": k.get("subText", nd["subFill"]), "caps": nd["subCaps"], "tracking": nd.get("subTracking", 0) * sc}
            out.append(txt(x + w / 2, f"{y0 + i * lh:.1f}", ln, style, theme, anchor="middle"))
    lb = theme["edgeLabel"]; halo = theme["canvas"]["bg"]
    for e, x0, y0, x1, y1, mx, my in labels:
        out.append(txt(f"{mx:.1f}", f"{my:.1f}", e["label"], lb, theme, anchor="middle",
                       extra=f' stroke="{halo}" stroke-width="4" paint-order="stroke" stroke-linejoin="round"'))
    for note in spec.get("notes", []):
        out.append(txt(note["x"], note["y"], note["text"], theme["note"], theme))
    lg = theme["legend"]
    if spec.get("legend", True):
        ls = legend_scale(spec, theme, used); sw = lg["swatch"] * ls; x = 40
        small = dict(lg, size=round(lg["size"] * ls, 2), tracking=lg["tracking"] * ls)
        for k in used:
            kk = theme["kinds"][k]
            out.append(f'<rect x="{x:.1f}" y="{H - 34}" width="{sw:.1f}" height="{sw:.1f}" rx="{lg["radius"]}" fill="{kk["fill"]}" stroke="{kk["stroke"]}" stroke-width="2"/>')
            out.append(txt(f"{x + sw + 6:.1f}", H - 21, KIND_NAMES[k], small, theme))
            x += sw + 6 + tw(KIND_NAMES[k], small, theme=theme) + 26 * ls
    return out


def draw(spec, theme):
    W, H = spec["width"], spec["height"]
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="{escape(fam(theme, "sans"), {chr(34): "&quot;"})}">'
            f'<title>{escape(spec["title"])}</title>{defs(theme)}')
    return head + canvas_svg(W, H, theme) + "".join(content(spec, theme)) + "</svg>"


def thumb(spec, theme, W=800, Hh=450):
    """A framed card: the whole diagram, scaled and undistorted, inside the theme's panel."""
    i = theme["panel"]["inset"] if theme["panel"]["show"] else 14
    pad = 18; top = 34 if theme["tag"]["show"] else 18
    aw, ah = W - 2 * (i + pad), Hh - 2 * (i + pad) - (top - 18)
    s = min(aw / spec["width"], ah / spec["height"]); dw, dh = spec["width"] * s, spec["height"] * s
    x0, y0 = (W - dw) / 2, i + pad + (top - 18) + (ah - dh) / 2
    inner = "".join(content(spec, theme))
    th = deep(theme, {"panel": {"show": True}})
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{Hh}" viewBox="0 0 {W} {Hh}">{defs(th)}{canvas_svg(W, Hh, th)}'
            f'<svg x="{x0:.1f}" y="{y0:.1f}" width="{dw:.1f}" height="{dh:.1f}" viewBox="0 0 {spec["width"]} {spec["height"]}">{inner}</svg></svg>')


def find_chrome():
    for c in (os.environ.get("CHROME", ""), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if c and (os.path.isfile(c) or shutil.which(c)): return c
    sys.exit("Could not find Chrome or Chromium. Install one, or set the CHROME environment variable to its path.")


def render_png(svg, png, W, H):
    prof = tempfile.mkdtemp(prefix="diagram-chrome-")
    try:
        cmd = [find_chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={prof}", f"--force-device-scale-factor={SCALE}",
               f"--window-size={W},{H}", f"--screenshot={png}", "file://" + svg]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=True)
    finally:
        shutil.rmtree(prof, ignore_errors=True)
    try:  # Chrome writes a picture with an alpha channel. Flatten it, so every pixel is solid on any page colour.
        from PIL import Image
        Image.open(png).convert("RGB").save(png, optimize=True)
    except ImportError:
        pass


def specs(src):
    for f in sorted(os.listdir(src)):
        if f.endswith(".json"): yield f[:-5], json.load(open(os.path.join(src, f)))


def hex_rgb(h):
    h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


# ---- checks ----
def _ccw(a, b, c): return (c[1] - a[1]) * (b[0] - a[0]) > (b[1] - a[1]) * (c[0] - a[0])
def _cross(p1, p2, p3, p4): return _ccw(p1, p3, p4) != _ccw(p2, p3, p4) and _ccw(p1, p2, p3) != _ccw(p1, p2, p4)
def _hits_rect(p1, p2, r):
    for i in range(101):
        x = p1[0] + (p2[0] - p1[0]) * i / 100; y = p1[1] + (p2[1] - p1[1]) * i / 100
        if r[0] <= x <= r[2] and r[1] <= y <= r[3]: return True
    return False


def layout_problems(spec, theme):
    bad, W, H, ns = [], spec["width"], spec["height"], spec["nodes"]
    for i, a in enumerate(ns):
        if a["x"] < 0 or a["y"] < 80 or a["x"] + a["w"] > W or a["y"] + a["h"] > H - (44 if spec.get("legend", True) else 10):
            bad.append(f"box {a['id']} leaves the canvas or touches the title or legend")
        for b in ns[i + 1:]:
            if a["x"] < b["x"] + b["w"] + 8 and b["x"] < a["x"] + a["w"] + 8 and a["y"] < b["y"] + b["h"] + 8 and b["y"] < a["y"] + a["h"] + 8:
                bad.append(f"boxes {a['id']} and {b['id']} overlap or touch")
    nd = theme["node"]
    for n in ns:
        widest, sc = node_scale(n, theme)
        if widest * sc + 20 > n["w"] + 1: bad.append(f"box {n['id']}: text too wide for the box even at 80 percent ({int(widest * 0.8 + 20)} needed, {n['w']} available)")
    for note in spec.get("notes", []):
        x1 = note["x"] + tw(note["text"], theme["note"], theme=theme)
        if x1 > W: bad.append(f"caption '{note['text']}' runs off the canvas")
        for n in ns:
            if note["x"] < n["x"] + n["w"] and n["x"] < x1 and note["y"] - 14 < n["y"] + n["h"] and n["y"] < note["y"] + 4: bad.append(f"caption '{note['text']}' overlaps box {n['id']}")
    if spec.get("legend", True):
        used = []
        for n in ns:
            if n["kind"] not in used: used.append(n["kind"])
        if legend_total(spec, theme, used, 0.7) > W - 40: bad.append("legend runs off the canvas even at 70 percent")
    segs, labels = geometry(spec, theme)
    for i, (e1, a1, a2) in enumerate(segs):
        for e2, b1, b2 in segs[i + 1:]:
            if _cross(a1, a2, b1, b2): bad.append(f"arrows {e1['from']}>{e1['to']} and {e2['from']}>{e2['to']} cross")
        for n in ns:
            if n["id"] not in (e1["from"], e1["to"]) and _hits_rect(a1, a2, (n["x"], n["y"], n["x"] + n["w"], n["y"] + n["h"])): bad.append(f"arrow {e1['from']}>{e1['to']} passes through box {n['id']}")
    for e, x0, y0, x1, y1, _, _ in labels:
        tag = f"label '{e['label']}'"
        if x0 < 0 or x1 > W: bad.append(f"{tag} runs off the canvas")
        for n in ns:
            if x0 < n["x"] + n["w"] and n["x"] < x1 and y0 < n["y"] + n["h"] and n["y"] < y1: bad.append(f"{tag} overlaps box {n['id']}")
        for e2, p1, p2 in segs:
            if e2 is not e and _hits_rect(p1, p2, (x0, y0, x1, y1)): bad.append(f"{tag} sits on arrow {e2['from']}>{e2['to']}")
    for i, (e, x0, y0, x1, y1, _, _) in enumerate(labels):
        for e2, x2, y2, x3, y3, _, _ in labels[i + 1:]:
            if x0 < x3 and x2 < x1 and y0 < y3 and y2 < y1: bad.append(f"labels '{e['label']}' and '{e2['label']}' overlap")
    return bad


def render_problems(spec, theme, png, expect=None):
    from PIL import Image
    if not os.path.isfile(png): return [f"no PNG at {png}"]
    im = Image.open(png).convert("RGB")
    want_size = expect or (spec["width"] * SCALE, spec["height"] * SCALE)
    if im.size != want_size: return [f"PNG size {im.size}, wanted {want_size}"]
    out = []
    if expect is None:
        for n in spec["nodes"]:
            want = hex_rgb(theme["kinds"][n["kind"]]["fill"]); got = im.getpixel(((n["x"] + 14) * SCALE, (n["y"] + 14) * SCALE))
            if max(abs(a - b) for a, b in zip(want, got)) > 6: out.append(f"box not visible in the PNG in its own colour: {n['id']}")
    if spec.get("legend", True) or theme["panel"]["show"]:  # only when there is a legend or a panel border to find down there
        raw = im.crop((0, im.size[1] - 40 * SCALE, im.size[0], im.size[1] - 8)).tobytes(); bg = hex_rgb(theme["canvas"]["bg"])
        painted = sum(1 for i in range(0, len(raw), 3) if max(abs(raw[i + j] - bg[j]) for j in range(3)) > 3)
        if painted < 120: out.append("bottom strip is blank (the render may have stopped early)")
    return out


def cmd_build(a):
    theme = load_theme(a.theme); os.makedirs(a.out, exist_ok=True)
    for name, spec in specs(a.src):
        svg = os.path.abspath(os.path.join(a.out, name + ".svg")); open(svg, "w").write(draw(spec, theme) + "\n")
        render_png(svg, os.path.join(a.out, name + ".png"), spec["width"], spec["height"]); print("built", name)


def cmd_thumbs(a):
    theme = load_theme(a.theme); W, H = (int(v) for v in a.size.split("x")); os.makedirs(a.out, exist_ok=True)
    for name, spec in specs(a.src):
        svg = os.path.abspath(os.path.join(a.out, name + ".svg")); open(svg, "w").write(thumb(spec, theme, W, H) + "\n")
        render_png(svg, os.path.join(a.out, name + ".png"), W, H); print("thumb", name)


def cmd_check(a):
    theme = load_theme(a.theme); bad = 0
    for name, spec in specs(a.src):
        probs = layout_problems(spec, theme) + render_problems(spec, theme, os.path.join(a.out, name + ".png"))
        if probs:
            bad += 1; print(f"FAIL {name}")
            for p in probs: print("     -", p)
        else: print(f"ok   {name}: {len(spec['nodes'])} boxes, {len(spec['edges'])} arrows, layout clean, render verified")
    return bad


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["build", "check", "thumbs"])
    ap.add_argument("--src", default=os.path.join(ROOT, "diagrams", "src")); ap.add_argument("--out", default=os.path.join(ROOT, "diagrams"))
    ap.add_argument("--theme"); ap.add_argument("--size", default="800x450")
    a = ap.parse_args()
    if not a.theme and os.path.isfile(os.path.join(ROOT, "diagrams", "theme.json")): a.theme = os.path.join(ROOT, "diagrams", "theme.json")
    if a.cmd == "build": cmd_build(a)
    elif a.cmd == "thumbs": cmd_thumbs(a)
    else: sys.exit(1 if cmd_check(a) else 0)
