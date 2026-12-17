"""
Filter icon auto-crop (gui/filter_icons.py, Settings > Filters): per-filter
crop to a circle / hexagon / squircle, "Crop All Filter Icons", the per-filter
background colour (default: the opposite of the icon's most common colour),
and the dividing lines between the filter rows.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_filter_icon_crop.py
"""
import os, sys, tempfile, subprocess, shutil, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="iconcrop_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage, QPainter, QColor
from PySide6.QtCore import Qt, QRectF
app = QApplication([])
from afterglow import db, config, library
from afterglow.gui import filter_icons as fi

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def pump(t):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


# test images: an opaque "photo" (mostly red, wider than tall) and a glyph on transparency
PHOTO = f"{HOME}/photo.png"
img = QImage(300, 200, QImage.Format_ARGB32); img.fill(QColor("#d01010"))
p = QPainter(img); p.fillRect(0, 0, 40, 200, QColor("#10d010")); p.end()     # green strip at the left edge
img.save(PHOTO)
GLYPH = f"{HOME}/glyph.png"
img = QImage(256, 256, QImage.Format_ARGB32); img.fill(Qt.transparent)
p = QPainter(img); p.setRenderHint(QPainter.Antialiasing); p.setBrush(QColor("#f0d020")); p.setPen(Qt.NoPen)
p.drawEllipse(QRectF(100, 20, 56, 216)); p.end()                                # tall, narrow, off-centre margins
img.save(GLYPH)


def alpha(pm, x, y):
    return pm.toImage().pixelColor(x, y).alpha()


def color(pm, x, y):
    return pm.toImage().pixelColor(x, y)


# 1. shapes
S = 100
for shape in fi.SHAPES:
    pm = fi.shaped_icon(PHOTO, shape, S)
    check(f"{shape}: corner is cut away", alpha(pm, 1, 1) == 0)
    check(f"{shape}: centre is filled (cover)", alpha(pm, 50, 50) == 255)
circle = fi.shaped_icon(PHOTO, "circle", S)
check("circle: the edge midpoint is inside", alpha(circle, 50, 2) > 0)
check("circle: 45° just outside the radius is cut", alpha(circle, 12, 12) == 0)
hexa = fi.shaped_icon(PHOTO, "hexagon", S)
check("hexagon: pointy top, the side edges are cut at the top corners", alpha(hexa, 50, 2) > 0 and alpha(hexa, 3, 50) == 0 and alpha(hexa, 3, 25) == 0)
squ = fi.shaped_icon(PHOTO, "squircle", S)
check("squircle: fuller than a circle at 45°", alpha(squ, 12, 12) > 0 and alpha(squ, 1, 1) == 0)

# 2. auto crop: cover for opaque images (centre square), fit for transparent ones
check("cover: a wide photo's centre fills the shape (no green edge strip inside)",
      all(color(circle, x, 50).green() < 100 for x in range(5, 95, 5)))
glyph = fi.shaped_icon(GLYPH, "circle", S)
g = glyph.toImage()
ys = [y for y in range(S) if any(g.pixelColor(x, y).alpha() > 0 for x in range(S))]
xs = [x for x in range(S) if any(g.pixelColor(x, y).alpha() > 0 for y in range(S))]
check("fit: transparent margins trimmed, the glyph is centred and fills the inner box",
      abs((min(ys) + max(ys)) / 2 - 49.5) <= 2 and abs((min(xs) + max(xs)) / 2 - 49.5) <= 2
      and (max(ys) - min(ys)) > 55, f"x {min(xs)}..{max(xs)} y {min(ys)}..{max(ys)}")
check("fit: nothing of the glyph is cut (stays inside the circle's inner square)",
      min(ys) >= 100 * (1 - 1 / 2 ** 0.5) / 2 - 1)

# 3. background: the opposite of the most common colour
check("most common colour found", fi.dominant_color(QImage(PHOTO)).red() > 180)
bg = fi.default_background(PHOTO)
check("default background = the opposite (complementary hue, flipped lightness)",
      bg.green() > bg.red() and bg.blue() > bg.red(), bg.name())
grey = fi.opposite_color(QColor(128, 128, 128))
check("a mid grey's opposite still contrasts", abs(grey.lightnessF() - 0.5) >= 0.3, grey.name())
yellow_bg = fi.default_background(GLYPH)
on_bg = fi.shaped_icon(GLYPH, "hexagon", S, yellow_bg)
check("background fills the shape around a glyph", color(on_bg, 50, 8).name() == yellow_bg.name(),
      f"{color(on_bg, 50, 8).name()} vs {yellow_bg.name()}")
check("...and not outside it", alpha(on_bg, 1, 1) == 0)

# 4. styles: per-filter shape vs Crop All (+ backgrounds only with Crop All)
st = fi.IconStyles("", {"Ace": ("circle", "#123456")})
check("per-filter shape, no background", st.resolve("Ace", GLYPH) == ("circle", None))
check("no shape -> plain icon", st.resolve("Other", GLYPH) == ("", None))
st = fi.IconStyles("hexagon", {"Ace": ("circle", "#123456")})
shape, c = st.resolve("Ace", GLYPH)
check("Crop All wins over the filter's own shape, with the filter's background", shape == "hexagon" and c.name() == "#123456")
shape, c = st.resolve("Other", GLYPH)
check("Crop All without a chosen background -> the automatic one", shape == "hexagon" and c.name() == yellow_bg.name())
check("style key changes with the shape", fi.IconStyles("", {"A": ("circle", "")}).key("A")
      != fi.IconStyles("", {"A": ("hexagon", "")}).key("A"))

