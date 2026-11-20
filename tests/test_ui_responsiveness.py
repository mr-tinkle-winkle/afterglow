"""
The 2026-11 UI report ("clunky and laggy", an ugly bug on hovering anything
clickable, renaming saving mid-typing) and what fixed it:

  * renaming a card saves nothing while typing (it autosaved every second,
    which renamed the file, which refreshed the Library, which rebuilt the
    card mid-word); Enter / click away save, Escape cancels, and a Library
    refresh during a rename waits for it
  * tooltips are drawn inside their window (a parentless top-level tooltip
    window can't exist on Wayland: "Failed to create popup")
  * no OpenGL widget in the main window, before or after a preview: one GL
    widget made Qt composite the whole window through OpenGL on every
    repaint (the lag); the video player renders in software now
  * the animated backdrops repaint only where something moves
  * the wheel guard is attached per box, not as a second app-wide filter

    Xvfb :99 -screen 0 1920x1080x24 +extension GLX &  DISPLAY=:99 openbox &
    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_ui_responsiveness.py
"""
import os, sys, tempfile, subprocess, shutil, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="ui_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config, library
db.init_db()
settings = config.load()
settings.appearance.theme = "terminal"
config.save(settings)
CLIPS = settings.clips_path()
CLIPS.mkdir(parents=True, exist_ok=True)
src = Path(HOME) / "_src.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-t", "3",
                "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
for i in range(6):
    shutil.copy(src, CLIPS / f"clip{i}.mp4")
library.scan_and_ingest_new_videos()

import numpy as np
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent, QRectF, QSize
from PySide6.QtGui import QHelpEvent, QImage, QPainter, QWheelEvent, QSurface
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QScrollArea, QVBoxLayout
app = QApplication([])
from afterglow.gui.main_window import MainWindow
from afterglow.gui import app_chrome, theme_fx, theme_presets as tp
from afterglow.gui.custom_combo_box import CustomComboBox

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


w = MainWindow()
w.resize(1400, 850)
w.show()
w.activateWindow()
pump(1.5)
tab = w.library_page.local_tab


def card_for(vid):
    return next(c for c in tab._cards if c.video_id == vid)


# ---------------------------------------------------------------- rename
card = tab._cards[0]
vid = card.video_id
before = library.get_video(vid).title
card._rename()
pump(0.2)
check(card.is_renaming() and app.focusWidget() is card._title_edit, "Rename opens the box with focus")
for ch in "my new name":
    QTest.keyClick(card._title_edit, ch)
    pump(0.3)                                                  # 3+ s of typing
check(card.is_renaming() and card in tab._cards and library.get_video(vid).title == before,
      "typing for several seconds saves nothing and the box stays open (it autosaved every second)")
# something else changes the library meanwhile (a capture, a tag): the refresh waits
other = tab._cards[3].video_id
library.set_favorite(other, True)
tab.refresh()
pump(0.4)
check(card.is_renaming() and card in tab._cards and tab._refresh_held, "a Library refresh during a rename is held")
QTest.keyClick(card._title_edit, Qt.Key_Return)
pump(1.2)
check(library.get_video(vid).title == "my new name", "Enter saves the new name")
check(not tab._refresh_held and card_for(other)._video.favorite, "the held refresh runs once the rename ends")
check(card_for(vid)._video.title == "my new name", "the card shows the new name")

card = card_for(vid)
card._rename()
pump(0.2)
card._title_edit.selectAll()
QTest.keyClicks(card._title_edit, "never mind")
QTest.keyClick(card._title_edit, Qt.Key_Escape)
pump(1.0)
check(library.get_video(vid).title == "my new name" and not card_for(vid).is_renaming(), "Escape cancels without saving")

card = card_for(vid)
card._rename()
pump(0.2)
card._title_edit.selectAll()
QTest.keyClicks(card._title_edit, "clicked away")
QTest.mouseClick(tab._cards[-1], Qt.LeftButton, Qt.NoModifier, QPoint(10, 10))
pump(1.2)
check(library.get_video(vid).title == "clicked away", "clicking elsewhere saves")

