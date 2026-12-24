"""
Settings: Deep Appearance (the fine-grained appearance rows folded away),
Colour Thumbnails for monochrome-thumbnail themes, the themed Friends icon,
and Simple Cards' even padding.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_deep_appearance.py
"""
import os, sys, tempfile
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="deep_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication, QLabel, QFormLayout
app = QApplication([])
from afterglow import db, config

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


db.init_db()
from afterglow.gui.settings_page import SettingsPage
sp = SettingsPage()
sp._ensure_all_built()
check(sp._deep_appearance_count == len(sp._DEEP_APPEARANCE_ROWS),
      f"every Deep Appearance row moved ({sp._deep_appearance_count}/{len(sp._DEEP_APPEARANCE_ROWS)})")
deep_labels = {w.text() for w in sp.deep_appearance.findChildren(QLabel)}
check({"Padding:", "Inactive Border Width:", "Filter Icons Size:"} <= deep_labels, "...padding, borders, icon sizes inside")
check("Hide Filters:" not in deep_labels and "Rounded Corners:" not in deep_labels, "...everyday rows stay on top")
check(sp.deep_appearance.isHidden(), "folded by default")
sp.deep_appearance_btn.click()
check(not sp.deep_appearance.isHidden() and "▾" in sp.deep_appearance_btn.text(), "the button opens it")
sp.deep_appearance_btn.click()
check(sp.deep_appearance.isHidden(), "...and folds it")
sp.ui_padding_spin.setValue(17); sp._save()
check(config.load().appearance.ui_padding == 17, "a Deep Appearance setting still saves")

# Colour Thumbnails
check(config.load().appearance.theme_color_thumbs is False, "Colour Thumbnails: off by default")
s = config.load(); s.appearance.theme = "newspaper"; config.save(s)
from afterglow.gui import theme_presets, video_card
theme_presets.set_active_for_tests("newspaper")
sp2 = SettingsPage(); sp2._ensure_all_built()
i = sp2.theme_combo.findData("newspaper"); sp2.theme_combo.setCurrentIndex(i)
check(sp2.theme_color_thumbs_check.isEnabled(), "...enabled for Newspaper")
i = sp2.theme_combo.findData("aero"); sp2.theme_combo.setCurrentIndex(i)
check(not sp2.theme_color_thumbs_check.isEnabled(), "...greyed for themes with colour thumbnails anyway")
i = sp2.theme_combo.findData("newspaper"); sp2.theme_combo.setCurrentIndex(i)
check(video_card._thumb_treatment().startswith("halftone"), "Newspaper: halftone thumbnails")
sp2.theme_color_thumbs_check.setChecked(True); sp2._save()
check(config.load().appearance.theme_color_thumbs is True and video_card._thumb_treatment() == "",
      "...ticked: thumbnails in colour")

# Friends icon: drawn in the theme's colours
pm = theme_presets.glyph_pixmap("friends.png")
check(pm is not None and not pm.isNull(), "Newspaper: a themed Friends icon")
img = pm.toImage()
cols = {img.pixelColor(x, y).name() for x in range(0, img.width(), 4) for y in range(0, img.height(), 4)
        if img.pixelColor(x, y).alpha() > 200}
from PySide6.QtGui import QColor
ink = QColor(theme_presets.active().tab_fg)
near = lambda c: max(abs(QColor(c).red() - ink.red()), abs(QColor(c).green() - ink.green()), abs(QColor(c).blue() - ink.blue())) <= 3
check(cols and all(near(c) for c in cols), f"...in the tab ink colour ({cols})")

# Simple Cards: even padding
s = config.load(); s.appearance.theme = "classic"; s.appearance.hide_card_actions = True; s.appearance.hide_card_filters = True; config.save(s)
theme_presets.set_active_for_tests(None)
import subprocess, shutil
from afterglow import library
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / "a.mp4")], check=True)
library.scan_and_ingest_new_videos()
v = library.list_videos()[0]
card = video_card.VideoCard(v)
card.resize(card.sizeHint()); card.show(); app.processEvents()
vb = card.video_box.geometry()
ib = card.info_box.geometry()
top = vb.top()
left = min(vb.left(), ib.left())                         # to whichever is widest
right = card.width() - max(vb.right(), ib.right()) - 1
bottom = card.height() - card.info_box.geometry().bottom() - 1      # classic: a visible info box
check(abs(top - left) <= 1 and abs(left - right) <= 1 and abs(bottom - top) <= 3,
      f"Simple Cards: even padding (top {top}, left {left}, right {right}, bottom {bottom})")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
