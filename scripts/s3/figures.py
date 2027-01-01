"""Deterministic charts from the public comparison tables. Standard library only."""
from __future__ import annotations

import csv
from html import escape
import math
import sys

from scripts.v31.native_report import PUB
from scripts.v31.s3_schedule import CAPS

INK = "#15273c"
FAINT = "#54677c"
GRID = "#d8e1ea"
GREEN = "#047869"
RED = "#a44026"
BRAND = "#514a9e"
WHITE = "#ffffff"
STYLES = (("Uniform", "#345daa", "3 5"), ("-A", "#ad5a0a", "9 5"), ("L", GREEN, ""))
PROJECTS = (("6", "Supervisor"), ("39", "Lektor"), ("40", "Celery"), ("15", "PyJWT"),
            ("17", "DiskCache"), ("23", "Arrow"), ("28", "WTForms"), ("41", "Furl"), ("46", "Mezzanine"))
PANELS = (("exported_hits", "Witnessed exports", 0), ("joint_hits", "Joint exact hits", 0),
          ("fraction_observed", "Observed share (%)", 3), ("solver_cpu", "Solver CPU (s)", 0),
          ("wrong5", "Unwitnessed five-hop endpoints", 0),
          ("intersection_seen", "Visited high-priority queries¹", 0))


def text(x, y, label, size=15, fill=INK, anchor="start", bold=False):
    weight = "700" if bold else "400"
    return (f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}">{escape(str(label))}</text>')


def line(x1, y1, x2, y2, color=GRID, width=1, dash=""):
    style = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}"'
            f' stroke="{color}" stroke-width="{width}"{style}/>')


def circle(x, y, r, color, fill=WHITE):
    return (f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="{fill}"'
            f' stroke="{color}" stroke-width="2"/>')


def canvas(title, description, height, parts):
    return "\n".join((
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1260" height="{height}" viewBox="0 0 1260 {height}"',
        ' font-family="DejaVu Sans, sans-serif" role="img" aria-labelledby="title desc">',
        f'<title id="title">{escape(title)}</title><desc id="desc">{escape(description)}</desc>',
        '<rect width="100%" height="100%" fill="white"/>',
        text(36, 34, "PYXIS 3.1    /    SCALE-3     +     DEV-6" if height < 800 else "PYXIS 3.1    /    SCALE-3",
             14, BRAND, bold=True), text(36, 76, title, 30, bold=True), *parts, "</svg>\n"))


def delta(x, y, value):
    color = GREEN if value > 0 else RED if value < 0 else FAINT
    label = f"{value:+.2f}" if value else "0.00"
    return text(x, y, label, 16, color, "end", True)


def comparison(x, y, before, after):
    a, b = float(before), float(after)
    assert 0 <= a <= 100 and 0 <= b <= 100
    low, high = x + 2.52*a, x + 2.52*b
    return [line(x, y, x+252, y, GRID, 2), line(low, y, high, y, BRAND, 4),
            circle(low, y, 7, BRAND), circle(high, y, 3.4, GREEN, GREEN),
            text(x+326, y+5, f"{a:.2f}", 15, FAINT, "end"), text(x+398, y+5, f"{b:.2f}", 15, INK, "end"),
            delta(x+481, y+5, b-a)]


def effects(data):
    description = "Full build, production callers and targets. Point differences are L minus P0."
    parts = [text(36, 110, description, 17, FAINT), text(36, 161, "Project", 17, INK, bold=True)]
    for x, name in ((188, "Recall (%)"), (728, "Observed share (%)")):
        parts.append(text(x, 152, name, 18, bold=True))
        for pct in (0, 25, 50, 75, 100):
            parts.append(text(x+2.52*pct, 179, pct, 13, FAINT, "middle"))
        for end, label, color in ((326, "P0", BRAND), (398, "L", GREEN), (481, "Δ pp", INK)):
            parts.append(text(x+end, 162, label, 15, color, "end", True))
    for index, (uid, name) in enumerate(PROJECTS):
        y = 221 + 51*index + 17*(index >= 3)
        a, b = (data[uid, pol] for pol in ("P0", "L"))
        assert a["labels"] == b["labels"]
        parts.extend((line(36, y-25, 1226, y-25), text(36, y+6, name, 17, bold=True)))
        for x, key in ((188, "recall_pct"), (728, "fraction_observed")):
            parts.extend(comparison(x, y, a[key], b[key]))
    parts.extend((line(36, 348, 1226, 348, BRAND, 2), line(36, 676, 1226, 676),
                  circle(47, 707, 7, BRAND), text(64, 713, "P0   static", 16),
                  circle(223, 707, 3.4, GREEN, GREEN), text(238, 713, "L   DeepSeek", 16),
                  text(435, 713, "The upper three projects are Scale-3. The lower six are Dev-6.", 16, FAINT),
                  text(36, 748, "Observed share divides witnessed exports by all exports. Unobserved edges may be valid.",
                       16, FAINT)))
    return canvas("Where did model guidance change call recovery?", description, 775, parts)


