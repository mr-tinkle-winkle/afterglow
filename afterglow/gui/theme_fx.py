"""
The themes' built-in animations and decorations (gui/theme_presets.py):

  paint_backdrop()      the Library grid's background (static texture, plus a
                        moving layer for the themes that have one)
  BackdropDriver        repaints the moving layer -- ~15 fps, only while the
                        Library is on screen and Theme animations are on
  card_body_rect() / paint_card_shadow() / paint_card_frame()
                        a card's frame, hard shadow and decorations (tape,
                        drawing number, seal...), drawn into the card's own
                        cached background (so scrolling stays a blit)
  CardFx                a transparent overlay on each card for its entrance
                        animation and its hover effect -- paint-only, never
                        moves the card, so the grid layout is untouched
  ThemeHeader           the Library header's title + subtitle
  paint_nav_label()     a sidebar / tab button's word next to its glyph

Everything is a no-op for the classic theme (theme_presets.active() None).
"""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient, QRegion)
from PySide6.QtWidgets import QWidget

from . import theme_presets as tp
from .rounded_rect import rounded_rect_path

ANIMATED_BACKDROPS = {"synthwave", "phosphor", "aero", "aero_dark", "grimoire", "stars", "graticule"}
FPS = 12


def C(s: str, alpha: "int | None" = None) -> QColor:
    c = tp._qcolor(s)
    if alpha is not None:
        c.setAlpha(alpha)
    return c


def _anim_on() -> bool:
    return tp.animations_enabled()


# ==========================================================================
# backdrop
# ==========================================================================
_static_cache: dict = {}


def paper_style() -> str:
    """Settings > Theme > Paper: "lined" (ruled notebook lines) or "newsprint" (grain)."""
    try:
        from .. import config as config_module
        v = getattr(config_module.load_raw_appearance(), "paper_style", "lined")
    except Exception:  # noqa: BLE001
        v = "lined"
    return v if v in ("lined", "newsprint") else "lined"


LINE_GAP = 32.0             # lined paper: one rule every LINE_GAP px (640 / 32 = 20 per tile: seamless)


def paint_ruled_lines(g: QPainter, rect: QRectF, dark: bool, margin_x: "float | None" = None,
                      top: float = 0.0) -> None:
    """Ruled lines across `rect` (faint blue on light paper, faint pale on dark)
    and, at `margin_x`, the red margin line."""
    rule = C("#6f93c8", 95) if not dark else C("#9fb7e0", 46)
    g.save()
    g.setClipRect(rect)
    g.setPen(QPen(rule, 1.0))
    y = rect.top() + top + LINE_GAP - ((rect.top() + top) % LINE_GAP)
    while y < rect.bottom():
        g.drawLine(QPointF(rect.left(), y + 0.5), QPointF(rect.right(), y + 0.5))
        y += LINE_GAP
    if margin_x is not None:
        g.setPen(QPen(C("#d9534f", 120) if not dark else C("#e07a76", 70), 1.2))
        g.drawLine(QPointF(margin_x, rect.top()), QPointF(margin_x, rect.bottom()))
        g.drawLine(QPointF(margin_x + 3, rect.top()), QPointF(margin_x + 3, rect.bottom()))
    g.restore()


def texture_on(p) -> bool:
    """The theme's optional texture (Newspaper's paper) is switched on."""
    if p is None or not p.texture:
        return False
    try:
        from .. import config as config_module
        return bool(getattr(config_module.load_raw_appearance(), "theme_texture", True))
    except Exception:  # noqa: BLE001
        return True


_grain_tiles: dict = {}


def _grain_tile(seed: int = 3, n: int = 192) -> QPixmap:
    """A tileable square of soft random grain (gray, opaque): the paper's
    fibres. Made once from random bytes -- no per-pixel Python loop."""
    pm = _grain_tiles.get((seed, n))
    if pm is not None:
        return pm
    from PySide6.QtGui import QImage
    rnd = random.Random(seed)
    data = bytes(rnd.randint(96, 160) for _ in range(n * n))
    img = QImage(data, n, n, n, QImage.Format_Grayscale8).copy()
    # soften: scaled down and back up (a blur) -- on a 3x3 tiling of itself,
    # then the middle cut out, so the blur wraps and the tile has no seams
    pm = QPixmap.fromImage(_wrap_soften(img, 2))
    _grain_tiles[(seed, n)] = pm
    return pm


def _tile3(img):
    """`img` tiled 3x3 (for wrap-around filtering)."""
    from PySide6.QtGui import QImage
    w, h = img.width(), img.height()
    out = QImage(3 * w, 3 * h, img.format())
    g = QPainter(out)
    for i in range(3):
        for j in range(3):
            g.drawImage(i * w, j * h, img)
    g.end()
    return out


