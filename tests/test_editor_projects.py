"""
Editor projects (nle/projects.py; the Advanced Editor's Projects tab, left of
Media): new (empty), enter / leave (back to the clip you were editing), the
first clip sets size and fps, own copies of every clip (the Library clip can
change or go), rename / delete, export = a new Library clip, re-export updates
that clip (with an edit backup).

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_editor_projects.py
"""
import os, sys, tempfile, subprocess, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="edproj_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config
db.init_db()
CLIPS = config.load().clips_path()
CLIPS.mkdir(parents=True, exist_ok=True)


def ff(*a):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *a], check=True)


ff("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-f", "lavfi", "-i", "sine", "-t", "3",
   "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(CLIPS / "a clip.mp4"))
ff("-f", "lavfi", "-i", "testsrc=size=320x180:rate=60", "-f", "lavfi", "-i", "sine", "-t", "2",
   "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(CLIPS / "b clip.mp4"))

from PySide6.QtWidgets import QApplication, QDialog
app = QApplication([])
from afterglow import library
from afterglow.gui.main_window import MainWindow
from afterglow.gui.advanced_editor import page as page_mod
from afterglow.nle import projects

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(s):
    end = time.perf_counter() + s
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.004)


def dur(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                          "-of", "csv=p=0", str(path)]))


library.scan_and_ingest_new_videos()
vids = {v.filename: v for v in library.list_videos()}
a, b = vids["a clip.mp4"], vids["b clip.mp4"]
w = MainWindow()
w.resize(1700, 1000)
w.show()
pump(1.0)
w._open_in_editor(a.id)
pump(2.0)
ed = w.editor_page
ctl = ed.ctl
br = ed.browser
check(ctl.mode == "library" and ed.current_video_id == a.id, "editing a clip")

# the Projects tab: first on screen, its own page
tabs = [br._group.button(i) for i in (br.PROJECTS_PAGE, 0, 1)]
check(tabs[0].text() == "Projects" and tabs[0].x() < tabs[1].x(), "Projects tab, left of Media")
tabs[0].click()
pump(0.2)
check(br.stack.currentIndex() == br.PROJECTS_PAGE and br.projects_list.count() == 0, "...no projects yet")
check(not br.project_bar.isVisible(), "...no 'In project' bar while editing a clip")

# New Project: empty, entered
ed.new_project()
pump(0.5)
pid = ctl.editor_project_id
check(ctl.mode == "project" and pid and not list(ctl.project.all_segments()), "New Project: an empty project, entered")
check(br.projects_list.count() == 1 and "Untitled Project" in br.projects_list.item(0).text(), "...listed")
check(br.project_bar.isVisible() and "Untitled Project" in br.project_label.text(), "...'In project' bar + Leave")
check(ed.name_edit.text() == "Untitled Project", "...its name in the editor's name box")

# the first clip sets size and fps; the project keeps its own copy
ctl.add_file(str(b.path), t=0.0)
pump(0.3)
p = ctl.project
check((p.width, p.height, round(p.fps)) == (320, 180, 60), f"the first clip sets the size and fps ({p.width}x{p.height}@{p.fps})")
src = next(pt.source for s in p.all_segments() for pt in s.parts if pt.has_video)
check(Path(src).parent == projects.media_dir(pid) and Path(src).exists(), "the project uses its own copy of the clip")
check(next(iter(p.all_segments())).name == "b clip.mp4", "...named after the clip, not the copy")
ctl.add_file(str(a.path), t=2.0)
pump(0.3)
check((p.width, p.height) == (320, 180), "a second clip doesn't change the size")
check(abs(p.duration - 5.0) < 0.1, f"two clips on the timeline ({p.duration:.2f} s)")
ctl.autosave_now()

# rename (the name box), leave -> back to the clip
ed.name_edit.setText("Montage")
ed._on_name_edited()
check(projects.meta(pid)["name"] == "Montage" and "Montage" in br.projects_list.item(0).text(), "rename from the name box")
ed.leave_project()
pump(0.5)
check(ctl.mode == "library" and ed.current_video_id == a.id, "Leave Project: back on the clip you were editing")
check(not br.project_bar.isVisible(), "...the bar goes")

# enter again: everything's there
ed.open_project(pid)
pump(0.5)
check(ctl.mode == "project" and len(list(ctl.project.all_segments())) == 2, "entering again: the project as you left it")
if os.environ.get("PROJ_SHOTS"):
    br._group.button(br.PROJECTS_PAGE).click(); pump(0.6); w.grab().save("/tmp/proj_editor.png")

# the Library clip changes / disappears: the project doesn't care
library.apply_trim(b.id, 0.5, 1.5)
check(abs(dur(src) - 2.0) < 0.1, "trimming the Library clip leaves the project's copy alone")

# export: a new Library clip, named after the project
page_mod.SaveDialog.exec = lambda self: QDialog.Accepted
ed.save()
pump(0.5)
m = projects.meta(pid)
vid = m.get("exported_video_id")
check(vid is not None, "Export: the project remembers its clip")
v1 = library.get_video(vid)
check(v1.title == "Montage" and abs(dur(v1.path) - 5.0) < 0.15, f"...a new Library clip “Montage”, 5 s ({dur(v1.path):.2f})")
n_before = len(library.list_videos())
# re-export: the same clip, updated, with an edit backup
ctl.perform("trim", lambda pr: setattr(next(iter(pr.all_segments())), "start", 0.0))
segs = sorted(ctl.project.all_segments(), key=lambda s: s.start)
from afterglow.nle import ops
ctl.perform("delete", lambda pr: ops.delete_segments(pr, [segs[-1].id]) if hasattr(ops, "delete_segments") else None)
if abs(ctl.project.duration - 5.0) < 0.1:          # (no delete op by that name: drop it by hand)
    def drop(pr):
        for t in pr.tracks:
            t.segments = [s for s in t.segments if s.id != segs[-1].id]
    ctl.perform("delete", drop)
ed.save()
pump(0.5)
v2 = library.get_video(vid)
check(len(library.list_videos()) == n_before, "re-export: no new clip")
check(abs(dur(v2.path) - 2.0) < 0.15, f"...the same clip, updated ({dur(v2.path):.2f} s)")
check(v2.has_edit and v2.backup_path and abs(dur(v2.backup_path) - 5.0) < 0.15, "...the previous export kept as its edit backup")
# the exported clip deleted: the next export makes a new one
library.delete_videos([vid]) if hasattr(library, "delete_videos") else library.delete_video(vid)
ed.save()
pump(0.5)
m = projects.meta(pid)
check(m["exported_video_id"] not in (None, vid), "the exported clip deleted: the next export makes a new one")

# a second project, delete
ed.leave_project()
pump(0.3)
pid2 = projects.create("Second")
br.refresh_projects()
check(br.projects_list.count() == 2, "two projects listed")
from afterglow.gui import custom_message_dialog as cmd
import afterglow.gui.advanced_editor.browser as bmod
cmd.ask_confirm = lambda *a_, **k: True
for i in range(br.projects_list.count()):
    if br.projects_list.item(i).data(0x0100) == pid2:
        br.projects_list.setCurrentRow(i)
br._delete_project()
check(br.projects_list.count() == 1 and not projects._dir(pid2).exists(), "Delete: the project and its copies go")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