def bounds(series, digits):
    values = [v for seq in series.values() for v in seq]
    a, b = min(values), max(values)
    width = max((b-a)*1.15, 4 / (10**digits))
    raw = width/4
    mag = 10 ** math.floor(math.log10(raw))
    step = next(k*mag for k in (1, 2, 2.5, 5, 10) if k*mag >= raw and k*mag*10**digits >= 1)
    if digits == 0:
        step = math.ceil(step)
    start = max(0, math.floor((a+b)/2-2.5*step) if not digits else ((a+b)/2-2.5*step))
    return start, start+5*step


def plot(x, top, title, series, digits):
    low, high = bounds(series, digits)
    parts = [text(x-90, top-26, title, 18, INK, bold=True)]
    for j in range(6):
        v = low+(high-low)*j/5
        y = top+170-34*j
        parts.extend((line(x, y, x+452, y), text(x-15, y+5, f"{v:,.{digits}f}", 13, FAINT, "end")))
    for i, k in enumerate(CAPS):
        parts.append(text(x+i*90.4, top+194, k, 14, FAINT, "middle"))
    for index, (name, color, style) in enumerate(STYLES):
        coords = [(x+i*90.4, top+170*(high-v)/(high-low)) for i, v in enumerate(series[name])]
        assert all(top-0.01 <= y <= top+170.01 for _, y in coords)
        parts.extend(line(*p, *q, color, 2.6, style) for p, q in zip(coords, coords[1:]))
        parts.extend(circle(*p, (7.6, 5.1, 2.5)[index], color, color if name=="L" else WHITE) for p in coords)
    return parts


def curves(data):
    desc = "Full build, production view. Each point pools three runs at the same per-project cap K."
    parts = [text(36, 108, desc, 16, FAINT)]
    for i, (name, color, style) in enumerate(STYLES):
        x = 40+365*i
        label = ("Uniform", "Static schedule (−A)", "Semantic schedule (L)")[i]
        parts.extend((line(x, 149, x+64, 149, color, 2.6, style),
                      circle(x+32, 149, (7.6, 5.1, 2.5)[i], color, color if name=="L" else WHITE),
                      text(x+79, 155, label, 16, INK, bold=True)))
    for j, (metric, title, digits) in enumerate(PANELS):
        lines = {a: [float(data[a, k][metric]) for k in CAPS] for a, *_ in STYLES}
        parts.extend(plot(130+(j%2)*617, 218+277*(j//2), title, lines, digits))
    parts.extend((line(36, 993, 1226, 993), text(36, 1023,
                  "The horizontal axis shows the six tested caps in order, with equal spacing. Vertical scales differ.",
                  16, FAINT), text(36, 1052,
                  "¹ Both rankers identified these queries as routers or builders. Concentric markers indicate overlap.",
                  16, FAINT)))
    return canvas("How did query budget affect recovery and cost?", desc, 1080, parts)


def read(name):
    with (PUB / f"scale3_{name}.csv").open() as f:
        return [r for r in csv.DictReader(f) if r["view"] == "Production" and r["mode"] == "full"]


def publish(name, content, build):
    path = PUB / f"scale3_{name}.svg"
    if build:
        path.write_text(content)
    assert path.read_text() == content
    print(path.name, len(content))


def render(build):
    index = {(r["uid"], r["arm"]): r for r in read("primary") if r["arm"] in ("P0", "L")}
    grid = {(r["arm"], int(r["k"])): r for r in read("pooled_schedule")}
    assert len(index) == len(grid) == 18
    publish("recovery", effects(index), build)
    publish("sweep", curves(grid), build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build or no arguments")
    render(bool(sys.argv[1:]))
