"""
Text transitions by unit: Type in/out per letter or per word; Delay in/out
words-then-letters (default), per word, or per letter.

    python3 tests/test_text_units.py
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow.nle.model import TextStyle
from afterglow.nle import render

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


TXT = "hello big world"
st = TextStyle(text=TXT, type_in=1.0)
check(st.type_unit == "letter" and st.delay_unit == "", "defaults: type per letter, delay words-then-letters")
shown_l = {render.typed_state(st, t / 20, 10.0)[0] for t in range(0, 21)}
check(len(shown_l) > 8, f"per letter: many partial lengths ({sorted(shown_l)})")
st.type_unit = "word"
shown_w = {render.typed_state(st, t / 40, 10.0)[0] for t in range(0, 41)}
check(shown_w <= {0, 5, 9, 15}, f"per word: only whole words ({sorted(shown_w)})")
check({5, 9} <= shown_w, "...each word appears in turn")
st2 = TextStyle(text=TXT, type_out=1.0, type_unit="word")
out = {render.typed_state(st2, 9.0 + t / 40, 10.0)[0] for t in range(0, 41)}
check(out <= {0, 5, 9, 15}, f"per word, typing out: whole words go ({sorted(out)})")

# Delay
def alphas(unit, t, out=False):
    s = TextStyle(text=TXT, delay_in=0 if out else 1.0, delay_out=1.0 if out else 0, delay_unit=unit)
    return render.delay_alphas(s, t, 10.0)

a = alphas("word", 0.3)
for first, L in render.text_words(TXT):
    if len({round(x, 6) for x in a[first:first + L]}) != 1:
        check(False, f"per word: a word's letters fade together ({a[first:first+L]})")
check(not [f for f in fails if f.startswith("per word: a word")], "per word: each word's letters fade together")
check(a[0] > a[6] >= a[10], "...words one after another")
a = alphas("letter", 0.3)
letters = [a[i] for i in range(len(TXT)) if not TXT[i].isspace()]
check(all(x >= y for x, y in zip(letters, letters[1:])) and letters[0] > letters[-1], "per letter: in reading order")
check(len({round(x, 3) for x in letters}) >= 5, f"...each letter on its own ({[round(x,2) for x in letters]})")
check(alphas("letter", 1.01) == [1.0] * len(TXT) and alphas("word", 1.01) == [1.0] * len(TXT), "all shown once done")
check(alphas("letter", 0.0)[0] == 0.0 and alphas("word", 0.0)[0] == 0.0, "nothing at the start")
a = alphas("letter", 9.5, out=True)
letters = [a[i] for i in range(len(TXT)) if not TXT[i].isspace()]
check(letters[0] < letters[-1] and all(x <= y for x, y in zip(letters, letters[1:])),
      "per letter out: letters go in reading order, first one first")
a = alphas("word", 9.5, out=True)
check(len({round(x, 6) for x in a[0:5]}) == 1 and a[0] <= a[12], "per word out: whole words, in reading order")
d = alphas("", 0.3)
check(d is not None and len({round(x, 3) for x in d[0:5]}) > 1, "default unchanged: letters follow within the word")

# Motion by word / letter: Bounce, Animate in/out, Jiggle, Idle on each piece in turn
from afterglow.nle import comic
m = TextStyle(text=TXT, bounce_in=1.0, anim_out="pop", anim_out_dur=1.0, idle="pulse")
check(m.motion_unit == "", "Motion by: whole text by default")
check(comic.text_motion(m, 0.3, 10.0, 1920, 1080)[1] != 0.0, "whole text: the element moves")
for unit in ("word", "letter"):
    m.motion_unit = unit
    check(comic.text_motion(m, 0.3, 10.0, 1920, 1080) == (0.0, 0.0, 0.0, 1.0, 1.0, 1.0),
          f"{unit}: the element itself stays put")
    check(comic.unit_motion_on(m) and comic.has_letter_motion(m), f"{unit}: drawn piece by piece")
    n = 3 if unit == "word" else 13
    ys = [abs(comic.unit_motion(m, j, n, 0.3, 10.0, 1920, 1080)[1]) for j in range(n)]
    check(ys[0] < ys[-1] and ys[-1] == max(ys),
          f"{unit} bounce: earlier pieces nearer home ({[round(y) for y in ys]})")
    landed = [comic.unit_motion(m, j, n, 1.0, 10.0, 1920, 1080)[1] for j in range(n)]
    check(all(abs(y) < 1e-6 for y in landed), f"{unit}: all landed when the bounce ends")
    sc = [comic.unit_motion(m, j, n, 9.5, 10.0, 1920, 1080)[3] for j in range(n)]
    check(sc[0] <= sc[-1] and sc[0] < 0.999, f"{unit} pop out: in reading order ({[round(x, 2) for x in sc]})")
    ph = {round(comic.unit_motion(m, j, n, 5.0, 10.0, 1920, 1080)[3], 4) for j in range(n)}
    check(len(ph) > 1, f"{unit} idle: pieces out of step")

# and it draws: the words are in different places per unit at mid-bounce
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
app = QApplication.instance() or QApplication([])
from afterglow.nle import save
from afterglow.nle.model import Project, Track, Segment, Part, KIND_TEXT
import copy
proj = Project(width=640, height=360, fps=30)
seg = Segment(start=0.0, parts=[Part(kind=KIND_TEXT, src_in=0, src_out=4.0, text=TextStyle(text="AAA BBB CCC",
              font_size=0.15, bounce_in=1.0))])
proj.tracks = [Track(segments=[seg])]
imgs = {}
for unit in ("", "word", "letter"):
    seg.parts[0].text.motion_unit = unit
    r = render.Renderer(proj)
    imgs[unit] = [r.frame(t, 640, 360) for t in (0.45, 2.0)]
    r.close()
def ink(img):
    return sum(1 for x in range(0, img.width(), 4) for y in range(0, img.height(), 4) if img.pixelColor(x, y).value() > 128)
check(all(ink(imgs[u][1]) > 30 for u in imgs), "all three draw the text once landed")
check(imgs["word"][0] != imgs[""][0] and imgs["letter"][0] != imgs["word"][0], "...and move differently mid-bounce")
check(imgs["word"][1] == imgs[""][1] == imgs["letter"][1], "...ending in exactly the same place")
for u, (a_, b_) in imgs.items():
    a_.save(f"/tmp/units_{u or 'whole'}_mid.png")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
