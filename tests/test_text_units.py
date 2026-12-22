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

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
