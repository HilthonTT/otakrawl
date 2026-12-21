"""Generate otakrawl's brand art: logo, mark and README banner.

The look is an inked manga sticker: bubbly pink letters with a halftone screentone,
a hard ink shadow, a katakana sound effect, and the web badge from the first design.
The banner is a manga panel with focus lines, a crawl-graph web (its knots are pages, some already visited) and halftone corners.

The letters are real glyph outlines (Fredoka Bold for the Latin wordmark, M PLUS
Rounded 1c Black for the katakana), so the SVGs need no fonts to display.
Both fonts are under the SIL Open Font License and are not stored in the repo:

    pip install fonttools playwright pillow
    python scripts/brand.py --latin Fredoka.ttf --kana MPLUSRounded1c-Black.ttf --png

``--png`` also renders PNGs through Playwright (installed Chromium, or Edge /
Chrome via ``--channel``), and the banner as WebP, which pages show: the PNG, at half
size, is for link previews, whose readers do not all take WebP.
"""

from __future__ import annotations

import argparse
import itertools
import math
import random
from pathlib import Path

FILL, LINE, DEPTH, GLOSS = "#ffb0d9", "#ee4c9b", "#a01f63", "#ffffff"
INK, PAPER = "#2b1631", "#ffffff"
WORD, KANA = "otakrawl", "オタクロール"  # otaku + crawl, sharing the ク
J = 'stroke-linejoin="round"'


# ---- glyph outlines --------------------------------------------------------------
class Glyphs:
    """Turns text into SVG path data, one path (and bounding box) per character."""

    def __init__(self, path: str, wght: int | None = None) -> None:
        from fontTools.ttLib import TTFont

        font = TTFont(path)
        if wght is not None and "fvar" in font:
            from fontTools.varLib.instancer import instantiateVariableFont

            font = instantiateVariableFont(font, {"wght": wght})
        self.font = font
        self.upm = font["head"].unitsPerEm
        self.cmap = font.getBestCmap()
        self.gs = font.getGlyphSet()

    def run(self, text: str, size: float, x: float, y: float, tracking: float = 0.0) -> list[dict]:
        """Lay ``text`` out on a baseline at ``y``; returns ``{ch, size, d, hole, box, cx, cy}`` per glyph."""
        from fontTools.pens.boundsPen import BoundsPen
        from fontTools.pens.recordingPen import DecomposingRecordingPen
        from fontTools.pens.svgPathPen import SVGPathPen
        from fontTools.pens.transformPen import TransformPen

        s = size / self.upm
        out = []
        for ch in text:
            glyph = self.gs[self.cmap[ord(ch)]]
            pen = SVGPathPen(self.gs, ntos=lambda v: f"{v:.1f}")
            glyph.draw(TransformPen(pen, (s, 0, 0, -s, x, y)))  # font units are y-up
            bounds = BoundsPen(self.gs)
            glyph.draw(TransformPen(bounds, (s, 0, 0, -s, x, y)))
            if bounds.bounds:
                x0, y0, x1, y1 = bounds.bounds
                # A counter is a contour that sits inside the widest one, as in ``o``, ``a`` and ``ロ``.
                rec = DecomposingRecordingPen(self.gs)
                glyph.draw(TransformPen(rec, (s, 0, 0, -s, x, y)))
                boxes: list[list[tuple[float, float]]] = []
                for op, args in rec.value:
                    if op == "moveTo":
                        boxes.append([])
                    boxes[-1].extend(p for p in args if p)
                boxes = [[(min(a), max(a)) for a in zip(*pts, strict=True)] for pts in boxes]
                paths = ["M" + p for p in pen.getCommands().split("M")[1:]]
                (ox, oy), hole = max(boxes, key=lambda b: b[0][1] - b[0][0]), None
                for path, (hx, hy) in zip(paths, boxes, strict=True):
                    if ox[0] < hx[0] and hx[1] < ox[1] and oy[0] < hy[0] and hy[1] < oy[1]:
                        hole = {"d": path, "cx": sum(hx) / 2, "cy": sum(hy) / 2}
                out.append(
                    {
                        "ch": ch,
                        "size": size,
                        "d": pen.getCommands(),
                        "hole": hole,
                        "box": (x0, y0, x1, y1),
                        "cx": (x0 + x1) / 2,
                        "cy": (y0 + y1) / 2,
                    }
                )
            x += glyph.width * s + tracking
        return out


