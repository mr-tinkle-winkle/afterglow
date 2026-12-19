"""
Pages open at once: a click on a page that isn't built yet shows its loading
stand-in (spinner + "Loading Settings…") immediately and the page replaces
it once built; with Preload Pages on (default) idle time builds Settings,
the Editor (and Friends) in the background; off, nothing is built until used.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_page_loading.py
"""
import os, sys, tempfile, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="pageload_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config
db.init_db()
from afterglow.gui.main_window import MainWindow, _SETTINGS_INDEX, _EDITOR_INDEX
from afterglow.gui.loading_page import LoadingPage

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents(); time.sleep(0.005)


check(config.load().preload_pages is True, "Preload Pages is on by default")

# ---- off: nothing preloads; a click shows the stand-in first
s = config.load(); s.preload_pages = False; config.save(s)
w = MainWindow(); w.resize(1400, 900); w.show(); pump(0.5)
t0 = time.perf_counter()
w.settings_nav_btn.click()
dt = (time.perf_counter() - t0) * 1000
check(isinstance(w.stack.currentWidget(), LoadingPage) and w._settings_page is None,
      f"a click on Settings switches to its loading stand-in at once ({dt:.0f} ms), before building it")
pump(1.0)
check(w._settings_page is not None and w.stack.currentWidget() is w._settings_page, "...then the page replaces it")
w.editor_nav_btn.click()
check(isinstance(w.stack.currentWidget(), LoadingPage), "same for the Editor")
pump(1.0)
check(w._editor_page is not None and w.stack.currentWidget() is w._editor_page, "...built and shown")
w.library_nav_btn.click(); pump(0.3)
w2 = MainWindow(); w2.resize(1400, 900); w2.show(); pump(7.0)
check(w2._settings_page is None and w2._editor_page is None, "Preload Pages off: idle time builds nothing")
w.close(); w2.close()

# ---- on: idle time builds them, one at a time
s = config.load(); s.preload_pages = True; config.save(s)
w = MainWindow(); w.resize(1400, 900); w.show(); pump(0.5)
check(w._settings_page is None and w._editor_page is None, "not built at startup")
end = time.time() + 10
while w._settings_page is None and time.time() < end:
    app.processEvents(); time.sleep(0.005)
check(w._settings_page is not None and w._editor_page is None, "idle: Settings is built first, in the background")
check(w.stack.currentIndex() != _SETTINGS_INDEX, "...without leaving the Library")
pump(1.5)
check(w._editor_page is not None, "...then the Editor")
t0 = time.perf_counter(); w.settings_nav_btn.click(); app.processEvents()
check(w.stack.currentWidget() is w._settings_page, "a preloaded page opens straight away")
s = config.load()
from afterglow.gui.settings_page import SettingsPage
check(hasattr(w._settings_page, "preload_pages_checkbox") and w._settings_page.preload_pages_checkbox.isChecked(),
      "Settings > Advanced > Performance > Preload Pages")
w.close()

print()
print(f"{len(fails)} failure(s)" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