# 5. stored per filter; the app end to end
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30", "-t", "1",
                "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / "c.mp4")], check=True)
library.scan_and_ingest_new_videos()
vid = library.list_videos()[0]
for t in ("Ace", "Clutch"):
    library.create_tag(t)
    library.add_tag_to_video(vid.id, t)
ids = {n: i for i, n in library.all_tags_with_ids()}
library.set_tag_icon(ids["Ace"], PHOTO)
library.set_tag_icon(ids["Clutch"], GLYPH)
library.set_tag_icon_shape(ids["Ace"], "nonsense")
check("an unknown shape is stored as none", library.tag_icon_styles().get("Ace", ("", ""))[0] == "")

from afterglow.gui.main_window import MainWindow
from afterglow.gui import filters_settings_page as fsp
from afterglow.gui.video_card import VideoCard, _FilterIconLabel
w = MainWindow(); w.resize(1500, 850); w.show(); pump(1.2)
w.settings_nav_btn.click(); pump(0.4)
w.settings_page.show_tab("Filters"); pump(0.3)
page = w.settings_page.filters_settings_page
rows = {r.tag_name: r for r in page._tag_rows}
ace = rows["Ace"]
ace.shape_combo.setCurrentIndex(ace.shape_combo.findData("squircle")); pump(0.1)
check("a row's Crop box stores the shape", library.tag_icon_styles().get("Ace", ("", ""))[0] == "squircle")
check("the row's preview shows it cropped", alpha(ace.icon_thumb.pixmap(), 0, 0) == 0
      and alpha(ace.icon_thumb.pixmap(), 14, 14) == 255)
check("no background controls without Crop All", not ace.bg_edit.isVisibleTo(page) and not ace.bg_pick_btn.isVisibleTo(page))

page.crop_all_combo.setCurrentIndex(page.crop_all_combo.findData("circle")); pump(0.1)
check("Crop All shows its shape in every row, not editable",
      all(r.shape_combo.currentData() == "circle" and not r.shape_combo.isEnabled() for r in page._tag_rows))
check("...and the background controls", all(r.bg_edit.isVisibleTo(page) for r in page._tag_rows))
clutch = rows["Clutch"]
check("the background box shows the automatic colour", clutch.bg_edit.placeholderText() == f"auto {yellow_bg.name()}",
      clutch.bg_edit.placeholderText())
fsp.get_color = lambda *a, **k: QColor("#00ff00")
clutch.bg_pick_btn.click(); pump(0.1)
check("Background... stores the filter's colour", library.tag_icon_styles()["Clutch"][1] == "#00ff00")
check("...and the preview uses it", clutch.icon_thumb.pixmap().toImage().pixelColor(14, 3).name() == "#00ff00",
      clutch.icon_thumb.pixmap().toImage().pixelColor(14, 3).name())
w.settings_page.flush_autosave(); pump(0.2)
check("Crop All is saved", config.load().filter_display.crop_all_icons == "circle")
page.crop_all_combo.setCurrentIndex(0); pump(0.1)
check("turning Crop All off gives each filter its own shape back",
      ace.shape_combo.currentData() == "squircle" and ace.shape_combo.isEnabled() and clutch.shape_combo.currentData() == "")
page.crop_all_combo.setCurrentIndex(page.crop_all_combo.findData("circle")); pump(0.1)
w.settings_page.flush_autosave(); pump(0.2)

# dividing lines between rows
img = page.findChild(type(ace.parentWidget()), None)
shot = ace.grab().toImage()
line = shot.pixelColor(ace.width() // 2, ace.height() - 1)
mid = shot.pixelColor(ace.width() // 2, 2)
check("each filter row has a dividing line under it", line.name() != mid.name(), f"{line.name()} {mid.name()}")

# the Library card uses the cropped icon
w.library_nav_btn.click(); pump(1.5)
cards = [c for c in w.findChildren(VideoCard) if c.isVisible() and c.video_id == vid.id]
labels = cards[0].findChildren(_FilterIconLabel) if cards else []
check("the card shows both filter icons", len(labels) == 2, str(len(labels)))
if labels:
    pm = labels[0].pixmap()
    check("...cropped to the circle (transparent corner, filled centre)",
          alpha(pm, 1, 1) == 0 and alpha(pm, pm.width() // 2, pm.height() // 2) == 255)
from afterglow.gui.library_page import _VideoGridTab
tab = w.findChildren(_VideoGridTab)[0]
sig1 = tab._display_signature(library.list_videos())
library.set_tag_icon_background(ids["Ace"], "#ff00ff")
sig2 = tab._display_signature(library.list_videos())
check("a background change makes the Library redraw the cards", sig1 != sig2)

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
