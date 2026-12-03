"""
Text on black boxes: group box titles punched their notch with the
palette's window colour, and the desktop (Plasma's platform theme, the XDG
portal theme) can swap in its own palette after the window is up -- under a
dark colour scheme those notches, dialogs and disabled widgets turned
near-black behind a light theme's text. Also: number boxes showed no value
(the text field was 1 px wide).

Checks:
  1. a themed app puts its palette back after the desktop replaces it
  2. a group box title never sits on a dark patch on a light page, even with
     a near-black palette window colour
  3. every number box's text field is wide enough to show its value

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_desktop_palette.py
"""
import os, sys, tempfile, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="dpal_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config
db.init_db()
s = config.load(); s.appearance.theme = "comic"; config.save(s)

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QAbstractSpinBox, QWidget, QVBoxLayout
app = QApplication([])
from afterglow.gui.main_window import MainWindow
from afterglow.gui.custom_group_box import CustomGroupBox

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def pump(t):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


w = MainWindow(); w.resize(1400, 850); w.show(); pump(1.5)
ours = app.palette().color(QPalette.Window)

# 1. the desktop sends a dark scheme after startup
dark = QPalette()
for role, col in ((QPalette.Window, "#101010"), (QPalette.Base, "#0a0a0a"), (QPalette.Text, "#eeeeee"),
                  (QPalette.WindowText, "#eeeeee"), (QPalette.Button, "#202020")):
    dark.setColor(role, QColor(col))
app.setPalette(dark)
pump(0.3)
check("theme palette restored after the desktop replaced it", app.palette().color(QPalette.Window) == ours,
      app.palette().color(QPalette.Window).name())
check("disabled backgrounds use the theme too",
      app.palette().color(QPalette.Disabled, QPalette.Window) == ours)

# 2. a group box on a light page whose palette window colour is near-black
host = QWidget(); host.setAutoFillBackground(True)
hp = host.palette(); hp.setColor(QPalette.Window, QColor("#fff3b0")); host.setPalette(hp)
lay = QVBoxLayout(host)
box = CustomGroupBox("Header Title")
bp = box.palette(); bp.setColor(QPalette.Window, QColor("#000000")); box.setPalette(bp)
lay.addWidget(box); host.resize(400, 120); host.show(); pump(0.3)
img = host.grab().toImage()
geo = box.geometry()
# whatever is dark there may only be the title's own glyphs (text colour), never a filled box
filled = sum(1 for y in range(geo.y() + 1, geo.y() + 17) for x in (geo.x() + 9, geo.x() + 10)
             if img.pixelColor(x, y).red() + img.pixelColor(x, y).green() + img.pixelColor(x, y).blue() < 60)
check("group box title has no dark patch behind it", filled == 0, f"{filled} dark px at the notch's left edge")
host.hide()

# 3. number boxes show their value
w.settings_nav_btn.click(); pump(0.8)
narrow = []
for label in w.settings_page._tab_labels:
    w.settings_page.show_tab(label); pump(0.3)
    for sb in w.settings_page.findChildren(QAbstractSpinBox):
        if sb.isVisible() and sb.lineEdit().width() < sb.fontMetrics().horizontalAdvance(sb.text()):
            narrow.append((label, sb.text(), sb.lineEdit().width()))
check("every number box is wide enough for its value", not narrow, str(narrow[:5]))

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