def _wrap_soften(img, k: int):
    """Blur by scaling down by `k` and back up, wrapping at the edges (seamless)."""
    w, h = img.width(), img.height()
    big = _tile3(img)
    small = big.scaled(3 * w // k, 3 * h // k, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    soft = small.scaled(3 * w, 3 * h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return soft.copy(w, h, w, h)


_paper_tiles: dict = {}


def paper_tile(base: str, dark: bool, n: int = 640) -> QPixmap:
    """A seamless square of the Newspaper paper -- `base` with grain, mottle
    and fibres -- for any background that should be paper rather than a flat
    colour (the window behind everything: MainWindow sets it as the central
    widget's palette brush, so the sidebar column, headers and every page
    that doesn't paint its own background sit on paper)."""
    key = (base, dark, n, paper_style())
    pm = _paper_tiles.get(key)
    if pm is not None:
        return pm
    pm = QPixmap(n, n)
    pm.fill(C(base))
    g = QPainter(pm)
    g.setRenderHint(QPainter.Antialiasing)
    lined = paper_style() == "lined"
    paint_paper_grain(g, QRectF(0, 0, n, n), dark, strength=0.45 if lined else 0.75)   # calmer than a sheet
    if lined:
        paint_ruled_lines(g, QRectF(0, 0, n, n), dark)
    rnd = random.Random(33)
    fib = C("#000000", 26) if not dark else C("#ffffff", 16)
    g.setPen(QPen(fib, 0.8))
    for _ in range(int(n * n / 2600) if not lined else 0):
        x, y = rnd.uniform(0, n), rnd.uniform(0, n)
        a = rnd.uniform(0, math.pi)
        ln = rnd.uniform(4, 13)
        path = QPainterPath(QPointF(x, y))
        path.quadTo(x + math.cos(a) * ln / 2 + rnd.uniform(-2, 2), y + math.sin(a) * ln / 2 + rnd.uniform(-2, 2),
                    x + math.cos(a) * ln, y + math.sin(a) * ln)
        for dx in (-n, 0, n):             # drawn wrapped, so fibres cross the edges seamlessly
            for dy in (-n, 0, n):
                if dx or dy:
                    g.drawPath(path.translated(dx, dy))
        g.drawPath(path)
    g.end()
    _paper_tiles[key] = pm
    return pm


def paper_brush_for_app(p) -> "QBrush | None":
    """The window background as paper, when the active theme has the paper
    texture switched on; None for a flat colour."""
    if p is None or p.texture != "paper" or not texture_on(p):
        return None
    from PySide6.QtGui import QBrush
    dark = C(p.app_bg).lightness() < 128
    return QBrush(paper_tile(p.app_bg, dark))


_mottle_tiles: dict = {}


def _mottle_tile(seed: int = 5, n: int = 640) -> QPixmap:
    """Large soft blotches (a tiny random image blown up): uneven pulp, the
    cloudiness real newsprint has."""
    pm = _mottle_tiles.get((seed, n))
    if pm is not None:
        return pm
    from PySide6.QtGui import QImage
    rnd = random.Random(seed)
    k = 10
    data = bytes(rnd.randint(70, 186) for _ in range(k * k))
    img = QImage(data, k, k, k, QImage.Format_Grayscale8).copy()
    # blown up from a 3x3 tiling of itself, the middle cut out: seamless
    big = _tile3(img).scaled(3 * n, 3 * n, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    pm = QPixmap.fromImage(big.copy(n, n, n, n))
    _mottle_tiles[(seed, n)] = pm
    return pm


def paint_paper_grain(g: QPainter, rect: QRectF, dark: bool, strength: float = 1.0) -> None:
    """The paper's grain + mottle over `rect` (the backdrop and each story's sheet)."""
    g.save()
    g.setClipRect(rect)
    g.setCompositionMode(QPainter.CompositionMode_Overlay)
    g.setOpacity(min(1.0, (0.42 if not dark else 0.55) * strength))
    g.drawTiledPixmap(rect, _grain_tile())
    g.setOpacity(min(1.0, 0.28 * strength))
    g.drawTiledPixmap(rect, _grain_tile(9, 61))
    g.setCompositionMode(QPainter.CompositionMode_Multiply if not dark else QPainter.CompositionMode_Overlay)
    g.setOpacity(min(1.0, (0.16 if not dark else 0.30) * strength))
    g.drawTiledPixmap(rect, _mottle_tile(), QPointF(rect.left() * 0.37, rect.top() * 0.53))
    g.restore()


def _paint_paper(g: QPainter, w: int, h: int, base: str, dark: bool) -> None:
    """The Library's paper: lined (ruled lines, a red margin, a little grain)
    or newsprint (grain, mottle, fibres, age at the edges and the fold)."""
    g.fillRect(QRectF(0, 0, w, h), C(base))
    if paper_style() == "lined":
        paint_paper_grain(g, QRectF(0, 0, w, h), dark, strength=0.45)
        paint_ruled_lines(g, QRectF(0, 0, w, h), dark, margin_x=56.0, top=LINE_GAP * 1.5)
        return
    paint_paper_grain(g, QRectF(0, 0, w, h), dark)
    rnd = random.Random(21)
    fib = C("#000000", 26) if not dark else C("#ffffff", 16)
    for _ in range(int(w * h / 2600)):
        x, y = rnd.uniform(0, w), rnd.uniform(0, h)
        ln, ang = rnd.uniform(4, 14), rnd.uniform(0, math.pi)
        g.setPen(QPen(fib, 0.7))
        g.drawLine(QPointF(x, y), QPointF(x + math.cos(ang) * ln, y + math.sin(ang) * ln))
    # yellowed edges
    rg = QRadialGradient(QPointF(w / 2, h / 2), max(w, h) * 0.75)
    rg.setColorAt(0.55, C("#000000", 0))
    rg.setColorAt(1, C("#7a5a1a", 60) if not dark else C("#000000", 90))
    g.fillRect(QRectF(0, 0, w, h), rg)
    # the horizontal fold
    fy = h * 0.5
    fg = QLinearGradient(0, fy - 18, 0, fy + 18)
    fg.setColorAt(0, C("#000000", 0))
    fg.setColorAt(0.48, C("#000000", 16 if not dark else 30))
    fg.setColorAt(0.52, C("#ffffff", 22 if not dark else 6))
    fg.setColorAt(1, C("#ffffff", 0))
    g.fillRect(QRectF(0, fy - 18, w, 36), fg)


# ---- Oscilloscope (after Conduit's Oscilloscope skin) --------------------
SCOPE_DIV = 64.0            # one graticule division, px
SCOPE_PH = "#8dffb0"        # phosphor


def _paint_graticule(g: QPainter, w: int, h: int) -> None:
    """The CRT behind the clips: a dark green screen, a graticule of
    divisions with minor ticks along the centre axes, scanlines and a
    vignette -- drawn once per size (the moving trace is paint_backdrop's)."""
    rg = QRadialGradient(QPointF(w / 2, h / 2), max(w, h) * 0.75)
    rg.setColorAt(0, C("#05180d"))
    rg.setColorAt(1, C("#020b06"))
    g.fillRect(QRectF(0, 0, w, h), rg)
    d = SCOPE_DIV
    cx, cy = w / 2, h / 2
    # major divisions, symmetric about the centre
    g.setPen(QPen(C("#1d5a33", 110), 1.0))
    k = 0
    while cx + k * d <= w or cx - k * d >= 0:
        for x in (cx + k * d, cx - k * d):
            g.drawLine(QPointF(x, 0), QPointF(x, h))
        k += 1
    k = 0
    while cy + k * d <= h or cy - k * d >= 0:
        for y in (cy + k * d, cy - k * d):
            g.drawLine(QPointF(0, y), QPointF(w, y))
        k += 1
    # the centre axes, brighter, with five minor ticks per division
    g.setPen(QPen(C("#2f8a52", 170), 1.2))
    g.drawLine(QPointF(cx, 0), QPointF(cx, h))
    g.drawLine(QPointF(0, cy), QPointF(w, cy))
    tick = d / 5
    n = int(max(w, h) / tick) + 2
    for i in range(-n, n + 1):
        x, y = cx + i * tick, cy + i * tick
        ln = 5 if i % 5 else 9
        if 0 <= x <= w:
            g.drawLine(QPointF(x, cy - ln), QPointF(x, cy + ln))
        if 0 <= y <= h:
            g.drawLine(QPointF(cx - ln, y), QPointF(cx + ln, y))
    # scanlines + vignette
    for y in range(0, h, 3):
        g.fillRect(QRectF(0, y, w, 1), C("#000000", 55))
    vg = QRadialGradient(QPointF(cx, cy), max(w, h) * 0.72)
    vg.setColorAt(0.55, C("#000000", 0))
    vg.setColorAt(1.0, C("#000000", 140))
    g.fillRect(QRectF(0, 0, w, h), vg)


def scope_wave(u: float, t: float, seed: float = 0.0) -> float:
    """The trace's shape at position u (0..1) and time t: -1..1."""
    ph = t * 2.6 + seed
    return (0.62 * math.sin(u * 19.0 + ph) + 0.28 * math.sin(u * 47.0 - ph * 1.7)
            + 0.10 * math.sin(u * 113.0 + ph * 0.5))


def _scope_trace_geom(w: float, h: float, t: float):
    """Where the sweeping trace is: (centre y, amplitude, beam x)."""
    amp = min(70.0, h * 0.09)
    sweep = 2.4                                     # seconds per pass
    beam = ((t % sweep) / sweep) * (w + 120) - 60
    return h * 0.5, amp, beam


def _paint_scope_trace(painter: QPainter, w: float, h: float, t: float) -> None:
    """A trace swept left to right by the beam, glowing where the beam is and
    fading behind it (phosphor persistence)."""
    cy, amp, beam = _scope_trace_geom(w, h, t)
    step = 6.0
    tail = w * 0.55
    x0 = max(0.0, beam - tail)
    x1 = min(w, beam)
    if x1 <= x0:
        return
    painter.setRenderHint(QPainter.Antialiasing)
    prev = None
    x = x0
    while x <= x1:
        y = cy + amp * scope_wave(x / max(1.0, w), t * 0.15)
        if prev is not None:
            k = 1 - (beam - x) / tail             # 0 at the tail's end .. 1 at the beam
            a = max(0.0, min(1.0, k)) ** 1.6
            for wdt, al in ((7.0, 40), (2.2, 210)):
                painter.setPen(QPen(C(SCOPE_PH, int(al * a)), wdt, Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(prev, QPointF(x, y))
        prev = QPointF(x, y)
        x += step
    if 0 <= beam <= w:
        y = cy + amp * scope_wave(beam / max(1.0, w), t * 0.15)
        glow = QRadialGradient(QPointF(beam, y), 14)
        glow.setColorAt(0, C("#e8fff0", 230))
        glow.setColorAt(1, C(SCOPE_PH, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QPointF(beam, y), 14, 14)


def _static_layer(p, size: QSize) -> QPixmap:
    key = (p.id, p.backdrop, texture_on(p), paper_style(), size.width(), size.height())
    pm = _static_cache.get(key)
    if pm is not None:
        return pm
    if len(_static_cache) > 6:
        _static_cache.clear()
    w, h = max(1, size.width()), max(1, size.height())
    pm = QPixmap(w, h)
    pm.fill(C(p.library_bg))
    g = QPainter(pm)
    g.setRenderHint(QPainter.Antialiasing)
    kind = p.backdrop
    rnd = random.Random(7)
    if kind == "synthwave":
        lg = QLinearGradient(0, 0, 0, h)
        lg.setColorAt(0, C("#12002a"))
        lg.setColorAt(0.6, C("#2a0548"))
        lg.setColorAt(1, C("#4a0b52"))
        g.fillRect(pm.rect(), lg)
        # striped sun, top right
        r = min(w, h) * 0.32
        cx, cy = w * 0.82, h * 0.42
        sun = QLinearGradient(0, cy - r, 0, cy + r)
        sun.setColorAt(0, C("#ffcf3f", 90))
        sun.setColorAt(1, C("#ff2fa6", 90))
        path = QPainterPath()
        path.addEllipse(QPointF(cx, cy), r, r)
        stripes = QPainterPath()
        y = cy
        k = 0
        while y < cy + r:
            hgt = 6 + k * 2
            stripes.addRect(QRectF(cx - r, y, 2 * r, hgt * 0.45))
            y += hgt
            k += 1
        g.fillPath(path.subtracted(stripes), sun)
    elif kind == "graticule":
        _paint_graticule(g, w, h)
    elif kind == "phosphor":
        rg = QRadialGradient(QPointF(w / 2, h / 2), max(w, h) * 0.7)
        rg.setColorAt(0, C("#062a10"))
        rg.setColorAt(1, C("#020a03"))
        g.fillRect(pm.rect(), rg)
        g.setPen(Qt.NoPen)
        for y in range(0, h, 3):
            g.fillRect(QRectF(0, y, w, 1), C("#000000", 70))
    elif kind == "halftone":
        g.fillRect(pm.rect(), C("#ffe14d"))
        g.setPen(Qt.NoPen)
        g.setBrush(C("#e8b800"))
        for y in range(0, h, 12):
            for x in range((y // 12 % 2) * 6, w, 12):
                g.drawEllipse(QPointF(x, y), 2.4, 2.4)
    elif kind == "blueprint":
        g.fillRect(pm.rect(), C("#123d7a"))
        for step, a in ((20, 18), (100, 40)):
            g.setPen(QPen(C("#ffffff", a), 1))
            for x in range(0, w, step):
                g.drawLine(x, 0, x, h)
            for y in range(0, h, step):
                g.drawLine(0, y, w, y)
    elif kind in ("paper", "paper_dark"):
        dark = kind == "paper_dark"
        g.fillRect(pm.rect(), C(p.library_bg))
        dot = C("#ffffff", 9) if dark else C("#000000", 14)
        g.setPen(Qt.NoPen)
        g.setBrush(dot)
        for y in range(0, h, 5):
            for x in range(0, w, 5):
                g.drawRect(QRectF(x, y, 1, 1))
        if not dark:
            g.setPen(QPen(C("#e2a0a0", 70), 1))
            g.drawLine(40, 0, 40, h)
    elif kind == "washi":
        g.fillRect(pm.rect(), C("#f1ebdf"))
        for _ in range(int(w * h / 900)):
            x, y = rnd.uniform(0, w), rnd.uniform(0, h)
            ln = rnd.uniform(6, 26)
            ang = rnd.uniform(0, math.pi)
            g.setPen(QPen(C("#000000", rnd.randint(6, 14)), 0.8))
            g.drawLine(QPointF(x, y), QPointF(x + math.cos(ang) * ln, y + math.sin(ang) * ln))
        # faint 残光 down the left and an open brush ring bottom right
        f = QFont(tp.INK)
        f.setPixelSize(int(min(h * 0.11, 90)))
        g.setFont(f)
        g.setPen(C("#1a1714", 18))
        fm = QFontMetricsF(f)
        for i, ch in enumerate("残光"):
            g.drawText(QPointF(24, h * 0.3 + i * fm.height() * 1.1), ch)
        ring = QPen(C("#1a1714", 16), max(20, min(w, h) * 0.05), Qt.SolidLine, Qt.RoundCap)
        g.setPen(ring)
        rr = min(w, h) * 0.38
        g.drawArc(QRectF(w - rr * 1.3, h - rr * 1.2, rr * 2, rr * 2), 40 * 16, 290 * 16)
    elif kind in ("aero", "aero_dark"):
        lg = QLinearGradient(0, 0, 0, h)
        if kind == "aero":
            lg.setColorAt(0, C("#8fd3ff"))
            lg.setColorAt(0.45, C("#d8f3ff"))
            lg.setColorAt(1, C("#9ee6a8"))
        else:
            lg.setColorAt(0, C("#031522"))
            lg.setColorAt(0.55, C("#06283a"))
            lg.setColorAt(1, C("#0b3a2c"))
        g.fillRect(pm.rect(), lg)
        if kind == "aero_dark":                      # the aurora
            ag = QLinearGradient(w * 0.1, 0, w, 0)
            for t_, c_ in ((0, "#28d6a400"), (0.3, "#28d6a466"), (0.6, "#2b8cff55"), (0.85, "#9a5bff44"), (1, "#9a5bff00")):
                ag.setColorAt(t_, C(c_))
            g.setPen(Qt.NoPen)
            g.setBrush(ag)
            g.drawEllipse(QRectF(w * 0.15, -h * 0.25, w * 0.95, h * 0.55))
    elif kind == "grimoire":
        rg = QRadialGradient(QPointF(w / 2, h * 0.3), max(w, h) * 0.8)
        rg.setColorAt(0, C("#2a1f3a"))
        rg.setColorAt(0.6, C("#140f1e"))
        rg.setColorAt(1, C("#0a0710"))
        g.fillRect(pm.rect(), rg)
    elif kind == "brutalist":
        g.fillRect(pm.rect(), C("#ffffff"))
    elif kind == "halftone_dark":
        g.fillRect(pm.rect(), C(p.library_bg))
        g.setPen(Qt.NoPen)
        g.setBrush(C("#2a2f4a"))
        for y in range(0, h, 14):
            for x in range((y // 14 % 2) * 7, w, 14):
                g.drawEllipse(QPointF(x, y), 1.8, 1.8)
    elif kind in ("newsprint", "newsprint_dark"):
        dark = kind == "newsprint_dark"
        if texture_on(p):
            _paint_paper(g, w, h, p.library_bg, dark)
        else:
            g.fillRect(pm.rect(), C(p.library_bg))
    elif kind == "desktop":
        g.fillRect(pm.rect(), C(p.library_bg))
    elif kind == "stripes":
        g.fillRect(pm.rect(), C(p.library_bg))
        for y in range(0, h, 7):
            g.fillRect(QRectF(0, y + 6, w, 1), C("#dfe5ea"))
    elif kind == "flat":
        lg = QLinearGradient(0, 0, 0, h)
        lg.setColorAt(0, C(p.library_bg))
        lg.setColorAt(1, C(p.library_bg).darker(108))
        g.fillRect(pm.rect(), lg)
    elif kind == "linen":
        g.fillRect(pm.rect(), C(p.library_bg))
        for y in range(0, h, 3):
            g.fillRect(QRectF(0, y, w, 1), C("#ffffff", 9))
        for x in range(0, w, 3):
            g.fillRect(QRectF(x, 0, 1, h), C("#000000", 30))
        g.save()
        g.setCompositionMode(QPainter.CompositionMode_Overlay)
        g.setOpacity(0.25)
        g.drawTiledPixmap(QRectF(0, 0, w, h), _grain_tile(5, 97))
        g.restore()
        rg = QRadialGradient(QPointF(w / 2, 0), max(w, h))
        rg.setColorAt(0, C("#ffffff", 14))
        rg.setColorAt(1, C("#000000", 60))
        g.fillRect(pm.rect(), rg)
    elif kind == "stars":
        rg = QRadialGradient(QPointF(w * 0.8, h * 0.1), max(w, h))
        rg.setColorAt(0, C("#1d2a6b"))
        rg.setColorAt(0.4, C("#0a0f2e"))
        rg.setColorAt(1, C("#03040f"))
        g.fillRect(pm.rect(), rg)
        # ringed planet, top right
        r = min(w, h) * 0.24
        cx, cy = w + r * 0.15, -r * 0.2
        pg = QRadialGradient(QPointF(cx - r * 0.3, cy - r * 0.3), r * 1.4)
        pg.setColorAt(0, C("#7a8cff"))
        pg.setColorAt(0.55, C("#2b2f8a"))
        pg.setColorAt(0.8, C("#0a0d30"))
        g.setPen(Qt.NoPen)
        g.setBrush(pg)
        g.drawEllipse(QPointF(cx, cy), r, r)
        g.save()
        g.translate(cx, cy + r * 0.1)
        g.rotate(-14)
        g.setBrush(Qt.NoBrush)
        g.setPen(QPen(C("#b9c3ff", 70), 3))
        g.drawEllipse(QPointF(0, 0), r * 1.7, r * 0.22)
        g.restore()
    g.end()
    _static_cache[key] = pm
    return pm


_STAR_SEED: dict = {}


def _stars(w, h, n):
    key = (w // 50, h // 50, n)
    if key not in _STAR_SEED:
        rnd = random.Random(11)
        _STAR_SEED.clear()
        _STAR_SEED[key] = [(rnd.uniform(0, w), rnd.uniform(0, h), rnd.uniform(0.6, 1.8), rnd.uniform(0, 6.28),
                            rnd.uniform(0.6, 2.2)) for _ in range(n)]
    return _STAR_SEED[key]


def paint_backdrop(painter: QPainter, rect: QRectF, p=None, t: "float | None" = None) -> None:
    """Fill `rect` (the visible viewport, in the painter's coordinates) with
    the theme's backdrop. `t` = seconds, for the moving layer (None = still)."""
    p = p or tp.active()
    if p is None:
        return
    size = QSize(max(1, int(rect.width())), max(1, int(rect.height())))
    painter.drawPixmap(rect.topLeft(), _static_layer(p, size))
    if t is None or p.backdrop not in ANIMATED_BACKDROPS:
        return
    w, h = rect.width(), rect.height()
    painter.save()
    painter.translate(rect.topLeft())
    painter.setRenderHint(QPainter.Antialiasing)
    kind = p.backdrop
    if kind == "synthwave":
        # perspective grid rolling toward the viewer, bottom 40%
        horizon = h * 0.6
        pen = QPen(C("#ff2fa6", 110), 1.4)
        painter.setPen(pen)
        vx = w * 0.5
        for i in range(-14, 15):
            x2 = vx + i * w * 0.12
            painter.drawLine(QPointF(vx + i * 8, horizon), QPointF(x2, h))
        phase = (t * 0.6) % 1.0
        for j in range(12):
            z = (j + phase) / 12.0
            y = horizon + (h - horizon) * (z ** 2.2)
            painter.setPen(QPen(C("#ff2fa6", int(40 + 140 * z)), 1.4))
            painter.drawLine(QPointF(0, y), QPointF(w, y))
    elif kind == "phosphor":
        # a soft bright band rolling down, and a faint flicker
        y = (t * 60) % (h + 200) - 100
        g = QLinearGradient(0, y - 80, 0, y + 80)
        g.setColorAt(0, C("#39ff6a", 0))
        g.setColorAt(0.5, C("#39ff6a", 14))
        g.setColorAt(1, C("#39ff6a", 0))
        painter.fillRect(QRectF(0, y - 80, w, 160), g)
        if math.sin(t * 23) > 0.96:
            painter.fillRect(QRectF(0, 0, w, h), C("#39ff6a", 6))
    elif kind in ("aero", "aero_dark"):
        rnd = random.Random(5)
        for i in range(14):
            r = rnd.uniform(14, 70)
            x = rnd.uniform(0, w) + math.sin(t * 0.4 + i) * 18
            speed = rnd.uniform(8, 22)
            y = h + r - ((t * speed + rnd.uniform(0, h + 2 * r)) % (h + 2 * r))
            _bubble(painter, QPointF(x, y), r, dark=kind == "aero_dark")
    elif kind == "grimoire":
        rnd = random.Random(3)
        painter.setPen(Qt.NoPen)
        for i in range(40):
            x = (rnd.uniform(0, w) + t * rnd.uniform(-6, 6)) % w
            y = (rnd.uniform(0, h) - t * rnd.uniform(4, 14)) % h
            a = int(60 + 120 * (0.5 + 0.5 * math.sin(t * rnd.uniform(0.6, 1.6) + i)))
            painter.setBrush(QColor(233, 196, 106, a))
            painter.drawEllipse(QPointF(x, y), 1.4, 1.4)
    elif kind == "graticule":
        _paint_scope_trace(painter, w, h, t)
    elif kind == "stars":
        painter.setPen(Qt.NoPen)
        star = QColor(255, 255, 255)
        for (x, y, r, ph, sp) in _stars(int(w), int(h), int(w * h / 7000)):
            star.setAlpha(int(70 + 185 * (0.5 + 0.5 * math.sin(t * sp + ph))))
            painter.setBrush(star)
            painter.drawEllipse(QPointF(x, y), r, r)
    painter.restore()


def moving_rects(p, w: float, h: float, t: float) -> "list[QRect] | None":
    """Where the backdrop's MOVING layer draws at time t, in the same
    coordinates paint_backdrop uses (the viewport), as a list of small
    rectangles; None = "everywhere" (repaint the whole area).

    The driver used to repaint the whole visible backdrop every frame
    (~1.2 megapixels at 12 fps for a 1600x950 window, more at 2560x1440):
    the GUI thread spent most of each frame flushing pixels that hadn't
    changed, and clicks, hovers and scroll events waited behind it -- the
    "clunky and laggy" report. Now only the union of these rectangles at
    the previous and the current frame is repainted (the old positions must
    be erased, the new ones drawn). Must mirror paint_backdrop's geometry
    exactly; tests/test_theme_perf.py checks every changed pixel lies inside."""
    kind = p.backdrop
    out: list = []
    if kind == "synthwave":
        horizon = h * 0.6
        return [QRect(0, int(horizon) - 2, int(w) + 1, int(h - horizon) + 4)]
    if kind == "phosphor":
        y = (t * 60) % (h + 200) - 100
        out.append(QRect(0, int(y - 82), int(w) + 1, 166))
        return out
    if kind in ("aero", "aero_dark"):
        rnd = random.Random(5)
        for i in range(14):
            r = rnd.uniform(14, 70)
            x = rnd.uniform(0, w) + math.sin(t * 0.4 + i) * 18
            speed = rnd.uniform(8, 22)
            y = h + r - ((t * speed + rnd.uniform(0, h + 2 * r)) % (h + 2 * r))
            pad = r + 3
            out.append(QRect(int(x - pad), int(y - pad), int(2 * pad) + 2, int(2 * pad) + 2))
        return out
    if kind == "grimoire":
        rnd = random.Random(3)
        for i in range(40):
            x = (rnd.uniform(0, w) + t * rnd.uniform(-6, 6)) % w
            y = (rnd.uniform(0, h) - t * rnd.uniform(4, 14)) % h
            rnd.uniform(0.6, 1.6)
            out.append(QRect(int(x) - 3, int(y) - 3, 7, 7))
        return out
    if kind == "graticule":
        cy, amp, beam = _scope_trace_geom(w, h, t)
        tail = w * 0.55
        x0 = int(max(0.0, beam - tail)) - 16
        x1 = int(min(w, beam)) + 16
        if x1 > x0:
            out.append(QRect(x0, int(cy - amp - 18), x1 - x0, int(2 * amp + 36)))
        return out
    if kind == "stars":
        for (x, y, r, ph, sp) in _stars(int(w), int(h), int(w * h / 7000)):
            pad = r + 2
            out.append(QRect(int(x - pad), int(y - pad), int(2 * pad) + 2, int(2 * pad) + 2))
        return out
    return None


def _phosphor_flash(t: float) -> bool:
    return math.sin(t * 23) > 0.96


def _bubble(painter, c: QPointF, r: float, dark=False):
    g = QRadialGradient(QPointF(c.x() - r * 0.35, c.y() - r * 0.4), r * 1.3)
    g.setColorAt(0, C("#ffffff", 200 if not dark else 120))
    g.setColorAt(0.12, C("#ffffff", 90 if not dark else 40))
    g.setColorAt(0.55, C("#ffffff", 25 if not dark else 10))
    g.setColorAt(1, C("#ffffff", 80 if not dark else 40))
    painter.setPen(QPen(C("#ffffff", 140 if not dark else 70), 1))
    painter.setBrush(g)
    painter.drawEllipse(c, r, r)


class BackdropDriver(QObject):
    """Keeps a widget's moving backdrop going: repaints `target` ~15 times a
    second while it's visible, its window is active-or-visible, and Theme
    animations are on. Stops by itself when any of that stops being true."""

    def __init__(self, target: QWidget):
        super().__init__(target)
        self._target = target
        self._t0 = time.monotonic()
        self._last_t: "float | None" = None    # the time the previous frame was drawn for
        self._last_size = None
        self._timer = QTimer(self)
        self._timer.setInterval(int(1000 / FPS))
        self._timer.timeout.connect(self._tick)
        p = tp.active()
        if p is not None and p.backdrop in ANIMATED_BACKDROPS and _anim_on():
            self._timer.start()

    def now(self) -> "float | None":
        p = tp.active()
        if p is None or p.backdrop not in ANIMATED_BACKDROPS or not self._timer.isActive():
            return None
        return time.monotonic() - self._t0

    def _tick(self) -> None:
        w = self._target
        win = w.window()
        # only while afterglow is the focused window: behind a game (or any
        # other app) nothing moves and nothing is spent
        self.frame_region = None
        if w.isVisible() and win.isVisible() and not win.isMinimized() and win.isActiveWindow():
            moving = self.moving_region()
            self.frame_region = moving
            if moving is None:
                w.update(self.exposed_region(w))
            else:
                w.update(self.exposed_region(w).intersected(moving.translated(self.origin)))

    # the backdrop's own coordinates (the scroll viewport) -> the target's
    origin = QPoint(0, 0)
    area = QSize(0, 0)

    frame_region = None

    def moving_region(self) -> "QRegion | None":
        """What changes between the previous frame and this one, in the
        backdrop's own coordinates (see moving_rects). None = everything."""
        p = tp.active()
        t = self.now()
        full = None
        if p is None or t is None or self.area.isEmpty():
            return full
        size = (self.area.width(), self.area.height())
        prev = self._last_t if self._last_size == size else None
        self._last_t, self._last_size = t, size
        if prev is None:
            return full
        if p.backdrop == "phosphor" and _phosphor_flash(t) != _phosphor_flash(prev):
            return full
        region = QRegion()
        for when in (prev, t):
            rects = moving_rects(p, size[0], size[1], when)
            if rects is None:
                return full
            for r in rects:
                region = region.united(QRegion(r))
        return region

    @staticmethod
    def exposed_region(w: QWidget) -> QRegion:
        """The part of `w` the backdrop actually shows through: its visible
        area minus its visible child widgets (the cards). Repainting only that
        keeps the cards themselves from being redrawn on every frame."""
        vis = w.visibleRegion()
        if vis.isEmpty():
            return vis
        for child in w.children():
            if isinstance(child, QWidget) and child.isVisible() and not child.isWindow():
                vis = vis.subtracted(QRegion(child.geometry()))
        return vis


# ==========================================================================
# card frame (painted into VideoCard's cached background)
# ==========================================================================
def card_fill(color: QColor) -> QColor:
    """A card's own fill. (Newspaper's stories used to be see-through on the
    paper and didn't stand out from the page: they're their own lighter sheet
    now -- card_bg -- with the paper's grain on it, paint_card_frame.)"""
    return color


def info_fill(color: QColor) -> QColor:
    """The info box under a thumbnail: see-through on Newspaper's paper (the
    story's sheet, grain and all, shows through), else the theme's colour."""
    p = tp.active()
    if p is not None and ((p.texture and texture_on(p)) or p.decor == "column"):
        c = QColor(color)
        c.setAlpha(0)
        return c
    return color


def card_body_rect(rect) -> QRectF:
    """The card's own body inside its widget rect -- smaller by the hard
    shadow's offset (the shadow is drawn in the strip that's left)."""
    p = tp.active()
    r = QRectF(rect)
    if p is not None and p.shadow and p.shadow_offset:
        o = p.shadow_offset
        r.adjust(0, 0, -o, -o)
    return r


def paint_card_shadow(painter: QPainter, rect, radius: float) -> None:
    p = tp.active()
    if p is None or not p.shadow or not p.shadow_offset:
        return
    body = card_body_rect(rect)
    o = p.shadow_offset
    sh = body.translated(o, o)
    painter.save()
    if C(p.shadow).alpha() < 255:                     # soft: a few stacked, fading rects
        for i in range(4):
            c = C(p.shadow)
            c.setAlpha(int(c.alpha() * (1 - i / 4)))
            painter.fillPath(rounded_rect_path(sh.adjusted(-i, -i, i, i), radius + i), c)
    else:
        painter.fillPath(rounded_rect_path(sh, radius), C(p.shadow))
    painter.restore()


def paint_card_frame(painter: QPainter, rect, radius: float, favorite: bool, video_id: int, video_rect: QRectF) -> None:
    """Frame + decorations on top of the card's fill and thumbnail border."""
    p = tp.active()
    if p is None:
        return
    body = card_body_rect(rect)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    border = p.fav_border if (favorite and p.fav_border) else p.border
    if p.glow and border:
        g = C(p.glow)
        for wdt, a in ((10, 26), (6, 50), (3, 90)):
            g.setAlpha(a if not favorite else min(255, a + 30))
            painter.setPen(QPen(g, wdt))
            painter.drawPath(rounded_rect_path(body.adjusted(wdt / 2, wdt / 2, -wdt / 2, -wdt / 2), radius))
    if border and p.border_width > 0:
        bw = p.border_width
        painter.setPen(QPen(C(border), bw))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(rounded_rect_path(body.adjusted(bw / 2, bw / 2, -bw / 2, -bw / 2), radius))
    d = p.decor
    if d == "scope":
        # Conduit's scope cells: corner brackets in phosphor, with a glow, no box
        col = C(p.fav_border if favorite else SCOPE_PH)
        a = min(26.0, body.width() * 0.12)
        br = QPainterPath()
        x0, y0, x1, y1 = body.left() + 1.5, body.top() + 1.5, body.right() - 1.5, body.bottom() - 1.5
        for (cx, cy, sx, sy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x1, y1, -1, -1), (x0, y1, 1, -1)):
            br.moveTo(cx, cy + sy * a)
            br.lineTo(cx, cy)
            br.lineTo(cx + sx * a, cy)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(C(col.name(), 60), 6))
        painter.drawPath(br)
        painter.setPen(QPen(col, 2))
        painter.drawPath(br)
        painter.setPen(QPen(C("#1d6b3f", 120), 1, Qt.DotLine))
        painter.drawRect(body.adjusted(5, 5, -5, -5))
    elif d == "window":
        # raised bevel (light top-left, dark bottom-right), as the old desktop's windows
        b = body.adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(C("#ffffff"), 1))
        painter.drawLine(b.topLeft(), b.topRight())
        painter.drawLine(b.topLeft(), b.bottomLeft())
        painter.setPen(QPen(C("#000000"), 1))
        painter.drawLine(b.bottomLeft(), b.bottomRight())
        painter.drawLine(b.topRight(), b.bottomRight())
        b2 = b.adjusted(1, 1, -1, -1)
        painter.setPen(QPen(C("#dfdfdf"), 1))
        painter.drawLine(b2.topLeft(), b2.topRight())
        painter.drawLine(b2.topLeft(), b2.bottomLeft())
        painter.setPen(QPen(C("#808080"), 1))
        painter.drawLine(b2.bottomLeft(), b2.bottomRight())
        painter.drawLine(b2.topRight(), b2.bottomRight())
        # sunken edge around the thumbnail
        v = QRectF(video_rect).adjusted(-1.5, -1.5, 1.5, 1.5)
        painter.setPen(QPen(C("#808080"), 1))
        painter.drawLine(v.topLeft(), v.topRight())
        painter.drawLine(v.topLeft(), v.bottomLeft())
        painter.setPen(QPen(C("#ffffff"), 1))
        painter.drawLine(v.bottomLeft(), v.bottomRight())
        painter.drawLine(v.topRight(), v.bottomRight())
    elif d == "column":
        # each story is a clipping: its own (lighter) sheet, with the paper's
        # grain when the texture is on, a hairline edge and a thick rule on top
        dark = C(p.library_bg).lightness() < 128
        if texture_on(p):
            paint_paper_grain(painter, body, dark, strength=0.8)
        painter.setPen(QPen(C(p.text, 70), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(body.adjusted(0.5, 0.5, -0.5, -0.5))
        painter.setPen(QPen(C(p.text, 200), 2))
        painter.drawLine(QPointF(body.left() + 10, body.top() + 6), QPointF(body.right() - 10, body.top() + 6))
        if favorite:
            painter.setPen(QPen(C(p.highlight), 3))
            painter.drawLine(QPointF(body.left() + 6, body.top() + 1.5), QPointF(body.right() - 8, body.top() + 1.5))
    elif d == "dwg":
        # dimension line above the thumbnail; a dashed outline on approved (favourite) drawings
        y = video_rect.top() - 9
        painter.setPen(QPen(C(p.border, 160), 1))
        painter.drawLine(QPointF(video_rect.left(), y), QPointF(video_rect.right(), y))
        for x in (video_rect.left(), video_rect.right()):
            painter.drawLine(QPointF(x, y - 5), QPointF(x, y + 5))
        if favorite:
            painter.setPen(QPen(C("#ffd84a"), 2, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(body.adjusted(3, 3, -3, -3))
    elif d == "legendary" and favorite:
        g = QLinearGradient(body.topLeft(), body.bottomRight())
        for t_, c_ in ((0, "#ffb347"), (0.35, "#e9c46a"), (0.5, "#fff3c4"), (0.65, "#e9c46a"), (1, "#b8860b")):
            g.setColorAt(t_, C(c_))
        painter.setPen(QPen(QBrush(g), 3))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(rounded_rect_path(body.adjusted(1.5, 1.5, -1.5, -1.5), radius))
    painter.restore()


def paint_card_decor(painter: QPainter, rect, favorite: bool, video_id: int) -> None:
    """Decorations that sit ON TOP of a card's contents (drawn by CardFx):
    tape, stickers, the drawing number, the seal, the big index number."""
    p = tp.active()
    if p is None or not p.decor:
        return
    body = card_body_rect(rect)
    d = p.decor
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    if d == "scope":
        # the channel label, glowing, in the top-left padding: CH A, CH B ...
        f = QFont("VT323")
        f.setPixelSize(15)
        label = f"CH {chr(65 + (video_id % 26))}" + ("  ◆ TRIG" if favorite else "")
        r = QRectF(body.left() + 30, body.top() + 1, body.width() - 60, 14)
        painter.setFont(f)
        painter.setPen(C(SCOPE_PH, 60))
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            painter.drawText(r.translated(dx, dy), Qt.AlignLeft | Qt.AlignVCenter, label)
        painter.setPen(C(p.fav_border if favorite else SCOPE_PH))
        painter.drawText(r, Qt.AlignLeft | Qt.AlignVCenter, label)
    elif d == "window":
        # a title bar across the top padding with the three little buttons
        bar = QRectF(body.left() + 3, body.top() + 3, body.width() - 6, 16)
        lg = QLinearGradient(bar.left(), 0, bar.right(), 0)
        lg.setColorAt(0, C("#808080"))
        lg.setColorAt(1, C("#b5b5b5"))
        painter.fillRect(bar, lg)
        for i in range(3):
            bx = QRectF(bar.right() - 14 * (i + 1) - 1, bar.top() + 2, 12, 11)
            painter.fillRect(bx, C("#c0c0c0"))
            painter.setPen(QPen(C("#ffffff"), 1))
            painter.drawLine(bx.topLeft(), bx.topRight())
            painter.drawLine(bx.topLeft(), bx.bottomLeft())
            painter.setPen(QPen(C("#404040"), 1))
            painter.drawLine(bx.bottomLeft(), bx.bottomRight())
            painter.drawLine(bx.topRight(), bx.bottomRight())
        if favorite:
            _sticker(painter, QPointF(bar.left() + 10, bar.center().y()), 6, "★", "#ffd84a")
    elif d == "tape":
        tw, th = min(110.0, body.width() * 0.32), 26.0
        painter.translate(body.center().x(), body.top() + 6)
        painter.rotate(-4 + (video_id % 5) * 2)
        painter.fillRect(QRectF(-tw / 2, -th / 2, tw, th), C("#f3d27a", 150) if not tp._dark(p.app_bg) else C("#c9a24b", 120))
        painter.resetTransform()
        if favorite:
            _sticker(painter, QPointF(body.right() - 26, body.top() + 24), 18, "♥", "#e2675a")
    elif d == "dwg":
        label = f"DWG-{video_id:03d}"
        f = QFont(p.font_body)
        f.setPixelSize(11)
        fm = QFontMetricsF(f)
        bx = QRectF(body.right() - fm.horizontalAdvance(label) - 16, body.bottom() - 22, fm.horizontalAdvance(label) + 16, 22)
        painter.setPen(QPen(C(p.border), 2))
        painter.setBrush(C(p.card_bg))
        painter.drawRect(bx)
        painter.setFont(f)
        painter.drawText(bx, Qt.AlignCenter, label)
    elif d == "seal" and favorite:
        s = 36.0
        painter.translate(body.right() - s * 0.75, body.top() + s * 0.75)
        painter.rotate(-6)
        painter.setPen(Qt.NoPen)
        painter.setBrush(C("#b8221c", 235))
        painter.drawRoundedRect(QRectF(-s / 2, -s / 2, s, s), 4, 4)
        f = QFont(tp.INK)
        f.setPixelSize(int(s * 0.62))
        painter.setFont(f)
        painter.setPen(C("#fffaf0"))
        painter.drawText(QRectF(-s / 2, -s / 2, s, s), Qt.AlignCenter, "残")
        painter.resetTransform()
    elif d == "number":
        f = QFont(p.font_display)
        f.setPixelSize(40)
        painter.setFont(f)
        painter.setPen(C("#000000", 40))
        painter.drawText(body.adjusted(0, 4, -12, 0), Qt.AlignRight | Qt.AlignTop, f"{video_id % 100:02d}")
        if favorite:
            painter.fillRect(QRectF(body.left(), body.top(), body.width(), 8), C("#ff3300"))
    elif d == "caption" and favorite:
        _burst(painter, QPointF(body.right() - 30, body.top() + 28), 24, "#e3262f", "★")
    painter.restore()


def _sticker(painter, c, r, ch, color):
    painter.setPen(QPen(C("#00000033"), 1))
    painter.setBrush(C(color))
    painter.drawEllipse(c, r, r)
    f = QFont(tp.SYM)
    f.setPixelSize(int(r * 1.1))
    painter.setFont(f)
    painter.setPen(C("#ffffff"))
    painter.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), Qt.AlignCenter, ch)


def _burst_path(c: QPointF, r: float, n: int = 12, inner: float = 0.55) -> QPainterPath:
    path = QPainterPath()
    for i in range(n * 2):
        a = math.pi * i / n - math.pi / 2
        rr = r if i % 2 == 0 else r * inner
        pt = QPointF(c.x() + math.cos(a) * rr, c.y() + math.sin(a) * rr)
        (path.moveTo if i == 0 else path.lineTo)(pt)
    path.closeSubpath()
    return path


def _burst(painter, c, r, color, text=""):
    path = _burst_path(c, r)
    painter.setPen(QPen(C("#111111"), 2.5))
    painter.setBrush(C(color))
    painter.drawPath(path)
    if text:
        f = QFont("Bangers")
        f.setPixelSize(int(r * 0.8))
        painter.setFont(f)
        painter.setPen(C("#ffffff"))
        painter.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), Qt.AlignCenter, text)


# ==========================================================================
# per-card entrance + hover overlay
# ==========================================================================
ENTER_MS = {"fade": 380, "neon": 520, "scan": 520, "slam": 520, "draw": 700, "drop": 460, "bleed": 650,
            "float": 520, "shimmer": 700, "cut": 0, "twinkle": 600, "crt": 560}
LOOPING_HOVER = {"neon", "cursor", "shine", "sparkle", "orbit", "ring", "trace"}


class _Clock(QObject):
    """One 60 fps timer shared by every CardFx that is currently animating."""

    def __init__(self):
        super().__init__()
        self.subs: set = set()
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)

    def add(self, fx):
        self.subs.add(fx)
        if not self.timer.isActive():
            self.timer.start()

    def remove(self, fx):
        self.subs.discard(fx)
        if not self.subs:
            self.timer.stop()

    def _tick(self):
        for fx in list(self.subs):
            try:
                fx._step()
            except RuntimeError:                       # its C++ side is gone
                self.subs.discard(fx)
        if not self.subs:
            self.timer.stop()


_clock: "_Clock | None" = None
_stagger = {"t": 0.0, "n": 0}


def _get_clock() -> _Clock:
    global _clock
    if _clock is None:
        _clock = _Clock()
    return _clock


class CardFx(QWidget):
    """Transparent overlay covering a VideoCard: its entrance animation (once,
    when it first appears) and its hover effect. Mouse events pass through."""

    def __init__(self, card: QWidget, favorite: bool = False):
        super().__init__(card)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._card = card
        self._p = tp.active()
        self._fav = favorite
        self._enter_t = 1.0
        self._enter_start = None
        self._hover = 0.0
        self._hover_target = 0.0
        self._hover_t0 = time.monotonic()
        self._t0 = time.monotonic()
        self._last = time.monotonic()
        self._anim = _anim_on()
        kind = self._p.enter if self._p else "cut"
        if self._anim and ENTER_MS.get(kind, 0) > 0:
            self._enter_t = 0.0
        card.installEventFilter(self)
        self.setGeometry(card.rect())
        self.raise_()

    # ---- events from the card
    def eventFilter(self, obj, ev):
        et = ev.type()
        if et == ev.Type.Resize:
            self.setGeometry(self._card.rect())
        elif et == ev.Type.Show and self._enter_t < 1.0 and self._enter_start is None:
            # decided once the layout has placed the card: a card that isn't on
            # screen then (further down a long library) just appears, without an
            # entrance -- 300 cards all animating at once froze the window
            if not getattr(self, "_enter_pending", False):
                self._enter_pending = True
                QTimer.singleShot(0, self._begin_enter)
        elif et == ev.Type.Enter:
            self._set_hover(1.0)
        elif et == ev.Type.Leave:
            self._set_hover(0.0)
        return False

    def _begin_enter(self) -> None:
        self._enter_pending = False
        try:
            if self._enter_t >= 1.0 or self._enter_start is not None:
                return
            if not self._card.isVisible() or self._card.visibleRegion().isEmpty():
                self._enter_t = 1.0
                return
        except RuntimeError:
            return
        now = time.monotonic()
        if now - _stagger["t"] > 0.25:              # a new batch of cards: restart the stagger
            _stagger["n"] = 0
        _stagger["t"] = now
        self._enter_start = now + min(_stagger["n"], 12) * 0.045
        _stagger["n"] += 1
        _get_clock().add(self)

    def _set_hover(self, target: float):
        if self._p is None or self._p.hover in ("", "none"):
            return
        if target > 0 and self._hover <= 0:
            self._hover_t0 = time.monotonic()      # loops start from the beginning on each hover
        self._hover_target = target
        if not self._anim:
            self._hover = target
            self.update()
            return
        self._last = time.monotonic()
        _get_clock().add(self)

    def _step(self):
        now = time.monotonic()
        dt = now - self._last
        self._last = now
        busy = False
        if self._enter_t < 1.0 and self._enter_start is not None:
            ms = ENTER_MS.get(self._p.enter, 400) / 1000.0
            self._enter_t = 0.0 if now < self._enter_start else min(1.0, (now - self._enter_start) / ms)
            busy = busy or self._enter_t < 1.0
        if self._hover != self._hover_target:
            step = dt / 0.16
            self._hover = min(self._hover_target, self._hover + step) if self._hover_target > self._hover \
                else max(self._hover_target, self._hover - step)
            busy = True
        if self._hover > 0 and self._p.hover in LOOPING_HOVER:
            busy = True
        self.update()
        if not busy:
            _get_clock().remove(self)

    # ---- painting
    def paintEvent(self, _ev):
        p = self._p
        if p is None:
            return
        if self._enter_t < 1.0:
            # The entrance draws a cover over the card that fades away. It must
            # never be left there: if this card is being painted with its entrance
            # not started (its Show event was missed) start it now, and if the
            # entrance is unfinished but nothing is driving it any more (or it is
            # long overdue), it is over.
            now = time.monotonic()
            clock = _get_clock()
            if self._enter_start is None:
                self._enter_start = now
                clock.add(self)
            elif self not in clock.subs or now - self._enter_start > ENTER_MS.get(p.enter, 400) / 1000.0 + 1.5:
                self._enter_t = 1.0
        if self._enter_t >= 1.0 and self._hover <= 0 and not p.decor:
            return
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = card_body_rect(self.rect())
        rad = p.radius
        t = time.monotonic() - self._t0
        paint_card_decor(g, self.rect(), self._fav, int(self._card.property("video_id") or 0))
        if self._hover > 0:
            self._paint_hover(g, r, rad, self._hover, t)
        if self._enter_t < 1.0:
            self._paint_enter(g, QRectF(self.rect()), r, rad, self._enter_t)
        g.end()

    def _paint_enter(self, g, full, r, rad, e):
        p = self._p
        ease = 1 - (1 - e) ** 3
        cover = C(p.library_bg)
        kind = p.enter
        if kind in ("fade", "float", "twinkle", "neon", "drop", "shimmer"):
            cover.setAlpha(int(255 * (1 - ease)))
            if kind == "drop":
                g.fillRect(QRectF(full.left(), full.top(), full.width(), full.height() * (1 - ease)), C(p.library_bg))
            else:
                g.fillRect(full, cover)
            if kind == "neon" and e < 0.7:
                c = C(p.glow or p.border)
                c.setAlpha(int(220 * (1 - e / 0.7)))
                g.setPen(QPen(c, 4))
                g.drawPath(rounded_rect_path(r.adjusted(2, 2, -2, -2), rad))
            if kind == "shimmer":
                x = r.left() - r.width() * 0.4 + (r.width() * 1.8) * ease
                band = QLinearGradient(x - 60, 0, x + 60, 0)
                band.setColorAt(0, C("#fff3c4", 0))
                band.setColorAt(0.5, C("#fff3c4", int(150 * (1 - e))))
                band.setColorAt(1, C("#fff3c4", 0))
                g.save()
                g.setClipPath(rounded_rect_path(r, rad))
                g.fillRect(r, band)
                g.restore()
        elif kind == "scan":
            y = full.top() + full.height() * ease
            g.fillRect(QRectF(full.left(), y, full.width(), full.bottom() - y), C(p.library_bg))
            g.fillRect(QRectF(full.left(), y - 2, full.width(), 3), C("#39ff6a", 200))
        elif kind == "slam":
            if e < 0.18:
                g.fillRect(full, C("#ffffff", int(255 * (1 - e / 0.18))))
            if e < 0.9:
                k = math.sin(min(1.0, e / 0.5) * math.pi / 2)
                rr = 36 * k * (1.0 if e < 0.6 else (0.9 - e) / 0.3)
                if rr > 2:
                    g.save()
                    _burst(g, QPointF(r.right() - 42, r.top() + 40), rr, "#e3262f", "POW!")
                    g.restore()
        elif kind == "draw":
            per = 2 * (r.width() + r.height())
            drawn = per * min(1.0, e / 0.65)
            path = QPainterPath()
            pts = [r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft(), r.topLeft()]
            left = drawn
            path.moveTo(pts[0])
            for a, b in zip(pts, pts[1:]):
                seg = math.hypot(b.x() - a.x(), b.y() - a.y())
                if left >= seg:
                    path.lineTo(b)
                    left -= seg
                else:
                    f = left / seg
                    path.lineTo(QPointF(a.x() + (b.x() - a.x()) * f, a.y() + (b.y() - a.y()) * f))
                    break
            cover.setAlpha(int(255 * (1 - max(0.0, (e - 0.35) / 0.65))))
            g.fillRect(full, cover)
            g.setPen(QPen(C(p.border), 2))
            g.drawPath(path)
        elif kind == "crt":
            # power-on: a bright line opens across the middle, then the picture
            # opens up and down from it (Conduit's scope boot)
            bg = C(p.library_bg)
            cy = full.center().y()
            if e < 0.35:
                g.fillRect(full, bg)
                k = e / 0.35
                lw = full.width() * (1 - (1 - k) ** 2)
                g.fillRect(QRectF(full.center().x() - lw / 2, cy - 1, lw, 2), C("#d6ffe3"))
                g.fillRect(QRectF(full.center().x() - lw / 2, cy - 4, lw, 8), C(SCOPE_PH, 50))
            else:
                k = (e - 0.35) / 0.65
                k = 1 - (1 - k) ** 3
                cover = full.height() / 2 * (1 - k)
                g.fillRect(QRectF(full.left(), full.top(), full.width(), cover), bg)
                g.fillRect(QRectF(full.left(), full.bottom() - cover, full.width(), cover), bg)
                line = C("#d6ffe3", int(255 * (1 - k)))
                g.fillRect(QRectF(full.left(), full.top() + cover - 1, full.width(), 2), line)
                g.fillRect(QRectF(full.left(), full.bottom() - cover - 1, full.width(), 2), line)
        elif kind == "bleed":
            hole = QPainterPath()
            hole.addRect(full)
            rad_ = math.hypot(full.width(), full.height()) * 0.55 * ease
            circ = QPainterPath()
            circ.addEllipse(full.center(), rad_, rad_ * 0.85)
            g.fillPath(hole.subtracted(circ), C(p.library_bg))

    def _paint_hover(self, g, r, rad, h, t):
        p = self._p
        kind = p.hover
        if kind == "neon":
            pulse = 0.65 + 0.35 * math.sin(t * 5)
            c = C(p.fav_border if self._fav and p.fav_border else (p.glow or p.border))
            for wdt, a in ((14, 40), (8, 80), (4, 160)):
                c.setAlpha(int(a * h * pulse))
                g.setPen(QPen(c, wdt))
                g.drawPath(rounded_rect_path(r.adjusted(wdt / 2, wdt / 2, -wdt / 2, -wdt / 2), rad))
        elif kind == "cursor":
            g.setPen(QPen(C("#39ff6a", int(255 * h)), 1.5))
            g.drawRect(r.adjusted(0.75, 0.75, -0.75, -0.75))
            if int(t * 2.2) % 2 == 0:
                g.fillRect(QRectF(r.right() - 22, r.bottom() - 26, 12, 18), C("#39ff6a", int(230 * h)))
        elif kind == "pow":
            g.setPen(QPen(C("#e3262f", int(255 * h)), 4))
            g.drawPath(rounded_rect_path(r.adjusted(2, 2, -2, -2), rad))
            if h > 0.3:
                _burst(g, QPointF(r.left() + 30, r.top() + 30), 22 * h, "#ffe14d", "!")
        elif kind == "brackets":
            inset = 14 * (1 - h) + 4
            ln = 22.0
            g.setPen(QPen(C("#ffd84a", int(255 * h)), 2.5))
            for (x, y, dx, dy) in ((r.left() + inset, r.top() + inset, 1, 1), (r.right() - inset, r.top() + inset, -1, 1),
                                   (r.left() + inset, r.bottom() - inset, 1, -1),
                                   (r.right() - inset, r.bottom() - inset, -1, -1)):
                g.drawLine(QPointF(x, y), QPointF(x + dx * ln, y))
                g.drawLine(QPointF(x, y), QPointF(x, y + dy * ln))
        elif kind == "sketch":
            paint_sketch_hover(g, QRectF(self.rect()), h, getattr(self._card, "video_id", None) or id(self._card) % 9973)
        elif kind == "lift":
            c = C(p.highlight)
            c.setAlpha(int(200 * h))
            g.setPen(QPen(c, 3))
            g.drawPath(rounded_rect_path(r.adjusted(1.5, 1.5, -1.5, -1.5), rad))
        elif kind == "brush":
            y = r.bottom() - 7
            wdt = (r.width() - 40) * h
            path = QPainterPath()
            path.moveTo(r.left() + 20, y)
            path.cubicTo(r.left() + 20 + wdt * 0.3, y - 4, r.left() + 20 + wdt * 0.7, y + 3, r.left() + 20 + wdt, y - 1)
            g.setPen(QPen(C("#1a1714", 200), 5, Qt.SolidLine, Qt.RoundCap))
            g.drawPath(path)
        elif kind == "shine":
            g.save()
            g.setClipPath(rounded_rect_path(r, rad))
            # one sweep per period, faded in and out at its ends so the restart
            # back at the left edge is never visible (it used to jump there)
            period = 1.8
            ph = ((time.monotonic() - self._hover_t0) % period) / period
            x = r.left() - 60 + ph * (r.width() + 120)
            env = math.sin(math.pi * ph)
            band = QLinearGradient(x - 50, r.top(), x + 50, r.bottom())
            band.setColorAt(0, C("#ffffff", 0))
            band.setColorAt(0.5, C("#ffffff", int(90 * h * env)))
            band.setColorAt(1, C("#ffffff", 0))
            g.fillRect(r, band)
            g.restore()
            g.setPen(QPen(C(p.glow or "#7fd8ff", int(200 * h)), 2.5))
            g.drawPath(rounded_rect_path(r.adjusted(1, 1, -1, -1), rad))
        elif kind == "sparkle":
            rnd = random.Random(self._card.property("video_id") or 1)
            per = 2 * (r.width() + r.height())
            for i in range(7):
                d = (rnd.uniform(0, per) + t * 30) % per
                pt = _perimeter_point(r, d)
                a = 0.5 + 0.5 * math.sin(t * 4 + i * 1.7)
                s = 3 + 4 * a
                g.setPen(QPen(C("#fff3c4", int(255 * h * a)), 1.6))
                g.drawLine(QPointF(pt.x() - s, pt.y()), QPointF(pt.x() + s, pt.y()))
                g.drawLine(QPointF(pt.x(), pt.y() - s), QPointF(pt.x(), pt.y() + s))
        elif kind == "invert":
            g.setPen(QPen(C("#ff3300", int(255 * h)), 8))
            g.drawRect(r.adjusted(4, 4, -4, -4))
        elif kind == "titlebar":
            # the window becomes the active one: its title bar turns navy
            bar = QRectF(r.left() + 3, r.top() + 3, r.width() - 6 - 44, 16)
            lg = QLinearGradient(bar.left(), 0, bar.right() + 44, 0)
            lg.setColorAt(0, C("#000080", int(255 * h)))
            lg.setColorAt(1, C("#1084d0", int(255 * h)))
            g.fillRect(bar, lg)
        elif kind == "ring":
            # a soft blue ring that breathes while the pointer is over the tile
            pulse = 0.75 + 0.25 * math.sin((time.monotonic() - self._hover_t0) * 4)
            for wdt, a in ((9, 70), (4, 200)):
                c = C(p.highlight, int(a * h * pulse))
                g.setPen(QPen(c, wdt))
                g.setBrush(Qt.NoBrush)
                g.drawPath(rounded_rect_path(r.adjusted(wdt / 2, wdt / 2, -wdt / 2, -wdt / 2), rad))
        elif kind == "trace":
            # the card is probed: its brackets brighten into a full box and a
            # live trace runs along its foot
            vid = int(self._card.property("video_id") or 0)
            c = C(SCOPE_PH)
            g.setBrush(Qt.NoBrush)
            for wdt, a in ((7, 45), (2, 200)):
                g.setPen(QPen(C(c.name(), int(a * h)), wdt))
                g.drawRect(r.adjusted(1.5, 1.5, -1.5, -1.5))
            amp = 7.0 * h
            y0 = r.bottom() - 11
            path = QPainterPath()
            x = r.left() + 10
            first = True
            tt = time.monotonic() - self._hover_t0
            while x <= r.right() - 10:
                u = (x - r.left()) / max(1.0, r.width())
                y = y0 + amp * scope_wave(u, tt * 1.4, vid * 0.7)
                if first:
                    path.moveTo(x, y)
                    first = False
                else:
                    path.lineTo(x, y)
                x += 4
            for wdt, a in ((6, 50), (1.8, 230)):
                g.setPen(QPen(C(SCOPE_PH, int(a * h)), wdt, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                g.drawPath(path)
        elif kind == "orbit":
            per = 2 * (r.width() + r.height())
            for k in range(3):
                pt = _perimeter_point(r.adjusted(3, 3, -3, -3), (t * 260 - k * 14) % per)
                c = C("#ffd98a", int(255 * h * (1 - k * 0.3)))
                g.setPen(Qt.NoPen)
                g.setBrush(c)
                g.drawEllipse(pt, 3.2 - k * 0.8, 3.2 - k * 0.8)
            g.setPen(QPen(C("#4b5cff", int(160 * h)), 1.5))
            g.setBrush(Qt.NoBrush)
            g.drawPath(rounded_rect_path(r.adjusted(1, 1, -1, -1), rad))


def _perimeter_point(r: QRectF, d: float) -> QPointF:
    w, h = r.width(), r.height()
    d %= 2 * (w + h)
    if d < w:
        return QPointF(r.left() + d, r.top())
    d -= w
    if d < h:
        return QPointF(r.right(), r.top() + d)
    d -= h
    if d < w:
        return QPointF(r.right() - d, r.bottom())
    d -= w
    return QPointF(r.left(), r.bottom() - d)


# ==========================================================================
# Library header title
# ==========================================================================
class ThemeHeader(QWidget):
    """The theme's page title + subtitle, drawn in the Library header's free
    space (between the Local/Uploaded buttons and the toolbar)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._p = tp.active()
        self._count = 0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setMinimumWidth(0)
        self._blink = None
        if self._p is not None and self._p.title_style == "cursor" and _anim_on():
            self._blink = QTimer(self)
            self._blink.setInterval(530)
            self._blink.timeout.connect(self.update)
            self._blink.start()
        if self._p is not None and self._p.title_style == "scope" and _anim_on():
            self._scope_t0 = time.monotonic()
            self._sweep = QTimer(self)                  # the little screen's live trace
            self._sweep.setInterval(66)
            self._sweep.timeout.connect(self.update)
            self._sweep.start()
        if self._p is not None and self._p.title_style == "clock":
            self._minute = QTimer(self)                 # Channel's clock
            self._minute.setInterval(15000)
            self._minute.timeout.connect(self.update)
            self._minute.start()

    def set_count(self, n: int) -> None:
        if n != self._count:
            self._count = n
            self.update()

    def sizeHint(self):
        return QSize(200, 60)

    def paintEvent(self, _ev):
        p = self._p
        if p is None:
            return
        words = tp.words_of(p)
        title = words.get("header_title", "").replace("{count}", str(self._count))
        sub = words.get("header_sub", "").replace("{count}", str(self._count))
        if p.title_style in ("masthead", "titlebar", "clock", "leather", "scope"):
            g = QPainter(self)
            g.setRenderHint(QPainter.Antialiasing)
            g.setRenderHint(QPainter.TextAntialiasing)
            getattr(self, "_paint_" + p.title_style)(g, p, title, sub)
            g.end()
            return
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.TextAntialiasing)
        h = self.height()
        sub_px = max(10, h * 0.2)
        title_px = h * (0.62 if p.title_style not in ("brutal",) else 0.86)
        if p.title_style == "script":
            title_px = h * 0.78
        tf = tp.display_font(title_px, p)
        sf = QFont(p.font_body)
        sf.setPixelSize(max(11, int(sub_px)))
        tp.set_weight(sf, 600 if p.font_body.endswith(" AG") else 700)
        if p.title_style in ("chrome", "spaced", "underline"):
            sf.setLetterSpacing(QFont.PercentageSpacing, 140)
            sf.setCapitalization(QFont.AllUppercase)
        x = 18.0
        fm = QFontMetricsF(tf)
        avail = self.width() - x - 10
        while fm.horizontalAdvance(title) > avail and tf.pixelSize() > 10:
            tf.setPixelSize(tf.pixelSize() - 2)
            fm = QFontMetricsF(tf)
        base = h * 0.92
        has_sub = bool(sub) and h > 44 and p.title_style != "brutal"
        if has_sub:
            g.setFont(sf)
            if p.title_style == "comic":
                sfm = QFontMetricsF(sf)
                bx = QRectF(x, 2, sfm.horizontalAdvance(sub) + 16, sub_px + 8)
                g.setPen(QPen(C("#111111"), 2.5))
                g.setBrush(C("#ffffff"))
                g.drawRect(bx)
                g.setPen(C("#111111"))
                g.drawText(bx, Qt.AlignCenter, sub)
            else:
                g.setPen(C(p.muted if p.title_style != "spaced" else p.highlight))
                g.drawText(QPointF(x, sub_px + 2), sub)
        path = QPainterPath()
        path.addText(QPointF(x, base - fm.descent() * 0.6), tf, title)
        path.setFillRule(Qt.WindingFill)
        st = p.title_style
        if st == "chrome":
            for wdt, a in ((14, 40), (8, 70)):
                g.strokePath(path, QPen(C("#ff2fa6", a), wdt))
            g.save()
            g.translate(3, 3)
            g.fillPath(path, C("#7af3ff"))
            g.restore()
            br = path.boundingRect()
            lg = QLinearGradient(0, br.top(), 0, br.bottom())
            lg.setColorAt(0, C("#ffffff"))
            lg.setColorAt(0.48, C("#7af3ff"))
            lg.setColorAt(0.52, C("#ff2fa6"))
            lg.setColorAt(1, C("#ffcf3f"))
            g.fillPath(path, lg)
        elif st == "cursor":
            for wdt, a in ((8, 40),):
                g.strokePath(path, QPen(C("#39ff6a", a), wdt))
            g.fillPath(path, C("#39ff6a"))
            if self._blink is None or int(time.monotonic() * 1.9) % 2 == 0:
                br = path.boundingRect()
                g.fillRect(QRectF(br.right() + 6, br.top(), fm.horizontalAdvance("M") * 0.7, br.height()), C("#39ff6a"))
        elif st == "comic":
            g.save()
            g.translate(5, 5)
            g.fillPath(path, C("#e3262f"))
            g.restore()
            g.strokePath(path, QPen(C("#111111"), 6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            g.fillPath(path, C("#ffd23f" if tp._dark(p.library_bg) else "#ffffff"))   # dark mode: yellow ink
        elif st == "underline":
            g.fillPath(path, C(p.text))
            br = path.boundingRect()
            g.fillRect(QRectF(x, br.bottom() + 4, br.width() + 10, 2), C(p.text))
        elif st == "script":
            g.fillPath(path, C("#7a3b2e" if p.app_bg != "#141210" else "#f0b8a8"))
        elif st == "brush":
            br = path.boundingRect()
            stroke = QPainterPath()
            stroke.moveTo(br.left() - 6, br.bottom() + 6)
            stroke.cubicTo(br.left() + br.width() * 0.3, br.bottom() + 2, br.left() + br.width() * 0.7, br.bottom() + 10,
                           br.right() + 26, br.bottom() + 3)
            g.strokePath(stroke, QPen(C("#1a1714", 215), 9, Qt.SolidLine, Qt.RoundCap))
            g.fillPath(path, C("#1a1714"))
        elif st == "aero":
            dark = tp._dark(p.app_bg)
            for wdt, a in ((10, 70), (5, 120)):
                g.strokePath(path, QPen(C("#2b8cff" if dark else "#ffffff", a), wdt))
            g.fillPath(path, C("#ffffff" if dark else "#0d6aa8"))
        elif st == "gilded":
            g.save()
            g.translate(0, 2)
            g.fillPath(path, C("#5a4214"))
            g.restore()
            br = path.boundingRect()
            lg = QLinearGradient(0, br.top(), 0, br.bottom())
            lg.setColorAt(0, C("#fff3c4"))
            lg.setColorAt(0.5, C("#e9c46a"))
            lg.setColorAt(1, C("#b8860b"))
            g.fillPath(path, lg)
        elif st == "brutal":
            g.fillPath(path, C("#000000"))
        else:                                   # spaced / plain
            g.fillPath(path, C(p.text))
        g.end()


    # ---- the header styles that lay out their own block
    def _fit(self, font: QFont, text: str, avail: float) -> QFontMetricsF:
        fm = QFontMetricsF(font)
        while fm.horizontalAdvance(text) > avail and font.pixelSize() > 10:
            font.setPixelSize(font.pixelSize() - 2)
            fm = QFontMetricsF(font)
        return fm

    def _paint_scope(self, g, p, title, sub):
        """Oscilloscope: the title in glowing VT323, the readout line under it,
        and a little live screen (graticule + trace) at the right."""
        w, h = self.width(), self.height()
        scr_w = min(260.0, w * 0.34) if w > 420 else 0.0
        x = 14.0
        tf = tp.display_font(h * 0.6, p)
        fm = self._fit(tf, title, w - x - scr_w - 24)
        base = h * 0.62
        path = QPainterPath()
        path.addText(QPointF(x, base), tf, title)
        for wdt, a in ((8, 30), (4, 60)):
            g.strokePath(path, QPen(C(SCOPE_PH, a), wdt, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        g.fillPath(path, C("#d6ffe3"))
        sf = QFont(p.font_body)
        sf.setPixelSize(max(10, int(h * 0.17)))
        g.setFont(sf)
        g.setPen(C(p.muted))
        g.drawText(QRectF(x, base + 2, w - x - scr_w - 20, h - base - 2), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetricsF(sf).elidedText(sub, Qt.ElideRight, w - x - scr_w - 20))
        if scr_w <= 0:
            return
        scr = QRectF(w - scr_w - 6, 5, scr_w, h - 10)
        g.save()
        g.setClipRect(scr)
        g.fillRect(scr, C("#020b06"))
        g.setPen(QPen(C("#1d5a33", 120), 1))
        dv = scr.height() / 4
        xx = scr.left()
        while xx <= scr.right():
            g.drawLine(QPointF(xx, scr.top()), QPointF(xx, scr.bottom()))
            xx += dv
        for i in range(5):
            yy = scr.top() + i * dv
            g.drawLine(QPointF(scr.left(), yy), QPointF(scr.right(), yy))
        t = (time.monotonic() - getattr(self, "_scope_t0", 0.0)) if getattr(self, "_sweep", None) else 0.0
        path = QPainterPath()
        n = 90
        for i in range(n + 1):
            u = i / n
            px = scr.left() + u * scr.width()
            py = scr.center().y() + scr.height() * 0.32 * scope_wave(u, t, 1.3)
            if i == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        for wdt, a in ((6, 45), (1.6, 230)):
            g.setPen(QPen(C(SCOPE_PH, a), wdt, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            g.drawPath(path)
        g.restore()
        g.setPen(QPen(C("#1d6b3f"), 1.2))
        g.setBrush(Qt.NoBrush)
        g.drawRect(scr)

    def _paint_masthead(self, g, p, title, sub):
        """Newspaper: the title in blackletter between two rules, the edition line above."""
        w, h = self.width(), self.height()
        ink = C(p.text)
        sf = QFont(p.nav_font or p.font_body)
        sf.setPixelSize(max(9, int(h * 0.16)))
        sf.setLetterSpacing(QFont.PercentageSpacing, 115)
        sf.setCapitalization(QFont.AllUppercase)
        sfm = QFontMetricsF(sf)
        top = sfm.height() + 2 if h > 44 else 0.0
        if top:
            g.setFont(sf)
            g.setPen(C(p.muted))
            g.drawText(QRectF(8, 0, w - 16, top), Qt.AlignLeft | Qt.AlignVCenter, sub)
            g.drawText(QRectF(8, 0, w - 16, top), Qt.AlignRight | Qt.AlignVCenter,
                       time.strftime("%A, %B %d").upper() if not tp.plain_text() else "")
        tf = QFont(p.font_masthead or p.font_display)
        tf.setPixelSize(max(12, int((h - top) * 0.8)))
        fm = self._fit(tf, title, w - 24)
        rect = QRectF(0, top, w, h - top - 4)
        g.setFont(tf)
        g.setPen(ink)
        g.drawText(rect, Qt.AlignHCenter | Qt.AlignVCenter, title)
        g.fillRect(QRectF(8, h - 4, w - 16, 1), ink)
        g.fillRect(QRectF(8, h - 1.5, w - 16, 1.5), ink)
        if top:
            g.fillRect(QRectF(8, top, w - 16, 1), ink)

    def _paint_titlebar(self, g, p, title, sub):
        """Platinum 98: a navy window title bar, with the object count beside it."""
        w, h = self.width(), self.height()
        bh = min(30.0, h * 0.6)
        bar = QRectF(10, (h - bh) / 2, w - 20, bh)
        lg = QLinearGradient(bar.left(), 0, bar.right(), 0)
        lg.setColorAt(0, C("#000080"))
        lg.setColorAt(1, C("#1084d0"))
        g.fillRect(bar, lg)
        tf = QFont(p.font_display)
        tf.setPixelSize(int(bh * 0.55))
        tp.set_weight(tf, 700)
        g.setFont(tf)
        g.setPen(C("#ffffff"))
        text = f"{title} — {sub}" if sub else title
        self._fit(tf, text, bar.width() - 80)
        g.setFont(tf)
        g.drawText(bar.adjusted(10, 0, -70, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
        for i, ch in enumerate(("✕", "□", "_")):
            bx = QRectF(bar.right() - (i + 1) * (bh * 0.72) - 2, bar.top() + bh * 0.18, bh * 0.66, bh * 0.62)
            g.fillRect(bx, C("#c0c0c0"))
            g.setPen(QPen(C("#ffffff"), 1))
            g.drawLine(bx.topLeft(), bx.topRight())
            g.drawLine(bx.topLeft(), bx.bottomLeft())
            g.setPen(QPen(C("#404040"), 1))
            g.drawLine(bx.bottomLeft(), bx.bottomRight())
            g.drawLine(bx.topRight(), bx.bottomRight())
            f = QFont(tp.SYM)
            f.setPixelSize(int(bx.height() * 0.7))
            g.setFont(f)
            g.setPen(C("#000000"))
            g.drawText(bx, Qt.AlignCenter, ch)

    def _paint_clock(self, g, p, title, sub):
        """Channel: the title and count on the left, the time and date on the right."""
        w, h = self.width(), self.height()
        tf = tp.display_font(h * 0.42, p)
        g.setFont(tf)
        g.setPen(C(p.text))
        g.drawText(QRectF(18, 0, w * 0.6, h * 0.62), Qt.AlignLeft | Qt.AlignBottom, title)
        sf = QFont(p.font_body)
        sf.setPixelSize(max(11, int(h * 0.22)))
        g.setFont(sf)
        g.setPen(C(p.muted))
        g.drawText(QRectF(18, h * 0.62, w * 0.6, h * 0.38), Qt.AlignLeft | Qt.AlignTop, sub)
        cf = QFont(p.font_display)
        cf.setPixelSize(int(h * 0.55))
        g.setFont(cf)
        g.setPen(C("#8a96a2"))
        g.drawText(QRectF(0, 0, w - 18, h * 0.7), Qt.AlignRight | Qt.AlignBottom, time.strftime("%H:%M"))
        g.setFont(sf)
        g.setPen(C(p.muted))
        g.drawText(QRectF(0, h * 0.7, w - 18, h * 0.3), Qt.AlignRight | Qt.AlignTop, time.strftime("%a %m/%d"))

    def _paint_leather(self, g, p, title, sub):
        """Linen: a stitched brown leather strip with the title pressed into it."""
        w, h = self.width(), self.height()
        r = QRectF(4, 4, w - 8, h - 8)
        lg = QLinearGradient(0, r.top(), 0, r.bottom())
        lg.setColorAt(0, C("#7a4f2e"))
        lg.setColorAt(1, C("#5a3a21"))
        g.fillPath(rounded_rect_path(r, 6), lg)
        g.save()
        g.setClipPath(rounded_rect_path(r, 6))
        g.setCompositionMode(QPainter.CompositionMode_Overlay)
        g.setOpacity(0.35)
        g.drawTiledPixmap(r, _grain_tile(13, 64))
        g.restore()
        g.setPen(QPen(C("#f6e7d4", 130), 1.2, Qt.DashLine))
        g.setBrush(Qt.NoBrush)
        g.drawPath(rounded_rect_path(r.adjusted(5, 5, -5, -5), 4))
        tf = QFont(p.nav_font or p.font_body)
        tf.setPixelSize(max(12, int(h * 0.36)))
        tp.set_weight(tf, 700)
        g.setFont(tf)
        g.setPen(C("#000000", 160))
        text = f"{title}  ·  {sub}" if sub else title
        g.drawText(r.translated(0, -1), Qt.AlignCenter, text)
        g.setPen(C("#f6e7d4"))
        g.drawText(r, Qt.AlignCenter, text)


# ==========================================================================
# words on nav / tab buttons
# ==========================================================================
def _ink_edge(path: QPainterPath, a: QPointF, b: QPointF, rnd: random.Random, wobble: float) -> None:
    """One hand-ruled side: slightly uneven, overshooting a little at both ends."""
    dx, dy = b.x() - a.x(), b.y() - a.y()
    ln = max(1.0, math.hypot(dx, dy))
    ux, uy = dx / ln, dy / ln
    nx, ny = -uy, ux
    over = rnd.uniform(1.0, 3.2)
    n = max(3, int(ln / 18))
    for i in range(n + 1):
        f = i / n
        off = rnd.uniform(-wobble, wobble) if 0 < i < n else rnd.uniform(-wobble, wobble) * 0.5
        x = a.x() + dx * f + nx * off + (ux * -over if i == 0 else ux * over if i == n else 0)
        y = a.y() + dy * f + ny * off + (uy * -over if i == 0 else uy * over if i == n else 0)
        if i == 0:
            path.moveTo(x, y)
        else:
            path.lineTo(x, y)


def paint_ink_box(painter: QPainter, rect: QRectF, ink: QColor, checked: bool, hover: bool,
                  seed: int, dim: bool = False) -> None:
    """Newspaper's sidebar / Local-Uploaded buttons: a hollow box ruled in ink
    on the paper (no fill), each side a little uneven with a faint bleed; the
    selected one is a double rule, like a boxed headline."""
    rnd = random.Random(seed)
    r = rect.adjusted(3.5, 3.5, -3.5, -3.5)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    a = 150 if dim else 255
    if checked:
        wash = QColor(ink)
        wash.setAlpha(16)
        painter.fillRect(r, wash)
    corners = [r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft()]
    path = QPainterPath()
    for k in range(4):
        _ink_edge(path, corners[k], corners[(k + 1) % 4], rnd, 0.7)
    bleed = QColor(ink)
    bleed.setAlpha(int((70 if hover else 40) * a / 255))
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(bleed, 4.5 if checked else 3.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawPath(path)
    line = QColor(ink)
    line.setAlpha(a)
    painter.setPen(QPen(line, 2.6 if checked else 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawPath(path)
    if checked:
        inner = r.adjusted(5, 5, -5, -5)
        c2 = [inner.topLeft(), inner.topRight(), inner.bottomRight(), inner.bottomLeft()]
        path2 = QPainterPath()
        for k in range(4):
            _ink_edge(path2, c2[k], c2[(k + 1) % 4], rnd, 0.45)
        painter.setPen(QPen(line, 1.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(path2)
    painter.restore()


def paint_nav_label(painter: QPainter, rect: QRectF, glyph: "QPixmap | None", word: str, color: QColor,
                    glyph_size: int) -> None:
    """A tall sidebar button: glyph near the top, the word running down the
    rest of it. A wide button: glyph on the left, word to its right."""
    p = tp.active()
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    vertical = rect.height() > rect.width() * 1.8
    f = _nav_font(p)
    if vertical:
        gs = min(glyph_size, int(rect.width() * 0.62))
        top = rect.top() + rect.width() * 0.22
        if glyph is not None and not glyph.isNull():
            painter.drawPixmap(QRectF(rect.center().x() - gs / 2, top, gs, gs).toRect(), glyph)
        avail_len = rect.bottom() - (top + gs) - rect.width() * 0.3
        px = rect.width() * 0.34
        f.setPixelSize(int(px))
        fm = QFontMetricsF(f)
        while fm.horizontalAdvance(word) > avail_len and f.pixelSize() > 9:
            f.setPixelSize(f.pixelSize() - 1)
            fm = QFontMetricsF(f)
        painter.setFont(f)
        painter.setPen(color)
        cx = rect.center().x()
        cy = top + gs + (rect.bottom() - (top + gs)) / 2
        painter.translate(cx, cy)
        painter.rotate(90)
        painter.drawText(QRectF(-avail_len / 2 - 40, -fm.height() / 2, avail_len + 80, fm.height()), Qt.AlignCenter, word)
    else:
        gs = min(glyph_size, int(rect.height() * 0.66))
        x = rect.left() + rect.height() * 0.22
        if glyph is not None and not glyph.isNull():
            painter.drawPixmap(QRectF(x, rect.center().y() - gs / 2, gs, gs).toRect(), glyph)
        f.setPixelSize(int(rect.height() * 0.28))
        f.setLetterSpacing(QFont.PercentageSpacing, 100 + min(p.letter_spacing, 4))
        painter.setFont(f)
        painter.setPen(color)
        painter.drawText(QRectF(x + gs + 8, rect.top(), rect.right() - (x + gs + 8) - 8, rect.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, word)
    painter.restore()


def _nav_font(p, px: int = 10) -> QFont:
    if p.nav_font:
        f = QFont(p.nav_font)
        f.setPixelSize(px)
        tp.set_weight(f, 700)
        return f
    return tp.display_font(px, p)


def nav_word_width(word: str, height: int) -> int:
    p = tp.active()
    if p is None or not word:
        return 0
    f = _nav_font(p, max(9, int(height * 0.28)))
    f.setLetterSpacing(QFont.PercentageSpacing, 100 + min(p.letter_spacing, 4))
    return int(QFontMetricsF(f).horizontalAdvance(word)) + 18


class _BackdropPainter(QObject):
    """Paints the theme backdrop under a scroll area's content, fixed to the
    viewport (cards scroll over it). Installed as an event filter: the
    widget's own background fill happens first, its children paint after."""

    def __init__(self, container: QWidget, viewport: QWidget):
        super().__init__(container)
        self._container = container
        self._viewport = viewport
        self.driver = BackdropDriver(container)
        container.installEventFilter(self)
        viewport.installEventFilter(self)
        # (connected first: the driver's own tick then uses the current scroll offset)
        self.driver._timer.timeout.disconnect(self.driver._tick)
        self.driver._timer.timeout.connect(self._sync_driver)
        self.driver._timer.timeout.connect(self.driver._tick)
        self.driver._timer.timeout.connect(self._update_viewport)

    def _sync_driver(self) -> None:
        # the backdrop is laid out in the viewport; the driver repaints the container
        self.driver.origin = -self._container.pos()
        self.driver.area = self._viewport.size()

    def _update_viewport(self) -> None:
        # only where the viewport shows past the content (a short library)
        if self._viewport.isVisible() and self._viewport.window().isActiveWindow():
            r = QRegion(self._viewport.rect()).subtracted(QRegion(self._container.geometry()))
            if not r.isEmpty():
                moving = self.driver.frame_region      # computed by the driver's tick just before
                if moving is not None:
                    r = r.intersected(moving)
                if not r.isEmpty():
                    self._viewport.update(r)

    def eventFilter(self, obj, ev):
        if ev.type() == ev.Type.Paint:
            if obj is self._container:
                origin = -QPointF(self._container.pos())
            else:
                origin = QPointF(0, 0)
            g = QPainter(obj)
            paint_backdrop(g, QRectF(origin, QSize(self._viewport.size()).toSizeF()), t=self.driver.now())
            g.end()
        return False


def install_backdrop(container: QWidget, viewport: QWidget) -> "_BackdropPainter | None":
    if tp.active() is None:
        return None
    return _BackdropPainter(container, viewport)


# ==========================================================================
# Newspaper: cards as pencil-and-ink sketch boxes on the paper
# ==========================================================================
def sketch_cards() -> bool:
    """Newspaper (decor "column"): cards are drawn as sketched boxes, no fill."""
    p = tp.active()
    return p is not None and p.decor == "column"


def _sketch_box(painter: QPainter, r: QRectF, ink: QColor, rnd: random.Random, width: float,
                passes: int = 2, wobble: float = 1.1) -> None:
    """A box sketched by hand: each pass a slightly different, overshooting outline."""
    for i in range(passes):
        path = QPainterPath()
        jr = r.adjusted(rnd.uniform(-1.2, 1.2), rnd.uniform(-1.2, 1.2), rnd.uniform(-1.2, 1.2), rnd.uniform(-1.2, 1.2))
        c = [jr.topLeft(), jr.topRight(), jr.bottomRight(), jr.bottomLeft()]
        for k in range(4):
            _ink_edge(path, c[k], c[(k + 1) % 4], rnd, wobble)
        col = QColor(ink)
        col.setAlpha(int(ink.alpha() * (1.0 if i == 0 else 0.55)))
        painter.setPen(QPen(col, width if i == 0 else width * 0.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPath(path)


def _hatch(painter: QPainter, area: QRectF, ink: QColor, rnd: random.Random, gap: float = 5.0) -> None:
    """Quick diagonal pencil hatching filling `area` (the sketched shadow)."""
    painter.save()
    painter.setClipRect(area)
    pen = QPen(ink, 1.0, Qt.SolidLine, Qt.RoundCap)
    painter.setPen(pen)
    span = area.width() + area.height()
    t = -area.height()
    while t < area.width():
        x0 = area.left() + t + rnd.uniform(-0.8, 0.8)
        painter.drawLine(QPointF(x0, area.bottom()), QPointF(x0 + area.height(), area.top()))
        t += gap + rnd.uniform(-0.6, 0.6)
    painter.restore()
    del span


def sketch_body(rect) -> QRectF:
    """The sketched card's box inside the card's rect (room left for the hatched shadow)."""
    p = tp.active()
    o = float((p.shadow_offset if p else 4) or 4)
    return QRectF(rect).adjusted(4, 4, -4 - o, -4 - o)


def paint_sketch_hover(painter: QPainter, rect, h: float, seed: int) -> None:
    """Newspaper hover: its own thicker outline in red ink, sketched round the
    card's box (steady: the same strokes every frame), fading in."""
    p = tp.active()
    if p is None or h <= 0.01:
        return
    rnd = random.Random(int(seed or 0) * 104729 + 3)
    red = C(p.highlight)
    red.setAlpha(int(235 * h))
    body = sketch_body(rect).adjusted(-2.5, -2.5, 2.5, 2.5)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    _sketch_box(painter, body, red, rnd, 3.6, passes=2, wobble=1.3)
    painter.restore()


def paint_sketch_card(painter: QPainter, rect, video_rect: "QRectF | None", selected: bool,
                      unedited: bool, favorite: bool, seed: int) -> None:
    """Newspaper's card: no solid sheet -- a hand-sketched ink box on the paper,
    hatched pencil shading for its shadow, a sketched frame round the photo.
    Selected: a heavier double outline; unedited: the photo's frame in red ink;
    favourite: a red rule across the top."""
    p = tp.active()
    if p is None:
        return
    rnd = random.Random(int(seed or 0) * 7919 + 17)
    ink = C(p.text)
    o = float(p.shadow_offset or 4)
    body = sketch_body(rect)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    # pencil shading where the shadow was: right and bottom strips
    shade = QColor(ink)
    shade.setAlpha(55)
    _hatch(painter, QRectF(body.right() + 1, body.top() + o + 2, o + 1, body.height() - 1), shade, rnd)
    _hatch(painter, QRectF(body.left() + o + 2, body.bottom() + 1, body.width() - 1, o + 1), shade, rnd)
    # the faintest wash so text stays readable over the ruled lines
    wash = C(p.card_bg)
    wash.setAlpha(70)
    painter.fillRect(body.adjusted(2, 2, -2, -2), wash)
    # the box itself
    bleed = QColor(ink)
    bleed.setAlpha(35)
    painter.setPen(QPen(bleed, 4.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.drawRect(body)
    _sketch_box(painter, body, QColor(ink.red(), ink.green(), ink.blue(), 235), rnd, 2.3 if not selected else 3.2)
    if selected:
        _sketch_box(painter, body.adjusted(5, 5, -5, -5), QColor(ink.red(), ink.green(), ink.blue(), 200), rnd,
                    1.2, passes=1, wobble=0.8)
    if favorite:
        red = C(p.highlight)
        path = QPainterPath()
        _ink_edge(path, QPointF(body.left() + 10, body.top() + 7), QPointF(body.right() - 10, body.top() + 7), rnd, 0.9)
        painter.setPen(QPen(red, 2.4, Qt.SolidLine, Qt.RoundCap))
        painter.drawPath(path)
    if video_rect is not None and video_rect.width() > 0:
        v = QRectF(video_rect).adjusted(2, 2, -2, -2)
        if unedited:
            red = C(p.highlight)
            _sketch_box(painter, v, red, rnd, 2.6, passes=2, wobble=0.9)
        else:
            _sketch_box(painter, v, QColor(ink.red(), ink.green(), ink.blue(), 190), rnd, 1.2, passes=2, wobble=0.8)
    painter.restore()