# ---------------------------------------------------------------- tooltips
btn = w.library_page.sort_btn
pos = QPoint(btn.width() // 2, btn.height() // 2)
QApplication.sendEvent(btn, QHelpEvent(QEvent.ToolTip, pos, btn.mapToGlobal(pos)))
pump(0.3)
bubble = app_chrome._filter.bubble
check(bubble is not None and bubble.isVisible() and bubble.parentWidget() is w and not bubble.isWindow(),
      "the tooltip is a child of the window, not a window of its own (impossible on Wayland)")
check(w.rect().contains(bubble.geometry()), "it is placed inside the window")
QApplication.sendEvent(btn, QEvent(QEvent.Leave))
pump(0.1)
check(not bubble.isVisible(), "leaving the button hides it")
# a tooltip in another window (a dialog) moves there, and survives that window closing
from afterglow.gui.themed_dialogs import ThemedDialog
d = ThemedDialog("t", w)
b2 = QWidget(d)
b2.setToolTip("inside the dialog")
d.lay.addWidget(b2)
d.show()
pump(0.3)
QApplication.sendEvent(b2, QHelpEvent(QEvent.ToolTip, QPoint(2, 2), b2.mapToGlobal(QPoint(2, 2))))
pump(0.2)
check(app_chrome._filter.bubble.parentWidget() is d and app_chrome._filter.bubble.isVisible(), "a dialog's tooltip is drawn in the dialog")
d.close()
d.deleteLater()
pump(0.3)
ok = True
try:
    QApplication.sendEvent(btn, QHelpEvent(QEvent.ToolTip, pos, btn.mapToGlobal(pos)))
    pump(0.2)
    ok = app_chrome._filter.bubble.isVisible() and app_chrome._filter.bubble.parentWidget() is w
except RuntimeError:
    ok = False
check(ok, "after that dialog is gone, tooltips still work in the main window")

# ---------------------------------------------------------------- no OpenGL in the window
from PySide6.QtOpenGLWidgets import QOpenGLWidget
check(not w.findChildren(QOpenGLWidget) and w.windowHandle().surfaceType() == QSurface.RasterSurface,
      "no OpenGL widget in the main window; it is a raster surface")
v = library.list_videos()[0]
w._show_preview_overlay(v, w.library_page.neighbors_for)
pump(2.0)
vw = w._preview_overlay.content.video_widget
check(not isinstance(vw, QOpenGLWidget) and w.windowHandle().surfaceType() == QSurface.RasterSurface,
      "with a preview open the window stays raster (the player isn't a GL widget)")
img = vw.grab().toImage().convertToFormat(QImage.Format_RGB32)
arr = np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[:, :img.width() * 4]
lit = float((arr.reshape(img.height(), img.width(), 4)[..., :3].max(2) > 30).mean())
check(lit > 0.5, f"the software-rendered video is on screen ({lit:.0%} of the area lit)")
vw.pause()
pump(0.2)
vw.seek(0.2)
pump(0.6)
a = vw._frame[0].copy()
vw.seek(2.5)
pump(0.6)
b = vw._frame[0].copy()
check(a != b, "seeking draws the new frame")
vw.resize(vw.width() - 100, vw.height() - 60)
pump(0.5)
dpr = vw.devicePixelRatioF()
check(vw._frame[0].width() == round(vw.width() * dpr), "a resize renders at the new size")
thread = vw._render_thread
w._preview_overlay.close_overlay(immediate=True)
pump(0.8)
check(not thread.is_alive(), "closing the preview stops its render thread")
check(w.windowHandle().surfaceType() == QSurface.RasterSurface, "and the window is still raster afterwards")

# ---------------------------------------------------------------- backdrop repaint regions
def render(p, size, t):
    im = QImage(size, QImage.Format_RGB32)
    im.fill(0)
    g = QPainter(im)
    theme_fx.paint_backdrop(g, QRectF(0, 0, size.width(), size.height()), p=p, t=t)
    g.end()
    return np.frombuffer(im.constBits(), np.uint8).reshape(size.height(), im.bytesPerLine())[:, :size.width() * 4] \
        .reshape(size.height(), size.width(), 4)[..., :3].copy()


size = QSize(900, 600)
for name in tp.ORDER:
    p = tp.PRESETS.get(name)
    if p is None or p.backdrop not in theme_fx.ANIMATED_BACKDROPS:
        continue
    for t1, t2 in ((3.0, 3.083), (17.2, 17.283), (101.0, 101.083)):
        if p.backdrop == "phosphor" and theme_fx._phosphor_flash(t1) != theme_fx._phosphor_flash(t2):
            continue
        a, b = render(p, size, t1), render(p, size, t2)
        changed = np.argwhere(np.abs(a.astype(int) - b.astype(int)).max(2) > 0)
        rects = (theme_fx.moving_rects(p, size.width(), size.height(), t1) or []) + \
                (theme_fx.moving_rects(p, size.width(), size.height(), t2) or [])
        mask = np.zeros((size.height(), size.width()), bool)
        for r in rects:
            x0, y0 = max(0, r.left()), max(0, r.top())
            mask[y0:max(y0, r.bottom() + 1), x0:max(x0, r.right() + 1)] = True
        outside = int(sum(1 for (y, x) in changed if not mask[y, x]))
        covered = mask.mean()
        if outside or covered > 0.75 and p.backdrop not in ("synthwave", "stars"):
            check(False, f"{name}: {outside} changed pixels outside the repaint region ({covered:.0%} of the area)")
            break
    else:
        check(True, f"{name}: every pixel that moves is inside the (smaller) repaint region")

# ---------------------------------------------------------------- wheel guard
from afterglow.gui import wheel_guard
host = QScrollArea()
inner = QWidget()
lay = QVBoxLayout(inner)
lay.addSpacing(600)
combo = CustomComboBox()
combo.addItems(["a", "b", "c"])
lay.addWidget(combo)
lay.addSpacing(1200)
host.setWidget(inner)
host.resize(300, 400)
host.show()
host.verticalScrollBar().setValue(400)
pump(0.3)
check(combo.property("_afterglow_wheel_guard") is True, "a combo box gets the wheel guard when it is shown")
before_scroll = host.verticalScrollBar().value()
c = QPointF(combo.width() / 2, combo.height() / 2)
ev = QWheelEvent(c, QPointF(combo.mapToGlobal(c.toPoint())), QPoint(0, 0), QPoint(0, -120),
                 Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
QApplication.sendEvent(combo, ev)
pump(0.2)
check(combo.currentIndex() == 0 and host.verticalScrollBar().value() != before_scroll,
      "the wheel over a combo box scrolls the page and leaves the box alone")
host.close()
w.close()

print("\n%d failed" % len(fails) if fails else "\nall passed")
os._exit(1 if fails else 0)
