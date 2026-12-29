"""
Filter icons, auto-cropped to a shape.

Each filter can have its icon cropped to a circle, a hexagon or a squircle
(Settings > Filters, the row's "Crop" box), or every icon can be cropped to one
shape ("Crop All Filter Icons"). With every icon cropped, each filter also gets
a background colour inside the shape -- by default the opposite of the icon's
most common colour, so a glyph on a transparent background still reads as a
filled badge.

"Auto" crop:
  1. transparent margins are trimmed off first, so the shape hugs the artwork;
  2. an icon that is (nearly) opaque over that area -- a photo, a screenshot --
     is scaled to COVER the shape and cropped by it (centred);
  3. an icon with real transparency -- a logo, a glyph -- is scaled to FIT
     inside the shape (with a little room) so none of it is cut off, over the
     background when there is one.

"Color" (per filter): every pixel's red, green and blue are multiplied by the
colour's (value / 255) -- as if the icon were lit by that colour. 255, 255, 255
leaves it as it is; 0, 0, 125 keeps only blue, at about half its brightness.
Transparency is untouched.

"Glow" (per filter, 0-100 %): the bright parts of the icon (after Color) are
blurred and added back on top, so they glow in their own colours.
"Backglow" (per filter: a colour and 0-100 %): the icon's silhouette, filled
with that colour and blurred, drawn behind it -- a halo.
Both are drawn inside the icon's square (a cropped shape's corners, a logo's
transparent margin), and are part of the cache key.

filter_icon() is the one entry point (Library cards, the Library's filter menu,
the filters panel, the Settings rows); results are cached by file, its mtime,
shape, size and background.
"""
from __future__ import annotations

import colorsys
import math
import os
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap

SHAPES = ("circle", "hexagon", "squircle")
SHAPE_LABELS = (("None", ""), ("Circle", "circle"), ("Hexagon", "hexagon"), ("Squircle", "squircle"))

# Fraction of the square that a centred square fits inside each shape (for "fit").
_INNER = {"circle": 1 / math.sqrt(2), "hexagon": 0.80, "squircle": 0.84}
_FIT_ROOM = 0.92            # and a little room inside that
_OPAQUE_COVERAGE = 0.90     # >= this share of opaque pixels (after trimming) = a photo: cover


# ---------------------------------------------------------------- shapes

def shape_path(shape: str, rect: QRectF) -> QPainterPath:
    path = QPainterPath()
    cx, cy = rect.center().x(), rect.center().y()
    rx, ry = rect.width() / 2, rect.height() / 2
    if shape == "circle":
        path.addEllipse(rect)
    elif shape == "hexagon":
        # pointy-top regular hexagon, as tall as the square, centred
        r = ry
        pts = [QPointF(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))
               for a in range(-90, 270, 60)]
        path.moveTo(pts[0])
        for p in pts[1:]:
            path.lineTo(p)
        path.closeSubpath()
    elif shape == "squircle":
        # superellipse |x|^4 + |y|^4 = 1
        n = 4.0
        steps = 160
        for i in range(steps):
            t = 2 * math.pi * i / steps
            c, s = math.cos(t), math.sin(t)
            x = cx + rx * math.copysign(abs(c) ** (2 / n), c)
            y = cy + ry * math.copysign(abs(s) ** (2 / n), s)
            (path.moveTo if i == 0 else path.lineTo)(QPointF(x, y))
        path.closeSubpath()
    else:
        path.addRect(rect)
    return path


# ---------------------------------------------------------------- analysis

