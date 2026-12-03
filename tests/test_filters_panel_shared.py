"""
One filters selector everywhere: the card's Filters button, the card's
right-click Filters entry (one clip or a whole selection) and the
previewer's Filters button all open preview_filters_panel's panel, inside
the window. It stays open while filters are ticked AND while a new one is
added (the card's menu and popup closed on "+ Add Filter"), and closes on
Done, Escape or a click elsewhere.

    Xvfb :99 -screen 0 1920x1080x24 +extension GLX &  DISPLAY=:99 openbox &
    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_filters_panel_shared.py
"""
import os, sys, tempfile, subprocess, shutil, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="fpanel_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config, library
db.init_db()
CLIPS = config.load().clips_path()
CLIPS.mkdir(parents=True, exist_ok=True)
src = Path(HOME) / "_s.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30", "-t", "1",
                "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
for i in range(4):
    shutil.copy(src, CLIPS / f"clip{i}.mp4")
library.scan_and_ingest_new_videos()
for t in ("Ace", "Clutch", "Funny"):
    library.create_tag(t)

from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMenu
app = QApplication([])
from afterglow.gui.main_window import MainWindow
from afterglow.gui import preview_filters_panel as pfp
from afterglow.gui.custom_button import CustomButton
from afterglow.gui.custom_checkbox import CustomCheckBox

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(s=0.2):
    end = time.perf_counter() + s
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.004)


def boxes(panel):
    return {b.text(): b for b in panel.findChildren(CustomCheckBox)}


w = MainWindow()
w.resize(1400, 850)
w.show()
pump(1.5)
tab = w.library_page.local_tab
card = tab._cards[0]
vid = card.video_id

# ---- the card's Filters button
btn = next(b for b in card.findChildren(CustomButton) if b.toolTip() == "Filters")
btn.click()
pump(0.2)
panel = pfp.open_panel()
check(isinstance(panel, pfp.PreviewFiltersPanel) and panel.parentWidget() is w and not panel.isWindow(),
      "the card's Filters button opens the previewer's panel, inside the window")
check(set(boxes(panel)) >= {"Ace", "Clutch", "Funny"}, "it lists every filter")
boxes(panel)["Ace"].setChecked(True)
boxes(panel)["Funny"].setChecked(True)
pump(0.6)
check(set(library.get_video(vid).tags) == {"Ace", "Funny"} and pfp.open_panel() is panel,
      "ticking filters tags the clip and the panel stays open")
check(set(next(c for c in tab._cards if c.video_id == vid)._video.tags) == {"Ace", "Funny"},
      "the Library card updates while it is open")

# "+ Add Filter" opens its dialog; the panel is still there after it
def fill_dialog():
    dlg = next(x for x in app.topLevelWidgets() if isinstance(x, QDialog) and x.isVisible())
    from afterglow.gui.custom_line_edit import CustomLineEdit
    dlg.findChildren(CustomLineEdit)[0].setText("Brand New")
    dlg.accept()
QTimer.singleShot(300, fill_dialog)
add = next(b for b in panel.findChildren(CustomButton) if b.text() == "+ Add Filter")
add.click()
pump(0.6)
panel_after = pfp.open_panel()
check(panel_after is panel and panel.isVisible(), "adding a new filter keeps the panel open (the menu and popup closed)")
check("Brand New" in library.get_video(vid).tags and "Brand New" in boxes(panel) and boxes(panel)["Brand New"].isChecked(),
      "the new filter is created, applied to the clip and listed, ticked")

# a click elsewhere in the window closes it; a click on the Filters button doesn't reopen it
pfp.close_filters_panel()
card = next(c for c in tab._cards if c.video_id == vid)        # (rebuilt: its filters changed)
btn = next(b for b in card.findChildren(CustomButton) if b.toolTip() == "Filters")
btn.click()
pump(0.2)
QTest.mouseClick(btn, Qt.LeftButton)
pump(0.3)
check(pfp.open_panel() is None, "clicking the Filters button again closes it (instead of close + reopen)")
btn.click()
pump(0.2)
check(pfp.open_panel() is not None, "and opens it the next time")
QTest.mouseClick(tab._cards[-1], Qt.LeftButton, Qt.NoModifier, QPoint(5, 5))
pump(0.3)
check(pfp.open_panel() is None, "a click elsewhere closes it")
btn.click()
pump(0.2)
QTest.keyClick(pfp.open_panel(), Qt.Key_Escape)
pump(0.2)
check(pfp.open_panel() is None, "Escape closes it")
btn.click()
pump(0.2)
next(b for b in pfp.open_panel().findChildren(CustomButton) if b.text() == "Done").click()
pump(0.2)
check(pfp.open_panel() is None, "Done closes it")

# ---- the right-click menu, on a multi-selection
ids = [c.video_id for c in tab._cards[1:3]]
tab._on_card_clicked(ids[0], Qt.NoModifier)
tab._on_card_clicked(ids[1], Qt.ControlModifier)
c1 = next(c for c in tab._cards if c.video_id == ids[0])


def pick_filters():
    m = next(x for x in app.topLevelWidgets() if isinstance(x, QMenu) and x.isVisible())
    a = next(a for a in m.actions() if a.text().startswith("Filters"))
    check(a.text() == "Filters... (2)" and a.menu() is None, "the right-click menu has one Filters... entry, not a submenu")
    m.setActiveAction(a)
    QTest.keyClick(m, Qt.Key_Return)
QTimer.singleShot(300, pick_filters)
c1._show_context_menu(QPoint(20, 20))
pump(0.3)
panel = pfp.open_panel()
check(panel is not None and sorted(panel._video_ids) == sorted(ids), "it opens the same panel, for the selected clips")
check(not any(b.isChecked() for b in boxes(panel).values()), "nothing ticked: neither clip has a filter yet")
boxes(panel)["Clutch"].setChecked(True)
pump(0.6)
check(all("Clutch" in library.get_video(i).tags for i in ids), "ticking a filter applies it to every selected clip")
QTimer.singleShot(300, fill_dialog_2 := (lambda: (lambda dlg: (dlg.findChildren(
    __import__("afterglow.gui.custom_line_edit", fromlist=["x"]).CustomLineEdit)[0].setText("Second"), dlg.accept()))(
    next(x for x in app.topLevelWidgets() if isinstance(x, QDialog) and x.isVisible()))))
next(b for b in panel.findChildren(CustomButton) if b.text() == "+ Add Filter").click()
pump(0.6)
check(pfp.open_panel() is panel and all("Second" in library.get_video(i).tags for i in ids),
      "a filter added from it goes on every selected clip, and it stays open")
pfp.close_filters_panel()
pump(0.2)

# ---- the previewer still has its own (same class)
w._show_preview_overlay(library.get_video(vid), w.library_page.neighbors_for)
pump(1.5)
content = w._preview_overlay.content
content.filters_btn.click()
pump(0.3)
check(isinstance(content._filters_panel, pfp.PreviewFiltersPanel) and content._filters_panel.isVisible(),
      "the previewer's Filters button opens the same panel class")
w._preview_overlay.close_overlay(immediate=True)
pump(0.3)
w.close()

print("\n%d failed" % len(fails) if fails else "\nall passed")
os._exit(1 if fails else 0)
