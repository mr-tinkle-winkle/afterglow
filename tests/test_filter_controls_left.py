"""Settings > Filters > Controls on the Left (on by default): each filter's
controls sit right after a shared name column, not at the window's far right."""
import os, sys, tempfile, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="controls_left_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config, library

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


db.init_db()
check(config.load().filter_display.controls_left is True, "on by default")
for n in ["Funny", "A Much Longer Filter Name", "Clutch"]:
    library.create_tag(n)
from afterglow.gui.filters_settings_page import FiltersSettingsPage
page = FiltersSettingsPage()
page.resize(2200, 700)
page.show()
pump()
rows = page._tag_rows
xs = {r.category_combo.geometry().x() for r in rows}
check(len(xs) == 1, f"every row's controls start in the same column ({xs})")
check(max(r.folder_check.geometry().x() for r in rows) < 1400, "...and sit on the left of a wide window")
longest = max(rows, key=lambda r: len(r.tag_name))
check(longest.name_label.width() >= longest.name_label.sizeHint().width(), "the longest name isn't cut off")

page.controls_left_check.setChecked(False)
pump()
check(min(r.folder_check.geometry().x() for r in rows) > 1700, "off: the controls go to the far right (as before)")
page.save(quiet=True)
check(config.load().filter_display.controls_left is False, "...and it's saved")
page.controls_left_check.setChecked(True)
pump()
check(len({r.category_combo.geometry().x() for r in rows}) == 1 and rows[0].folder_check.geometry().x() < 1400,
      "on again: back on the left")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