def _small(image: QImage, edge: int = 96) -> QImage:
    if max(image.width(), image.height()) > edge:
        image = image.scaled(edge, edge, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return image.convertToFormat(QImage.Format_ARGB32)


def _content_box(image: QImage) -> tuple[QRectF, float]:
    """(bounding box of the non-transparent pixels in `image`'s coordinates,
    share of opaque pixels inside it)."""
    small = _small(image)
    w, h = small.width(), small.height()
    xs, ys, opaque = [], [], 0
    for y in range(h):
        for x in range(w):
            a = small.pixelColor(x, y).alpha()
            if a > 16:
                xs.append(x); ys.append(y)
                if a > 200:
                    opaque += 1
    if not xs:
        return QRectF(0, 0, image.width(), image.height()), 0.0
    x0, x1, y0, y1 = min(xs), max(xs) + 1, min(ys), max(ys) + 1
    coverage = opaque / max(1, (x1 - x0) * (y1 - y0))
    sx, sy = image.width() / w, image.height() / h
    return QRectF(x0 * sx, y0 * sy, (x1 - x0) * sx, (y1 - y0) * sy), coverage


def dominant_color(image: QImage) -> "QColor | None":
    """The icon's most common colour: visible pixels bucketed (4 bits a
    channel), the biggest bucket's average."""
    small = _small(image, 64)
    buckets: Counter = Counter()
    sums: dict = {}
    for y in range(small.height()):
        for x in range(small.width()):
            c = small.pixelColor(x, y)
            if c.alpha() < 128:
                continue
            key = (c.red() >> 4, c.green() >> 4, c.blue() >> 4)
            buckets[key] += 1
            s = sums.setdefault(key, [0, 0, 0])
            s[0] += c.red(); s[1] += c.green(); s[2] += c.blue()
    if not buckets:
        return None
    key, n = buckets.most_common(1)[0]
    s = sums[key]
    return QColor(s[0] // n, s[1] // n, s[2] // n)


def opposite_color(color: QColor) -> QColor:
    """The complementary hue with the lightness flipped -- and pushed apart
    when the two would end up close (a mid grey's "opposite" is otherwise
    the same grey)."""
    h, l, s = colorsys.rgb_to_hls(color.redF(), color.greenF(), color.blueF())
    h2 = (h + 0.5) % 1.0
    l2 = 1.0 - l
    if abs(l2 - l) < 0.4:
        l2 = 0.85 if l < 0.5 else 0.15
    r, g, b = colorsys.hls_to_rgb(h2, l2, s)
    return QColor.fromRgbF(r, g, b)


def _mtime(path: str) -> int:
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


_bg_cache: dict = {}


def default_background(path: str) -> QColor:
    """The automatic background for this icon: the opposite of its most common colour."""
    key = (path, _mtime(path))
    if key not in _bg_cache:
        image = QImage(path)
        dom = dominant_color(image) if not image.isNull() else None
        _bg_cache[key] = opposite_color(dom) if dom is not None else QColor("#808080")
    return QColor(_bg_cache[key])


# ---------------------------------------------------------------- rendering

_shaped_cache: dict = {}


def shaped_icon(path: str, shape: str, size: int, background: "QColor | None" = None,
                tint: str = "") -> "QPixmap | None":
    """`path` auto-cropped to `shape` on a size x size transparent square (see
    the module docstring), over `background` when given, its Color applied."""
    key = (path, _mtime(path), shape, size, background.name(QColor.HexArgb) if background else "", tint)
    if key in _shaped_cache:
        return _shaped_cache[key]
    image = _load(path, tint)
    if image.isNull():
        return None
    content, coverage = _content_box(image)
    out = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    square = QRectF(0, 0, size, size)
    clip = shape_path(shape, square)
    if background is not None:
        p.fillPath(clip, background)
    p.setClipPath(clip)
    cw, ch = max(1.0, content.width()), max(1.0, content.height())
    if coverage >= _OPAQUE_COVERAGE:
        # cover: the content's centred square fills the shape
        side = min(cw, ch)
        src = QRectF(content.center().x() - side / 2, content.center().y() - side / 2, side, side)
        p.drawImage(square, image, src)
    else:
        # fit inside the shape, centred
        box = size * _INNER.get(shape, 1.0) * _FIT_ROOM
        scale = box / max(cw, ch)
        w, h = cw * scale, ch * scale
        p.drawImage(QRectF((size - w) / 2, (size - h) / 2, w, h), image, content)
    p.end()
    pixmap = QPixmap.fromImage(out)
    _shaped_cache[key] = pixmap
    return pixmap


def parse_tint(text: str) -> str:
    """A Color as typed: "0, 0, 125" (0-255 each) or "#00007d". Returns
    "#rrggbb", "" for empty, or None when it isn't a colour."""
    text = (text or "").strip()
    if not text:
        return ""
    parts = [x for x in text.replace(";", ",").replace(" ", ",").split(",") if x]
    if len(parts) == 3 and all(x.lstrip("-").isdigit() for x in parts):
        r, g, b = (max(0, min(255, int(x))) for x in parts)
        return f"#{r:02x}{g:02x}{b:02x}"
    c = QColor(text)
    return c.name() if c.isValid() else None


def tint_text(hex_color: str) -> str:
    """"#00007d" -> "0, 0, 125" (how the Color box shows it)."""
    c = QColor(hex_color or "")
    return f"{c.red()}, {c.green()}, {c.blue()}" if hex_color and c.isValid() else ""


def tint_image(image: QImage, color: "QColor | str | None") -> QImage:
    """`image` with each channel multiplied by color's / 255 (alpha kept)."""
    c = QColor(color) if color else QColor()
    if image.isNull() or not c.isValid() or (c.red(), c.green(), c.blue()) == (255, 255, 255):
        return image
    import numpy as np
    img = image.convertToFormat(QImage.Format_RGBA8888)
    w, h = img.width(), img.height()
    bpl = img.bytesPerLine()
    arr = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h).reshape(h, bpl)[:, : w * 4]
    arr = arr.reshape(h, w, 4).astype(np.uint16)
    mul = np.array([c.red(), c.green(), c.blue()], dtype=np.uint16)
    arr[..., :3] = (arr[..., :3] * mul + 127) // 255
    out = np.ascontiguousarray(arr.astype(np.uint8))
    result = QImage(out.data, w, h, w * 4, QImage.Format_RGBA8888)
    return result.copy()   # own the pixels (out goes away)


_tinted_cache: dict = {}


def _load(path: str, tint: str = "") -> QImage:
    if not tint:
        return QImage(path)
    key = (path, _mtime(path), tint)
    if key not in _tinted_cache:
        if len(_tinted_cache) > 200:
            _tinted_cache.clear()
        _tinted_cache[key] = tint_image(QImage(path), tint)
    return _tinted_cache[key]


# ---------------------------------------------------------------- glow

def _blur(a, radius: float):
    """~Gaussian blur of a (h, w[, c]) float array: three box blurs per axis."""
    import numpy as np
    r = max(1, int(round(radius / 1.7)))
    for axis in (0, 1):
        for _ in range(3):
            pad = [(0, 0)] * a.ndim
            pad[axis] = (r + 1, r)
            c = np.cumsum(np.pad(a, pad), axis=axis)
            n = a.shape[axis]
            a = (np.take(c, range(2 * r + 1, 2 * r + 1 + n), axis=axis)
                 - np.take(c, range(0, n), axis=axis)) / (2 * r + 1)
    return a


def parse_glow(value) -> dict:
    """The stored Glow settings ({"glow": %, "back": "#rrggbb", "back_amt": %})
    from the database's JSON text (or a dict); missing/invalid -> off."""
    import json
    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else {}
        except ValueError:
            value = {}
    value = value if isinstance(value, dict) else {}
    try:
        glow = max(0, min(100, int(value.get("glow") or 0)))
        amt = max(0, min(100, int(value.get("back_amt", 100) if value.get("back_amt") is not None else 100)))
    except (TypeError, ValueError):
        glow, amt = 0, 100
    back = value.get("back") or ""
    back = QColor(back).name() if back and QColor(back).isValid() else ""
    over = value.get("over", True)
    return {"glow": glow, "back": back, "back_amt": amt, "over": over is not False}


def glow_key(g: dict) -> str:
    g = parse_glow(g)
    if not g["glow"] and not g["back"]:
        return ""
    return f"g{g['glow']}{'' if g['over'] else 'u'}b{g['back']}{g['back_amt'] if g['back'] else ''}"


def apply_glow(image: QImage, g: dict) -> QImage:
    """`image` (the finished icon) with its Glow and Backglow (see the module
    docstring). Returns `image` unchanged when both are off."""
    g = parse_glow(g)
    if image.isNull() or (not g["glow"] and not (g["back"] and g["back_amt"])):
        return image
    import numpy as np
    img = image.convertToFormat(QImage.Format_RGBA8888_Premultiplied)
    w, h = img.width(), img.height()
    bpl = img.bytesPerLine()
    px = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h).reshape(h, bpl)[:, : w * 4]
    base = px.reshape(h, w, 4).astype(np.float32) / 255.0        # premultiplied
    size = max(w, h)
    out = base.copy()
    if g["glow"]:
        a = base[..., 3]
        rgb = base[..., :3] / np.maximum(a, 1e-6)[..., None]       # straight colour
        # bright = a strong channel (so a vivid red after Color counts, not just white)
        bright_v = 0.7 * rgb.max(axis=2) + 0.3 * (rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32))
        m = np.clip((bright_v - 0.5) / 0.4, 0.0, 1.0) ** 1.5 * a   # the bright parts
        bright = np.concatenate([rgb * m[..., None], m[..., None]], axis=2)
        k = g["glow"] / 100.0 * 1.4
        glow = np.clip(_blur(bright, size * 0.08) * k + _blur(bright, size * 0.025) * k * 0.5, 0.0, 1.0)
        # screen (brightens, never blows out). "Glow Over the Icon" (default)
        # spreads it across the artwork too; off, it's mostly around it, so the
        # icon's own colours aren't lightened
        spread = 1.0 if g["over"] else (1.0 - 0.7 * base[..., 3:4])
        out = out + glow * (1.0 - out) * spread
    if g["back"] and g["back_amt"]:
        c = QColor(g["back"])
        col = np.array([c.redF(), c.greenF(), c.blueF()], dtype=np.float32)
        halo = np.clip(_blur(base[..., 3], size * 0.11) * (g["back_amt"] / 100.0) * 1.8, 0.0, 1.0)
        layer = np.concatenate([col * halo[..., None], halo[..., None]], axis=2)
        out = out + layer * (1.0 - np.clip(out[..., 3:4], 0.0, 1.0))  # behind the icon
    out[..., 3] = np.clip(out[..., 3], 0.0, 1.0)
    out[..., :3] = np.minimum(np.clip(out[..., :3], 0.0, 1.0), out[..., 3:4])
    data = np.ascontiguousarray((out * 255.0 + 0.5).astype(np.uint8))
    return QImage(data.data, w, h, w * 4, QImage.Format_RGBA8888_Premultiplied).copy()