def span(glyphs: list[dict]) -> tuple[float, float, float, float]:
    return (
        min(g["box"][0] for g in glyphs),
        min(g["box"][1] for g in glyphs),
        max(g["box"][2] for g in glyphs),
        max(g["box"][3] for g in glyphs),
    )


# ---- shared paint ----------------------------------------------------------------
def defs() -> str:
    """Screentone dots and the mask that fades them in towards the bottom of each shape."""
    return (
        "<defs>"
        '<pattern id="tone" width="11" height="11" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
        f'<circle cx="5.5" cy="5.5" r="2.6" fill="{LINE}"/></pattern>'
        '<linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0.42" stop-color="#000"/><stop offset="1" stop-color="#fff"/></linearGradient>'
        '<mask id="lower" maskContentUnits="objectBoundingBox">'
        '<rect width="1" height="1" fill="url(#fade)"/></mask>'
        "</defs>"
    )


def inked(
    glyphs: list[dict],
    moves: list[tuple[float, float]],
    *,
    line: float,
    pad: float,
    depth: float,
    ink: float,
    shadow: tuple[float, float] = (8, 12),
    fill: str = FILL,
    edge: str = LINE,
    deep: str = DEPTH,
    counter: str = DEPTH,
    tone: bool = True,
    shine: bool = True,
) -> str:
    """Ink shadow and outline, a white keyline, then the pink letters with depth, screentone and shine."""

    def hole(g: dict) -> str:
        """The strokes half fill a counter, so it is painted back clean under the letter's fill."""
        if not g["hole"]:
            return ""
        return f'<path d="{g["hole"]["d"]}" fill="{counter}" stroke="{edge}" stroke-width="{line}" {J}/>'

    def each(fmt: str) -> str:
        return "".join(
            f'<g transform="translate(0 {dy}) rotate({r} {g["cx"]:.1f} {g["cy"]:.1f})">'
            f"{fmt.format(d=g['d'], hole=hole(g))}</g>"
            for g, (r, dy) in zip(glyphs, moves, strict=False)
        )

    out = [
        each(
            f'<path d="{{d}}" fill="{INK}" stroke="{INK}" stroke-width="{line + pad + ink}" {J} '
            f'transform="translate({shadow[0]} {shadow[1]})"/>'
        ),
        each(f'<path d="{{d}}" fill="{INK}" stroke="{INK}" stroke-width="{line + pad + ink}" {J}/>'),
        each(f'<path d="{{d}}" fill="{PAPER}" stroke="{PAPER}" stroke-width="{line + pad}" {J}/>'),
        each(
            f'<path d="{{d}}" fill="{deep}" stroke="{deep}" stroke-width="{line}" {J} transform="translate(0 {depth})"/>'
            f'<path d="{{d}}" fill="{edge}" stroke="{edge}" stroke-width="{line}" {J}/>'
            f'{{hole}}<path d="{{d}}" fill="{fill}"/>'
            + ('<path d="{d}" fill="url(#tone)" mask="url(#lower)" opacity="0.55"/>' if tone else "")
        ),
    ]
    if shine:
        out.append(
            "".join(
                f'<g transform="translate(0 {dy}) rotate({r} {g["cx"]:.1f} {g["cy"]:.1f})">{gloss(g)}</g>'
                for g, (r, dy) in zip(glyphs, moves, strict=False)
            )
        )
    return "\n".join(out)


