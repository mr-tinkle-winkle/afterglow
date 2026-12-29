"""Filter icon Color: every pixel's R/G/B multiplied by the colour / 255
(0, 0, 125 = only blue, ~half as bright), alpha kept; set per filter in
Settings > Filters, used everywhere filter_icon draws, shared with friends."""
import os, sys, tempfile, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="icon_color_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage, QColor
app = QApplication([])
from afterglow import db, library
from afterglow.gui import filter_icons as fi

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


check(fi.parse_tint("0, 0, 125") == "#00007d", "typed as 0, 0, 125")
check(fi.parse_tint("0 0 300") == "#0000ff", "...values clamp to 255")
check(fi.parse_tint("#ff8000") == "#ff8000" and fi.parse_tint("") == "" and fi.parse_tint("blah,") is None,
      "hex works, empty = off, junk = not a colour")
check(fi.tint_text("#00007d") == "0, 0, 125", "shown back as 0, 0, 125")

img = QImage(4, 2, QImage.Format_ARGB32)
img.fill(QColor(200, 100, 240, 255))
img.setPixelColor(3, 1, QColor(255, 255, 255, 0))
img.setPixelColor(0, 1, QColor(255, 255, 255, 128))
out = fi.tint_image(img, "#00007d")
p = out.pixelColor(0, 0)
check((p.red(), p.green(), p.blue(), p.alpha()) == (0, 0, round(240 * 125 / 255), 255),
      f"0, 0, 125: red and green gone, blue at ~half ({p.getRgb()})")
p = out.pixelColor(0, 1)
check(p.alpha() == 128 and p.red() == 0 and abs(p.blue() - 125) <= 1, f"half-transparent pixel keeps its alpha ({p.getRgb()})")
check(out.pixelColor(3, 1).alpha() == 0, "transparent stays transparent")
same = fi.tint_image(img, "#ffffff")
check(same.pixelColor(0, 0) == img.pixelColor(0, 0), "255, 255, 255 leaves it unchanged")

db.init_db()
icon = Path(HOME) / "icon.png"
big = QImage(64, 64, QImage.Format_ARGB32)
big.fill(QColor(200, 100, 240))
big.save(str(icon))
library.create_tag("Blue")
tid = next(i for i, n in library.all_tags_with_ids() if n == "Blue")
library.set_tag_icon(tid, str(icon))
library.set_tag_icon_tint(tid, "#00007d")
check(library.tag_icon_tints() == {"Blue": "#00007d"}, "stored per filter")
styles = fi.IconStyles.load()
pm = fi.filter_icon("Blue", str(icon), 32, styles)
c = pm.toImage().pixelColor(16, 16)
check(c.red() == 0 and c.green() == 0 and abs(c.blue() - 118) <= 2, f"cards' icon is tinted ({c.getRgb()})")
library.set_tag_icon_shape(tid, "circle")
pm = fi.filter_icon("Blue", str(icon), 32, fi.IconStyles.load())
c = pm.toImage().pixelColor(16, 16)
check(c.red() == 0 and abs(c.blue() - 118) <= 2, f"...and when cropped to a shape ({c.getRgb()})")
check(fi.IconStyles.load().key("Blue") != fi.IconStyles("", {"Blue": ("circle", "")}).key("Blue"),
      "the colour is part of the icon's cache key")

from afterglow.gui.filters_settings_page import FiltersSettingsPage
page = FiltersSettingsPage()
row = page._tag_rows[0]
check(row.tint_edit.text() == "0, 0, 125", "the Settings row shows it")
row.tint_edit.setText("255, 0, 0")
row._store_tint()
check(library.tag_icon_tints() == {"Blue": "#ff0000"}, "typing a new one stores it")
c = row.icon_thumb.pixmap().toImage().pixelColor(14, 14)
check(c.red() == 200 and c.green() == 0 and c.blue() == 0, f"...and the row's preview updates ({c.getRgb()})")
row.tint_edit.setText("")
row._store_tint()
check(library.tag_icon_tints() == {}, "empty turns it off")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
