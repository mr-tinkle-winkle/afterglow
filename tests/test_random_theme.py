"""
Settings > General > Theme > Random Theme on Launch: each start picks one of the
chosen themes (never the same twice in a row when there's a choice).

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_random_theme.py
"""
import os, sys, tempfile, random
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="rndtheme_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
app = QApplication([])
from afterglow import db, config
from afterglow.gui import random_theme, theme_presets

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


db.init_db()
a = config.load().appearance
check(a.random_theme is False and a.random_theme_pool == "", "off by default, every theme in the pool")
check(random_theme.pick_on_launch() is None and config.load().appearance.theme == "classic", "off: nothing changes")

s = config.load(); s.appearance.random_theme = True; config.save(s)
rng = random.Random(1)
seen = set()
last = config.load().appearance.theme
for _ in range(60):
    t = random_theme.pick_on_launch(rng)
    check_ok = t != last and config.load().appearance.theme == t
    if not check_ok:
        check(False, f"picked {t} after {last}")
    seen.add(t)
    last = t
check(len(seen) > len(theme_presets.ORDER) // 2, f"on: picks across the themes ({len(seen)} seen)")
check(not any(f.startswith("picked") for f in fails), "...never the same twice in a row, and saved")

s = config.load(); s.appearance.random_theme_pool = "newspaper,scope,bogus"; config.save(s)
picks = {random_theme.pick_on_launch(rng) for _ in range(20)}
check(picks == {"newspaper", "scope"}, f"a chosen pool: only those (unknown ids ignored) ({picks})")
s = config.load(); s.appearance.random_theme_pool = "scope"; config.save(s)
check(random_theme.pick_on_launch(rng) == "scope" and random_theme.pick_on_launch(rng) == "scope",
      "a pool of one: always that one")

# Settings UI
s = config.load(); s.appearance.random_theme_pool = ""; config.save(s)
from afterglow.gui.settings_page import SettingsPage
sp = SettingsPage()
sp.show_tab("Theme")
check(sp.random_theme_check.isChecked(), "Settings > Theme: Random Theme on Launch shown ticked")
n = len(theme_presets.ORDER)
check(sp.random_theme_pick_btn.text() == f"Themes ({n})…" and sp.random_theme_pick_btn.isEnabled(),
      "...Themes button counts every theme")


def choose():
    d = sp._random_theme_dialog
    from afterglow.gui.custom_checkbox import CustomCheckBox
    boxes = d.findChildren(CustomCheckBox)
    for b in boxes:
        b.setChecked(b.text() in (theme_presets.NAMES["newspaper"], theme_presets.NAMES["aero"]))
    d.accept()


QTimer.singleShot(300, choose)
sp._choose_random_themes()
pool = config.load().appearance.random_theme_pool
check(set(pool.split(",")) == {"newspaper", "aero"}, f"...choosing themes saves the pool ({pool})")
check(sp.random_theme_pick_btn.text() == "Themes (2)…", "...and the button says 2")
sp.random_theme_check.setChecked(False); sp._save()
check(config.load().appearance.random_theme is False and not sp.random_theme_pick_btn.isEnabled(),
      "unticking turns it off (Themes button greyed)")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