# Highlights on straight strokes: start, end and dot, in ems from the glyph's top-left corner.
STEMS = {
    "t": ((0.140, 0.085), (0.140, 0.155), (0.140, 0.215)),
    "k": ((0.058, 0.085), (0.058, 0.230), (0.058, 0.290)),
    "r": ((0.058, 0.085), (0.058, 0.165), (0.058, 0.225)),
    "w": ((0.062, 0.085), (0.105, 0.190), (0.127, 0.245)),
    "l": ((0.058, 0.085), (0.058, 0.300), (0.058, 0.360)),
}


def gloss(g: dict) -> str:
    """A highlight and a dot that follow the stroke: round the bowl, or down the stem."""
    em = g["size"]
    if g["hole"]:
        cx, cy, r = g["hole"]["cx"], g["hole"]["cy"], em * 0.190
        (ax, ay), (bx, by), (dx, dy) = (
            (cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in (198, 252, 179)
        )
        path = f"M{ax:.1f} {ay:.1f} A{r:.1f} {r:.1f} 0 0 1 {bx:.1f} {by:.1f}"
    else:
        x0, y0 = g["box"][:2]
        (ax, ay), (bx, by), (dx, dy) = ((x0 + x * em, y0 + y * em) for x, y in STEMS[g["ch"]])
        path = f"M{ax:.1f} {ay:.1f} L{bx:.1f} {by:.1f}"
    return (
        f'<path d="{path}" fill="none" stroke="{GLOSS}" stroke-width="{em * 0.038:.1f}" stroke-linecap="round"/>'
        f'<circle cx="{dx:.1f}" cy="{dy:.1f}" r="{em * 0.019:.1f}" fill="{GLOSS}"/>'
    )


def ticks(x: float, y: float, s: float) -> str:
    """Three impact strokes, the way manga marks a sound going off."""
    d = " ".join(
        f"M{x - (a + 18) * s:.1f} {y + b * s:.1f} L{x - a * s:.1f} {y + c * s:.1f}"
        for a, b, c in ((6, -22, -12), (8, 2, 2), (6, 26, 16))
    )
    return (
        f'<path d="{d}" stroke="{INK}" stroke-width="{11 * s:.1f}" stroke-linecap="round"/>'
        f'<path d="{d}" stroke="{PAPER}" stroke-width="{4.5 * s:.1f}" stroke-linecap="round"/>'
    )


# ---- web badge and star ------------------------------------------------------------
def scallop(cx: float, cy: float, r: float, bumps: int = 14, amp: float | None = None, n: int = 280) -> str:
    amp = r * 0.05 if amp is None else amp
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        rr = r + amp * math.cos(bumps * t)
        pts.append(f"{cx + rr * math.cos(t):.1f},{cy + rr * math.sin(t):.1f}")
    return "M" + " L".join(pts) + " Z"


def star(cx: float, cy: float, r: float, inner: float = 0.5, rot: float = -90) -> str:
    pts = []
    for i in range(10):
        rr = r if i % 2 == 0 else r * inner
        t = math.radians(rot + 36 * i)
        pts.append(f"{cx + rr * math.cos(t):.1f},{cy + rr * math.sin(t):.1f}")
    return "M" + " L".join(pts) + " Z"


def web(cx: float, cy: float, r: float, spokes: int = 8, rings: int = 3, rot: float = -22.5) -> str:
    """A spider web: straight spokes and rings that sag towards the centre."""
    angles = [math.radians(rot + 360 * i / spokes) for i in range(spokes)]
    d = [f"M{cx:.1f} {cy:.1f} L{cx + r * math.cos(a):.1f} {cy + r * math.sin(a):.1f}" for a in angles]
    for k in range(1, rings + 1):
        rr = r * k / rings
        pts = [(cx + rr * math.cos(a), cy + rr * math.sin(a)) for a in angles]
        seg = [f"M{pts[0][0]:.1f} {pts[0][1]:.1f}"]
        for i in range(spokes):
            (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % spokes]
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            qx, qy = mx + (cx - mx) * 0.22, my + (cy - my) * 0.22
            seg.append(f"Q{qx:.1f} {qy:.1f} {x1:.1f} {y1:.1f}")
        d.append(" ".join(seg))
    return " ".join(d)


def spider(cx: float, cy: float, s: float) -> str:
    """A chibi spider: one round body with eight bent legs, cat ears, big eyes and blush."""
    legs = []
    for side in (-1, 1):
        # Knee and foot of each leg, from the body's centre.
        for kx, ky, fx, fy in ((34, -30, 47, -14), (44, -12, 56, 8), (42, 8, 50, 30), (30, 24, 33, 46)):
            legs.append(
                f"M{cx:.1f} {cy:.1f} L{cx + side * kx * s:.1f} {cy + ky * s:.1f} L{cx + side * fx * s:.1f} {cy + fy * s:.1f}"
            )
    parts = [
        f'<path d="{" ".join(legs)}" fill="none" stroke="{DEPTH}" stroke-width="{7 * s:.1f}" stroke-linecap="round" {J}/>',
        f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{29 * s:.1f}" ry="{26 * s:.1f}" fill="{DEPTH}"/>',
    ]
    for side in (-1, 1):

        def at(x: float, y: float, side: int = side) -> str:
            return f"{cx + side * x * s:.1f} {cy + y * s:.1f}"

        def dot(x: float, y: float, rx: float, ry: float, fill: str, side: int = side) -> str:
            return (
                f'<ellipse cx="{cx + side * x * s:.1f}" cy="{cy + y * s:.1f}" '
                f'rx="{rx * s:.1f}" ry="{ry * s:.1f}" fill="{fill}"/>'
            )

        parts += [
            # Cat ears: the otaku touch.
            f'<path d="M{at(25, -12)} L{at(24, -38)} L{at(6, -24)} Z" fill="{DEPTH}" stroke="{DEPTH}" '
            f'stroke-width="{5 * s:.1f}" {J}/>',
            f'<path d="M{at(21, -20)} L{at(21, -31)} L{at(13, -24)} Z" fill="{LINE}"/>',
            dot(11, -2, 8, 9.5, PAPER),
            dot(9.5, -0.5, 4.6, 6, INK),
            dot(20, 10, 4.5, 2.8, LINE),
        ]
    parts += [
        f'<circle cx="{cx + x * s:.1f}" cy="{cy - 3.5 * s:.1f}" r="{2 * s:.1f}" fill="{PAPER}"/>'
        for x in (-8, 11)
    ]
    return "".join(parts)


def badge(cx: float, cy: float, r: float, sticker: bool = True) -> str:
    """Scalloped badge holding a web with a spider hanging from its top thread, inked like the letters."""
    ring, inner = scallop(cx, cy, r), scallop(cx, cy, r * 0.8, amp=r * 0.04)
    disc = scallop(cx, cy, r + 22, amp=0)
    s = []
    if sticker:
        s += [
            f'<path d="{disc}" fill="{INK}" stroke="{INK}" stroke-width="16" transform="translate(8 12)"/>',
            f'<path d="{disc}" fill="{INK}" stroke="{INK}" stroke-width="16"/>',
            f'<path d="{disc}" fill="{PAPER}"/>',
        ]
    s += [
        f'<path d="{ring}" fill="{DEPTH}" stroke="{DEPTH}" stroke-width="6" {J} transform="translate(0 9)"/>',
        f'<path d="{ring}" fill="{LINE}" stroke="{LINE}" stroke-width="6" {J}/>',
        f'<path d="{inner}" fill="{FILL}" stroke="{PAPER}" stroke-width="5" {J}/>',
        f'<path d="{inner}" fill="url(#tone)" mask="url(#lower)" opacity="0.4"/>',
        f'<path d="{web(cx, cy, r * 0.74)}" fill="none" stroke="{PAPER}" stroke-width="{max(2.5, r * 0.035):.1f}" '
        'stroke-linecap="round"/>',
        f'<path d="M{cx:.1f} {cy - r * 0.76:.1f} V{cy:.1f}" stroke="{DEPTH}" stroke-width="{max(2, r * 0.035):.1f}"/>',
        spider(cx, cy + r * 0.12, r / 105),
    ]
    return "\n".join(s)


def star_sticker(cx: float, cy: float, r: float) -> str:
    p = star(cx, cy, r)
    return "\n".join(
        [
            f'<path d="{p}" fill="{INK}" stroke="{INK}" stroke-width="44" {J} transform="translate(6 9)"/>',
            f'<path d="{p}" fill="{INK}" stroke="{INK}" stroke-width="44" {J}/>',
            f'<path d="{p}" fill="{PAPER}" stroke="{PAPER}" stroke-width="30" {J}/>',
            f'<path d="{p}" fill="{DEPTH}" stroke="{DEPTH}" stroke-width="8" {J} transform="translate(0 5)"/>',
            f'<path d="{p}" fill="{FILL}" stroke="{LINE}" stroke-width="8" {J}/>',
        ]
    )


# ---- output ------------------------------------------------------------------------
def svg(w: float, h: float, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" '
        f'width="{w:.0f}" height="{h:.0f}">\n{body}\n</svg>\n'
    )


# ---- assets --------------------------------------------------------------------------
def wordmark(latin: Glyphs, kana: Glyphs) -> tuple[str, float, float]:
    """The full logo: inked ``otakrawl``, a katakana sound effect and the web badge."""
    letters = latin.run(WORD, 190, 60, 218, tracking=6)
    moves = [(-4, 4), (3, -3), (-2, 3), (3, -4), (-3, 2), (2, -3), (-3, 3), (3, -2)]
    x0, _, x1, _ = span(letters)
    kx0, _, kx1, _ = span(kana.run(KANA, 70, 0, 0, tracking=3))
    # Centred under the letters.
    kanas = kana.run(KANA, 70, (x0 + x1) / 2 - (kx0 + kx1) / 2, 350, tracking=3)
    kk0, ky0, kk1, ky1 = span(kanas)
    kcx, kcy = (kk0 + kk1) / 2, (ky0 + ky1) / 2
    r = 88  # the badge; its keyline tucks against the foot of the l
    bx = x1 + r + 40
    W, H = bx + r + 62, 408
    body = "\n".join(
        [
            defs(),
            inked(letters, moves, line=15, pad=30, depth=11, ink=16),
            f'<g transform="translate({kcx:.1f} {kcy:.1f}) skewX(-12) translate({-kcx:.1f} {-kcy:.1f})">'
            + ticks(kk0 - 16, kcy, 1.0)
            + inked(
                kanas,
                [(0, 0)] * len(kanas),
                line=6,
                pad=16,
                depth=5,
                ink=12,
                shadow=(6, 8),
                fill=LINE,
                edge=LINE,
                counter=PAPER,
                tone=False,
                shine=False,
            )
            + "</g>",
            badge(bx, 206, r),
        ]
    )
    return body, W, H


def mark(latin: Glyphs, flat: bool = False) -> str:
    """Square icon: one inked ``o`` with the web badge and a star."""
    c = latin.run("o", 520, 0, 0)[0]
    dx, dy = 230 - c["cx"], 220 - c["cy"]
    c = latin.run("o", 520, dx, dy)
    if flat:
        o = inked(c, [(0, 0)], line=22, pad=0, depth=14, ink=0, shadow=(0, 0))
        # No ink or keyline round the flat mark: blank out those passes.
        for colour in (INK, PAPER):
            o = o.replace(f'fill="{colour}" stroke="{colour}" stroke-width="22"', 'fill="none" stroke="none"')
    else:
        o = inked(c, [(0, 0)], line=22, pad=50, depth=14, ink=20, shadow=(10, 14))
    body = f'<g transform="rotate(-8 256 256)">{o}</g>\n{badge(368, 368, 122, sticker=not flat)}'
    if not flat:
        body += "\n" + star_sticker(438, 100, 30)
    # Without its sticker border the flat mark can fill more of the square.
    zoom = 1.12 if flat else 0.96
    return svg(
        512, 512, f'{defs()}<g transform="translate(256 256) scale({zoom}) translate(-288 -286)">{body}</g>'
    )


def banner(word: str, ww: float, wh: float) -> str:
    """README banner: a manga panel with focus lines, crawl-graph webs and halftone corners."""
    BW, BH = 2400, 1260
    rnd = random.Random(7)
    scale = min(1.9, (BW - 420) / ww)
    tx, ty = (BW - ww * scale) / 2, (BH - wh * scale) / 2 - 10
    cx, cy = BW / 2, BH / 2

    # Focus lines: thin wedges aimed at the wordmark, leaving its middle clear.
    rays = []
    for _ in range(170):
        a = rnd.uniform(0, 2 * math.pi)
        r0 = rnd.uniform(0.78, 1.15)
        w = rnd.uniform(0.004, 0.014)
        ox, oy = 1700 * math.cos(a), 1700 * math.sin(a)
        ix, iy = r0 * 820 * math.cos(a), r0 * 470 * math.sin(a)
        px, py = -math.sin(a) * w * 1700, math.cos(a) * w * 1700
        rays.append(
            f"M{cx + ix:.0f} {cy + iy:.0f} L{cx + ox + px:.0f} {cy + oy + py:.0f} L{cx + ox - px:.0f} {cy + oy - py:.0f} Z"
        )

    def crawl_web(ox: float, oy: float, a0: float, a1: float, r: float, rings: int, spokes: int) -> str:
        """A web as a link graph: knots where silk crosses are pages, a few already visited."""
        angs = [math.radians(a0 + (a1 - a0) * i / (spokes - 1)) for i in range(spokes)]
        lines, knots = [], []
        for a in angs:
            lines.append(f"M{ox:.0f} {oy:.0f} L{ox + r * math.cos(a):.0f} {oy + r * math.sin(a):.0f}")
        for k in range(1, rings + 1):
            rr = r * k / rings
            pts = [(ox + rr * math.cos(a), oy + rr * math.sin(a)) for a in angs]
            seg = [f"M{pts[0][0]:.0f} {pts[0][1]:.0f}"]
            for (ax, ay), (bx, by) in itertools.pairwise(pts):
                mx, my = (ax + bx) / 2, (ay + by) / 2
                seg.append(f"Q{mx + (ox - mx) * 0.12:.0f} {my + (oy - my) * 0.12:.0f} {bx:.0f} {by:.0f}")
            lines.append(" ".join(seg))
            for x, y in pts:
                hit = rnd.random() < 0.28
                knots.append(
                    f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{9 if hit else 7}" '
                    + (f'fill="{LINE}" fill-opacity="0.55" stroke="none"/>' if hit else 'fill="none"/>')
                )
        return (
            f'<path d="{" ".join(lines)}" fill="none" stroke-width="4"/>'
            f'<g stroke-width="4">{"".join(knots)}</g>'
        )

    def halftone(ox: float, oy: float, reach: float) -> str:
        dots, step = [], 28
        for gy in range(0, BH + step, step):
            for gx in range(0, BW + step, step):
                x, y = gx + (step / 2 if (gy // step) % 2 else 0), gy
                t = 1 - math.hypot(x - ox, y - oy) / reach
                if t > 0.06:
                    dots.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{11 * t**1.2:.1f}"/>')
        return "".join(dots)

    body = f'''<defs>
<linearGradient id="bg" x1="0" y1="0" x2="0.35" y2="1">
<stop offset="0" stop-color="#140c18"/><stop offset="0.55" stop-color="#2b1631"/><stop offset="1" stop-color="#7a1d52"/>
</linearGradient>
<radialGradient id="glow" cx="0.5" cy="0.5" r="0.5">
<stop offset="0" stop-color="{LINE}" stop-opacity="0.32"/><stop offset="1" stop-color="{LINE}" stop-opacity="0"/>
</radialGradient>
<clipPath id="r"><rect width="{BW}" height="{BH}" rx="120"/></clipPath>
</defs>
<g clip-path="url(#r)">
<rect width="{BW}" height="{BH}" fill="url(#bg)"/>
<g fill="{LINE}" fill-opacity="0.30">{halftone(BW, 0, 900)}{halftone(0, BH, 900)}</g>
<path d="{" ".join(rays)}" fill="#ffffff" fill-opacity="0.07"/>
<ellipse cx="{cx}" cy="{cy}" rx="1050" ry="520" fill="url(#glow)"/>
<g stroke="#ffffff" stroke-opacity="0.16">{crawl_web(-30, -30, 0, 90, 560, 5, 6)}{crawl_web(BW + 30, BH + 30, 180, 270, 560, 5, 6)}</g>
<g transform="translate({tx:.0f} {ty:.0f}) scale({scale:.3f})">{word}</g>
<rect x="34" y="34" width="{BW - 68}" height="{BH - 68}" rx="92" fill="none" stroke="#ffffff" stroke-opacity="0.18" stroke-width="6"/>
</g>'''
    return svg(BW, BH, body)


def render_png(svg_path: Path, png_path: Path, scale: float, channel: str | None) -> None:
    from playwright.sync_api import sync_playwright

    text = svg_path.read_text("utf-8")
    head = text[: text.index(">")]
    w = float(head.split('width="')[1].split('"')[0])
    h = float(head.split('height="')[1].split('"')[0])
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=channel) if channel else p.chromium.launch()
        page = browser.new_page(viewport={"width": int(w), "height": int(h)}, device_scale_factor=scale)
        page.set_content(f'<html><body style="margin:0;background:transparent">{text}</body></html>')
        page.screenshot(
            path=str(png_path), omit_background=True, clip={"x": 0, "y": 0, "width": w, "height": h}
        )
        browser.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--latin", required=True, help="Fredoka variable or Bold TTF")
    ap.add_argument("--kana", required=True, help="M PLUS Rounded 1c Black TTF")
    ap.add_argument("--out", default="assets/brand")
    ap.add_argument("--png", action="store_true", help="also render PNGs with Playwright")
    ap.add_argument("--channel", default=None, help="Playwright browser channel, e.g. msedge or chrome")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    latin, kana = Glyphs(args.latin, wght=700), Glyphs(args.kana)

    word, ww, wh = wordmark(latin, kana)
    files = {
        "logo.svg": svg(ww, wh, word),
        "mark.svg": mark(latin),
        "mark-flat.svg": mark(latin, flat=True),
        "banner.svg": banner(word, ww, wh),
    }
    for name, text in files.items():
        (out / name).write_text(text, "utf-8")
    if args.png:
        from PIL import Image

        for name, scale in (("logo", 2), ("mark", 1), ("banner", 1)):
            render_png(out / f"{name}.svg", out / f"{name}.png", scale, args.channel)
        with Image.open(out / "banner.png") as image:
            image.save(out / "banner.webp", quality=88, method=6)
            image.resize((1200, 630), Image.Resampling.LANCZOS).save(out / "banner.png", optimize=True)
    print("wrote", ", ".join(sorted(p.name for p in out.iterdir())))


if __name__ == "__main__":
    main()
