"""Filter icon Glow (bright parts glow in their own colours, after Color) and
Backglow (the icon's silhouette in one colour, blurred, behind it)."""
import os, sys, tempfile, json
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="icon_glow_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage, QColor, QPainter
from PySide6.QtCore import Qt
app = QApplication([])
from afterglow import db, library
from afterglow.gui import filter_icons as fi

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


# a dark disc with a bright (white) centre, on transparency
img = QImage(96, 96, QImage.Format_ARGB32)
img.fill(QColor(0, 0, 0, 0))
p = QPainter(img)
p.setPen(Qt.NoPen)
p.setBrush(QColor(20, 20, 120))
p.drawEllipse(24, 24, 48, 48)
p.setBrush(QColor(255, 255, 255))
p.drawEllipse(40, 40, 16, 16)
p.end()

check(fi.apply_glow(img, {}) is img and fi.glow_key({}) == "" and fi.glow_key({"glow": 0, "back": ""}) == "",
      "both off: unchanged, no cache key")
g = fi.apply_glow(img, {"glow": 100})
before, after = img.pixelColor(36, 48), g.pixelColor(36, 48)
check(after.lightness() > before.lightness() + 6, f"glow: the dark ring next to the bright centre brightens ({before.getRgb()} -> {after.getRgb()})")
check(g.pixelColor(28, 30).lightness() < img.pixelColor(28, 30).lightness() + 25,
      "...but the dark parts far from it don't glow")
check(g.pixelColor(2, 2).alpha() == 0, "...and a far corner stays transparent")

b = fi.apply_glow(img, {"back": "#ff0000", "back_amt": 100})
halo = b.pixelColor(20, 48)
check(img.pixelColor(20, 48).alpha() == 0 and halo.alpha() > 40 and halo.red() > 200 and halo.green() < 40,
      f"backglow: a red halo just outside the shape ({halo.getRgb()})")
check(b.pixelColor(48, 48) == img.pixelColor(48, 48), "...behind the icon (the icon itself unchanged)")
weak = fi.apply_glow(img, {"back": "#ff0000", "back_amt": 30}).pixelColor(20, 48)
check(weak.alpha() < halo.alpha(), "...strength scales it")

check(fi.parse_glow('{"glow": 150, "back": "nope"}') == {"glow": 100, "back": "", "back_amt": 100, "over": True},
      "stored values are clamped/validated; Glow Over the Icon on by default")
inner = (36, 48)   # the dark ring next to the bright centre, inside the artwork
over = fi.apply_glow(img, {"glow": 100}).pixelColor(*inner)
around = fi.apply_glow(img, {"glow": 100, "over": False})
check(over.lightness() > around.pixelColor(*inner).lightness() + 3,
      f"Glow Over the Icon: brighter on the artwork itself ({over.getRgb()} vs {around.pixelColor(*inner).getRgb()})")
check(fi.glow_key({"glow": 50}) != fi.glow_key({"glow": 50, "over": False}), "...and part of the cache key")

db.init_db()
icon = Path(HOME) / "icon.png"
img.save(str(icon))
library.create_tag("Shiny")
tid = next(i for i, n in library.all_tags_with_ids() if n == "Shiny")
library.set_tag_icon(tid, str(icon))
library.set_tag_icon_glow(tid, {"glow": 60, "back": "#00ff00", "back_amt": 90})
check(json.loads(library.tag_icon_glows()["Shiny"]) == {"glow": 60, "back": "#00ff00", "back_amt": 90, "over": True},
      "stored per filter")
styles = fi.IconStyles.load()
pm = fi.filter_icon("Shiny", str(icon), 96, styles)
c = pm.toImage().pixelColor(20, 48)
check(c.green() > 150 and c.alpha() > 40, f"cards' icon gets it ({c.getRgb()})")
check(styles.key("Shiny") != fi.IconStyles().key("Shiny"), "part of the cache key")
library.set_tag_icon_tint(tid, "#ff0000")
pm = fi.filter_icon("Shiny", str(icon), 96, fi.IconStyles.load())
c = pm.toImage().pixelColor(36, 48)
check(c.red() > 22 and c.green() < 10 and c.blue() < 10, f"glow uses the colours after Color: red, not white ({c.getRgb()})")
library.set_tag_icon_shape(tid, "circle")
check(fi.filter_icon("Shiny", str(icon), 64, fi.IconStyles.load()) is not None, "works with a crop shape")

from afterglow.gui.filters_settings_page import FiltersSettingsPage, GlowDialog
page = FiltersSettingsPage()
row = page._tag_rows[0]
check(row.glow_btn.text() == "Glow: On", "the row's button shows it's on")
dlg = GlowDialog(row)
check(dlg.glow_spin.value() == 60 and dlg.back_edit.text() == "0, 255, 0" and dlg.back_spin.value() == 90,
      "the dialog opens with the stored values")
check(dlg.over_check.isChecked(), "the dialog's Glow Over the Icon box is on")
dlg.over_check.setChecked(False)
check(dlg.value()["over"] is False, "...and can be turned off")
dlg.glow_spin.setValue(0)
dlg.back_edit.setText("")
check(dlg.preview.pixmap() is not None and not dlg.preview.pixmap().isNull(), "live preview")
row.store_glow(dlg.value())
check(library.tag_icon_glows() == {} and row.glow_btn.text() == "Glow...", "both off clears it")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