_glow_cache: dict = {}


def _glowed(pixmap: "QPixmap | None", g: dict, key: tuple) -> "QPixmap | None":
    if pixmap is None or not glow_key(g):
        return pixmap
    k = key + (glow_key(g),)
    hit = _glow_cache.get(k)
    if hit is None:
        if len(_glow_cache) > 400:
            _glow_cache.clear()
        hit = QPixmap.fromImage(apply_glow(pixmap.toImage(), g))
        _glow_cache[k] = hit
    return hit


class IconStyles:
    """Snapshot of how filter icons are cropped: the global "Crop All Filter
    Icons" shape and each filter's own shape / background."""

    def __init__(self, crop_all: str = "", per_tag: "dict | None" = None, tints: "dict | None" = None,
                 glows: "dict | None" = None):
        self.crop_all = crop_all if crop_all in SHAPES else ""
        self.per_tag = per_tag or {}
        self.tints = tints or {}
        self.glows = glows or {}

    @classmethod
    def load(cls, settings=None) -> "IconStyles":
        from .. import config, library
        settings = settings or config.load_readonly()
        return cls(getattr(settings.filter_display, "crop_all_icons", ""), library.tag_icon_styles(),
                   library.tag_icon_tints(), library.tag_icon_glows())

    def glow(self, tag: str) -> dict:
        return parse_glow(self.glows.get(tag))

    def tint(self, tag: str) -> str:
        c = self.tints.get(tag) or ""
        return QColor(c).name() if c and QColor(c).isValid() else ""

    def resolve(self, tag: str, path: str) -> tuple[str, "QColor | None"]:
        """(shape or "", background or None) for this filter's icon."""
        shape, bg = self.per_tag.get(tag, ("", ""))
        if self.crop_all:
            color = QColor(bg) if bg and QColor(bg).isValid() else default_background(path)
            return self.crop_all, color
        return (shape if shape in SHAPES else ""), None

    def key(self, tag: str) -> str:
        """Changes whenever this filter's icon would look different (cache keys)."""
        shape, bg = self.per_tag.get(tag, ("", ""))
        return f"{self.crop_all}|{shape}|{bg if self.crop_all else ''}|{self.tint(tag)}|{glow_key(self.glows.get(tag))}"

    def signature(self) -> tuple:
        return (self.crop_all, tuple(sorted(self.per_tag.items())), tuple(sorted(self.tints.items())),
                tuple(sorted((k, glow_key(v)) for k, v in self.glows.items())))


def filter_icon(tag: str, path: "str | None", size: int, styles: "IconStyles | None" = None) -> "QPixmap | None":
    """The icon to show for `tag`: cropped to its shape when it has one, else
    the image itself scaled to fit `size`. None when there is no usable icon."""
    if not path or not Path(path).exists():
        return None
    styles = styles or IconStyles.load()
    g = styles.glow(tag)
    if glow_key(g):
        key = (path, _mtime(path), size, styles.key(tag))
        return _glowed(_plain_icon(tag, path, size, styles), g, key)
    return _plain_icon(tag, path, size, styles)


def _plain_icon(tag: str, path: str, size: int, styles: "IconStyles") -> "QPixmap | None":
    shape, bg = styles.resolve(tag, path)
    tint = styles.tint(tag)
    if shape:
        return shaped_icon(path, shape, size, bg, tint)
    if tint:
        image = _load(path, tint)
        if image.isNull():
            return None
        return QPixmap.fromImage(image.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    pixmap = QPixmap(path)
    if pixmap.isNull():
        return None
    return pixmap.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
