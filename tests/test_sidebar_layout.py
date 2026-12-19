"""
Settings > Appearance > Edit Sidebar Buttons: drag the gap between two buttons
to resize them, drag a button onto another to swap them; the sidebar follows.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_sidebar_layout.py
"""
import os, sys, tempfile, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="sidebar_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config
db.init_db()
from afterglow.gui import sidebar_layout as SL

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(n=20):
    for _ in range(n):
        app.processEvents(); time.sleep(0.01)


check([k for k, _ in SL.parse("")] == ["library", "friends", "editor", "settings"], "default order")
check(SL.parse("editor:2,library:1") == [("editor", 2.0), ("library", 1.0), ("friends", 1.0), ("settings", 0.0)],
      "a saved order is kept; missing buttons are added back")
check(SL.parse(SL.dump(SL.DEFAULT)) == list(SL.DEFAULT), "dump / parse round trip")

ed = SL.SidebarEditor(SL.DEFAULT, show_friends=False)
ed.resize(160, 500); ed.show(); pump()
r = ed._rects()
lib_i, edi_i = 0, 2
gap_y = int((r[lib_i].bottom() + r[edi_i].top()) / 2)
h_lib = r[lib_i].height()
QTest.mousePress(ed, Qt.LeftButton, Qt.NoModifier, QPoint(80, gap_y))
QTest.mouseMove(ed, QPoint(80, gap_y + 80))
QTest.mouseRelease(ed, Qt.LeftButton, Qt.NoModifier, QPoint(80, gap_y + 80))
r2 = ed._rects()
check(abs(r2[lib_i].height() - (h_lib + 80)) < 3 and r2[edi_i].height() < r[edi_i].height() - 70,
      "dragging the gap moves height from one button to the other")
# swap: drag Settings onto Library
set_i = 3
QTest.mousePress(ed, Qt.LeftButton, Qt.NoModifier, r2[set_i].center().toPoint())
QTest.mouseMove(ed, r2[lib_i].center().toPoint())
QTest.mouseRelease(ed, Qt.LeftButton, Qt.NoModifier, r2[lib_i].center().toPoint())
check([k for k, _ in ed.items] == ["settings", "friends", "editor", "library"], "dragging a button onto another swaps them")
r3 = ed._rects()
gap2 = int((r3[0].bottom() + r3[2].top()) / 2)        # settings (small) | editor
QTest.mousePress(ed, Qt.LeftButton, Qt.NoModifier, QPoint(80, gap2))
QTest.mouseMove(ed, QPoint(80, gap2 + 40))
QTest.mouseRelease(ed, Qt.LeftButton, Qt.NoModifier, QPoint(80, gap2 + 40))
check(ed.items[0][1] > 0 and ed._rects()[0].height() > SL.SidebarEditor.COMPACT + 30,
      "a small button's gap can be dragged too (it becomes resizable)")
QTest.mouseDClick(ed, Qt.LeftButton, Qt.NoModifier, ed._rects()[0].center().toPoint())
check(ed.items[0][1] == 0, "double-click: back to small")

# the window follows the saved layout
s = config.load(); s.appearance.sidebar_layout = SL.dump([("editor", 2), ("library", 1), ("friends", 1), ("settings", 0)])
config.save(s)
from afterglow.gui.main_window import MainWindow
w = MainWindow(); w.resize(1400, 900); w.show(); pump(40)
lay = w._sidebar_layout
order = [lay.itemAt(i).widget() for i in range(lay.count())]
check(order[0] is w.editor_nav_btn and order[1] is w.library_nav_btn, "the sidebar uses the saved order")
check(w.editor_nav_btn.height() > w.library_nav_btn.height() * 1.6, "...and the saved heights")
check(w.settings_nav_btn.height() < 200, "small buttons stay icon-sized")
s.appearance.sidebar_layout = ""; config.save(s)
w.apply_sidebar_layout(); pump(10)
order = [lay.itemAt(i).widget() for i in range(lay.count())]
check(order[0] is w.library_nav_btn, "applied live (no restart)")
w.close()

print()
print(f"{len(fails)} failure(s)" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
