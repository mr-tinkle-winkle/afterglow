"""
Oscilloscope theme (after Conduit's Oscilloscope skin), Newspaper's lined /
newsprint paper on the whole window, and Settings' lazily built tabs.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_scope_theme.py
"""
import os, sys, tempfile, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="scope_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtCore import QRectF, QSize
from PySide6.QtGui import QImage, QPainter, QColor, QFontDatabase
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config
db.init_db()
from afterglow.gui import theme_presets as tp, theme_fx, fonts

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents(); time.sleep(0.005)


fonts.load_bundled_fonts()
fams = set(QFontDatabase.families())
check("VT323" in fams and "Space Mono" in fams, "VT323 and Space Mono are bundled")
p = tp.PRESETS.get("scope")
check(p is not None and "scope" in tp.ORDER and p.backdrop == "graticule" and p.enter == "crt"
      and p.hover == "trace" and p.decor == "scope" and p.title_style == "scope", "Oscilloscope is offered, with its own effects")
check("graticule" in theme_fx.ANIMATED_BACKDROPS and "trace" in theme_fx.LOOPING_HOVER and "crt" in theme_fx.ENTER_MS,
      "...a moving trace, a looping hover, a power-on entrance")

# the graticule: dark green with grid lines
img = QImage(640, 400, QImage.Format_ARGB32)
g = QPainter(img); theme_fx._paint_graticule(g, 640, 400); g.end()
c = QColor(img.pixel(320, 200)); corner = QColor(img.pixel(3, 3))
check(c.green() > c.red() and c.green() > c.blue() and c.lightness() > corner.lightness(),
      "graticule: green centre axes over a dark, vignetted screen")
# the trace's repaint area contains every pixel it draws
for t in (0.3, 1.1, 1.9):
    a = QImage(640, 400, QImage.Format_ARGB32); a.fill(0)
    g = QPainter(a); theme_fx._paint_scope_trace(g, 640, 400, t); g.end()
    rects = theme_fx.moving_rects(p, 640, 400, t)
    bad = 0
    for y in range(0, 400, 2):
        for x in range(0, 640, 2):
            if QColor.fromRgba(a.pixel(x, y)).alpha() > 8 and not any(r.contains(x, y) for r in rects):
                bad += 1
    check(bad == 0, f"the moving trace stays inside its repaint area (t={t})")

# Newspaper paper: lined by default, newsprint on request; the tile is seamless
check(config.load().appearance.paper_style == "lined", "Paper: Lined by default")
tile = theme_fx.paper_tile("#e9e3d4", False).toImage()
rows = [y for y in range(tile.height()) if QColor(tile.pixel(300, y)).blue() > QColor(tile.pixel(300, y)).red() + 8]
check(len(rows) >= 15, f"lined: ruled lines across the paper ({len(rows)} rows)")
edge = sum(abs(QColor(tile.pixel(0, y)).lightness() - QColor(tile.pixel(tile.width() - 1, y)).lightness())
           for y in range(0, tile.height(), 4)) / (tile.height() / 4)
check(edge < 6, f"...and the tile repeats without a seam ({edge:.1f})")
s = config.load(); s.appearance.paper_style = "newsprint"; config.save(s)
tile2 = theme_fx.paper_tile("#e9e3d4", False).toImage()
rows2 = [y for y in range(tile2.height()) if QColor(tile2.pixel(300, y)).blue() > QColor(tile2.pixel(300, y)).red() + 8]
check(len(rows2) < 3, "newsprint: no ruled lines")
s.appearance.paper_style = "lined"; config.save(s)

# Settings: only the first tab is built when the page is made; the rest follow
from afterglow.gui.settings_page import SettingsPage
sp = SettingsPage()
check(sp._tab_built[0] and not all(sp._tab_built), "Settings builds just the first tab up front")
check(sp._tab_labels[:5] == ["Clipping", "Clip Options", "Indicator", "Theme", "General"],
      "the old first pages are split into smaller tabs")
i = sp._tab_labels.index("Advanced")
sp._tab_button_group.button(i).click()
check(sp._tab_built[i] and sp._settings_stack.currentIndex() == i, "a tab clicked before its turn is built at once")
pump(1.5)
check(sp.all_tabs_built(), "...and the rest are built in the background")
sp2 = SettingsPage()
check(sp2.stats_page is not None and sp2.all_tabs_built(), "reaching a widget of an unbuilt tab builds them")
check(sp2.paper_style_combo.currentData() == "lined", "Settings > Theme > Paper Texture: Lined / Newsprint")

print()
print(f"{len(fails)} failure(s)" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
