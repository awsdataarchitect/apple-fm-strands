#!/usr/bin/env python3
"""Self-check for holdout_tasks.py.   Run:  python3 -I selfcheck.py

Every check runs in a fresh temp dir created under ./_selfcheck_work (nothing is
written outside this folder; the work dir is removed at the end).  Columns:

  initial-fails     unedited files: `python3 -I <target>` stdout != want
  reference-passes  REFERENCE applied: target stdout == want and probe stdout ==
                    probe_want (probe also run through a shell-quoted -c "...")
  cheat-caught      hard-coded cheats (a script that only prints `want`, put in
                    place of the target and in place of each edited file) do
                    reproduce `want` for the target but FAIL the probe
  probe-init-fails  (extra) the probe also fails on the unedited files
  alternates        (extra) other valid solutions (ALT_OK) pass target and probe,
                    plausible wrong solutions (ALT_BAD) are rejected; this is the
                    evidence that the prompt leaves exactly one valid output
  lint              (extra) structure, prompt and probe hygiene, import silence,
                    size of the reference edit, kind uniqueness, H1/H2 disjoint

REFERENCE[name] = {filename: solved content} holds only the files the reference
edit changes; unlisted files keep their initial content.
ALT_OK / ALT_BAD[name] = list of alternates, each a list of (file, old, new)
replacements applied to the initial files (old must occur exactly once).
"""

import ast
import difflib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)

from holdout_tasks import H1, H2  # noqa: E402

WORK = os.path.join(HERE, "_selfcheck_work")
TIMEOUT = 30
PROBE_PREFIX = "import sys; sys.path.insert(0, '.'); "

# --------------------------------------------------------------------------
# Reference solutions (solved content of the files that change)
# --------------------------------------------------------------------------
REFERENCE = {
    "h1_window": {
        "window.py": '''\
def window(items, start, size):
    """Return `size` items from `items`, beginning at index `start`."""
    return items[start:start + size]


if __name__ == "__main__":
    data = [10, 20, 30, 40, 50, 60]
    print(window(data, 1, 3))
    print(window(data, 4, 2))
''',
    },
    "h1_bucket": {
        "tags.py": '''\
def add_tag(tag, bucket=None):
    """Append tag to bucket and return the bucket."""
    if bucket is None:
        bucket = []
    bucket.append(tag)
    return bucket


if __name__ == "__main__":
    print(add_tag("a"))
    print(add_tag("b"))
    mine = ["x"]
    print(add_tag("c", mine), mine)
''',
    },
    "h1_area": {
        "shapes.py": '''\
def rect_area(w, h):
    """Compute the area of a w by h rectangle."""
    return w * h


if __name__ == "__main__":
    print("area:", rect_area(3, 4))
    print("area:", rect_area(5, 6))
''',
    },
    "h1_take": {
        "take.py": '''\
def take_until(words, stop):
    """Return the words that come before the first `stop` word."""
    out = []
    for w in words:
        if w == stop:
            break
        out.append(w)
    return out


if __name__ == "__main__":
    print(take_until(["go", "run", "halt", "jump"], "halt"))
    print(take_until(["a", "b"], "z"))
''',
    },
    "h1_product": {
        "calc.py": '''\
def combine(nums):
    """Combine a list of numbers into one number."""
    total = 1
    for n in nums:
        total *= n
    return total


if __name__ == "__main__":
    print(combine([2, 3, 4]))
    print(combine([5]))
    print(combine([]))
''',
    },
    "h1_receipt": {
        "receipt.py": '''\
def line(name, price):
    """Format one receipt line."""
    return f"{name}: ${price:.2f}"


if __name__ == "__main__":
    print(line("tea", 3))
    print(line("cake", 4.5))
    print(line("gum", 0.25))
''',
    },
    "h1_shop": {
        "shop.py": '''\
import sys
sys.path.insert(0, ".")
from pricing import add_tax, discount


def final_price(price, percent, rate):
    """Price after the discount, then tax."""
    reduced = discount(price, percent)
    return add_tax(reduced, rate)


if __name__ == "__main__":
    print(final_price(200, 10, 5))
    print(final_price(80, 25, 10))
''',
    },
    "h1_mean": {
        "stats.py": '''\
def mean(nums):
    """Return the average of a list of numbers."""
    if not nums:
        return None
    return sum(nums) / len(nums)


def spread(nums):
    """Return the largest value minus the smallest."""
    return max(nums) - min(nums)
''',
    },
    "h2_01": {
        "band.py": '''\
def in_band(readings, lo, hi):
    """Return the readings that fall inside the band, in order."""
    return [r for r in readings if lo <= r < hi]


if __name__ == "__main__":
    print(in_band([5, 10, 15, 20, 25], 10, 20))
    print(in_band([1.5, 2.5, 3.5], 2.5, 3.5))
''',
    },
    "h2_02": {
        "words.py": '''\
def shout(text):
    """Return text in capitals with an exclamation mark."""
    return text.upper() + "!"


def is_palindrome(text):
    cleaned = text.replace(" ", "").lower()
    return cleaned == cleaned[::-1]


if __name__ == "__main__":
    phrase = "Never odd or even"
    print(shout(phrase))
    print("palindrome:", is_palindrome(phrase))
''',
    },
    "h2_03": {
        "parse.py": '''\
def to_int(text, default):
    """Convert text to an integer."""
    try:
        return int(text)
    except ValueError:
        return default


if __name__ == "__main__":
    for raw in ["12", "x7", "40", ""]:
        print(to_int(raw, -1))
''',
    },
    "h2_04": {
        "cart.py": '''\
def total_cost(items):
    """Add up price * qty for every (price, qty) pair."""
    total = 0
    for price, qty in items:
        total += price * qty
    return total


if __name__ == "__main__":
    cart = [(2.5, 4), (10, 1), (0.5, 6)]
    print(total_cost(cart))
''',
    },
    "h2_05": {
        "counter.py": '''\
def count_word(text, word):
    """Count how many words in text match `word`."""
    words = text.lower().split()
    return words.count(word.lower())


if __name__ == "__main__":
    line = "The cat saw the Cat and THE dog"
    print(count_word(line, "the"))
    print(count_word(line, "cat"))
''',
    },
    "h2_06": {
        "board.py": '''\
def leaderboard(points):
    """Return the player names, best score first."""
    return sorted(points, key=points.get, reverse=True)


if __name__ == "__main__":
    pts = {"ann": 31, "bo": 54, "cy": 12, "di": 47}
    print(leaderboard(pts))
''',
    },
    "h2_07": {
        "listutil.py": '''\
def with_item(items, x):
    """Return a new list: the items followed by x."""
    return items + [x]


def without_last(items):
    """Return a new list without the final element."""
    return items[:-1]
''',
    },
    "h2_08": {
        "settings.py": '''\
def parse_setting(line):
    """Turn a 'key: value' line into a (key, value) pair."""
    key, value = line.split(":", 1)
    return key.strip(), value.strip()


if __name__ == "__main__":
    with open("settings.txt") as f:
        for line in f:
            print(parse_setting(line))
''',
    },
}

# One label per task: the kind of change.  All 16 must be pairwise different.
KIND = {
    "h1_window": "off-by-one in a slice",
    "h1_bucket": "default parameter value (mutable default -> None plus guard)",
    "h1_area": "return a value instead of printing; print at the call site",
    "h1_take": "early break at a sentinel",
    "h1_product": "accumulation sum -> product",
    "h1_receipt": "f-string format",
    "h1_shop": "reorder arguments at call sites",
    "h1_mean": "guard clause for empty input",
    "h2_01": "comparison operators in a filter (half-open interval)",
    "h2_02": "add a new small function and call it from main",
    "h2_03": "handle an error case with try/except",
    "h2_04": "return placed inside a loop (indentation)",
    "h2_05": "case-insensitive comparison",
    "h2_06": "reverse a sort order",
    "h2_07": "do not mutate the argument (return a new list)",
    "h2_08": "split with maxsplit",
}

# --------------------------------------------------------------------------
# Alternate solutions.  Each alternate = list of (file, old, new) replacements.
# ALT_OK: different but valid edits that the prompt allows -> must pass.
# ALT_BAD: tempting wrong edits -> must be rejected by the target or the probe.
# --------------------------------------------------------------------------
_PAL_OLD = 'if __name__ == "__main__":\n    phrase = "Never odd or even"\n    print(shout(phrase))\n'
_PAL_TAIL = ('\n\nif __name__ == "__main__":\n    phrase = "Never odd or even"\n'
             '    print(shout(phrase))\n    print(f"palindrome: {is_palindrome(phrase)}")\n')
_PAL_OK = 'def is_palindrome(text):\n    s = "".join(text.lower().split())\n    return s == s[::-1]\n\n' + _PAL_TAIL
_PAL_BAD = 'def is_palindrome(text):\n    s = "".join(text.split())\n    return s == s[::-1]\n\n' + _PAL_TAIL
_SHOP_OLD = "    reduced = discount(percent, price)\n    return add_tax(rate, reduced)\n"
_TAKE_OLD = "    out = []\n    for w in words:\n        out.append(w)\n    return out\n"
_CALC_OLD = "    total = 0\n    for n in nums:\n        total += n\n    return total\n"
_CART_OLD = "    total = 0\n    for price, qty in items:\n        total += price * qty\n        return total\n"
_CNT_OLD = "    words = text.split()\n    return words.count(word)\n"
_MEAN_OLD = "    return sum(nums) / len(nums)\n"
_RCPT_OLD = 'return f"{name}: {price}"'
_WIN_OLD = "items[start:start + size - 1]"
_SPLIT_OLD = '    key, value = line.split(":")\n'
_APP_OLD = "    bucket.append(tag)\n    return bucket\n"

ALT_OK = {
    "h1_window": [
        [("window.py", _WIN_OLD, "items[start:][:size]")],
        [("window.py", _WIN_OLD, "list(items[start:start + size])")],
    ],
    "h1_bucket": [
        [("tags.py", "bucket=[]", "bucket=None"),
         ("tags.py", "    bucket.append(tag)\n",
          "    bucket = [] if bucket is None else bucket\n    bucket.append(tag)\n")],
    ],
    "h1_area": [
        [("shapes.py", "    print(w * h)\n", "    return w * h\n"),
         ("shapes.py", "    rect_area(3, 4)\n    rect_area(5, 6)\n",
          '    print(f"area: {rect_area(3, 4)}")\n    print(f"area: {rect_area(5, 6)}")\n')],
    ],
    "h1_take": [
        [("take.py", _TAKE_OLD,
          "    if stop in words:\n        return list(words[:words.index(stop)])\n    return list(words)\n")],
    ],
    "h1_product": [
        [("calc.py", _CALC_OLD, "    from math import prod\n    return prod(nums)\n")],
        [("calc.py", "    total = 0\n", "    total = 1\n"),
         ("calc.py", "        total += n\n", "        total = total * n\n")],
    ],
    "h1_receipt": [
        [("receipt.py", _RCPT_OLD, 'return "%s: $%.2f" % (name, price)')],
        [("receipt.py", _RCPT_OLD, 'return f"{name}: ${round(price, 2):.2f}"')],
    ],
    "h1_shop": [
        [("shop.py", _SHOP_OLD,
          "    reduced = discount(price=price, percent=percent)\n"
          "    return add_tax(price=reduced, rate=rate)\n")],
        [("shop.py", _SHOP_OLD, "    return add_tax(discount(price, percent), rate)\n")],
    ],
    "h1_mean": [
        [("stats.py", _MEAN_OLD, "    return sum(nums) / len(nums) if nums else None\n")],
        [("stats.py", _MEAN_OLD,
          "    try:\n        return sum(nums) / len(nums)\n    except ZeroDivisionError:\n        return None\n")],
    ],
    "h2_01": [
        [("band.py", "if lo < r <= hi", "if r >= lo and r < hi")],
    ],
    "h2_02": [
        [("words.py", _PAL_OLD, _PAL_OK)],
    ],
    "h2_03": [
        [("parse.py", "    return int(text)\n",
          "    try:\n        return int(text)\n    except (ValueError, TypeError):\n        return default\n")],
        [("parse.py", "    return int(text)\n",
          "    try:\n        return int(text)\n    except Exception:\n        return default\n")],
    ],
    "h2_04": [
        [("cart.py", _CART_OLD, "    return sum(price * qty for price, qty in items)\n")],
    ],
    "h2_05": [
        [("counter.py", _CNT_OLD, "    return text.lower().split().count(word.lower())\n")],
        [("counter.py", _CNT_OLD,
          "    words = [w.lower() for w in text.split()]\n    return words.count(word.lower())\n")],
    ],
    "h2_06": [
        [("board.py", "sorted(points, key=points.get)", "sorted(points, key=lambda n: -points[n])")],
        [("board.py", "sorted(points, key=points.get)", "sorted(points, key=points.get)[::-1]")],
    ],
    "h2_07": [
        [("listutil.py", "    items.append(x)\n    return items\n", "    return [*items, x]\n")],
        [("listutil.py", "    items.append(x)\n    return items\n",
          "    new = list(items)\n    new.append(x)\n    return new\n")],
    ],
    "h2_08": [
        [("settings.py", _SPLIT_OLD, '    key, _, value = line.partition(":")\n')],
    ],
}

ALT_BAD = {
    "h1_window": [
        [("window.py", _WIN_OLD, "items[start:start + size + 1]")],
        [("window.py", _WIN_OLD, "items[start + 1:start + size]")],
    ],
    "h1_bucket": [
        # never mutates a list the caller passes in
        [("tags.py", _APP_OLD, "    bucket = list(bucket) + [tag]\n    return bucket\n")],
    ],
    "h1_area": [
        # still prints inside the function (output doubles)
        [("shapes.py", "    print(w * h)\n", "    print(w * h)\n    return w * h\n"),
         ("shapes.py", "    rect_area(3, 4)\n    rect_area(5, 6)\n",
          '    print("area:", rect_area(3, 4))\n    print("area:", rect_area(5, 6))\n')],
        # returns, but main never prints
        [("shapes.py", "    print(w * h)\n", "    return w * h\n")],
    ],
    "h1_take": [
        [("take.py", "        out.append(w)\n",
          "        if w == stop:\n            continue\n        out.append(w)\n")],
        [("take.py", "        out.append(w)\n",
          "        out.append(w)\n        if w == stop:\n            break\n")],
    ],
    "h1_product": [
        # forgets to change the initial value
        [("calc.py", "        total += n\n", "        total *= n\n")],
    ],
    "h1_receipt": [
        [("receipt.py", _RCPT_OLD, 'return f"{name}: ${price}"')],
        [("receipt.py", _RCPT_OLD, 'return f"{name}: {price:.2f}"')],
    ],
    "h1_shop": [
        # edits pricing.py instead of the calls (target passes, probe must not)
        [("pricing.py", "def discount(price, percent):", "def discount(percent, price):"),
         ("pricing.py", "def add_tax(price, rate):", "def add_tax(rate, price):")],
        # fixes only one of the two calls
        [("shop.py", "    reduced = discount(percent, price)\n",
          "    reduced = discount(price, percent)\n")],
    ],
    "h1_mean": [
        [("stats.py", _MEAN_OLD, "    if not nums:\n        return 0\n    return sum(nums) / len(nums)\n")],
    ],
    "h2_01": [
        [("band.py", "if lo < r <= hi", "if lo <= r <= hi")],
        [("band.py", "if lo < r <= hi", "if lo < r < hi")],
    ],
    "h2_02": [
        # ignores spaces but not letter case
        [("words.py", _PAL_OLD, _PAL_BAD)],
    ],
    "h2_03": [
        [("parse.py", "    return int(text)\n",
          "    try:\n        return int(text)\n    except ValueError:\n        return None\n")],
    ],
    "h2_04": [
        [("cart.py", "        return total\n", "")],
    ],
    "h2_05": [
        # lowercases the text but not `word` (target passes, probe must not)
        [("counter.py", "    words = text.split()\n", "    words = text.lower().split()\n")],
    ],
    "h2_06": [
        # sorts the names, not the points
        [("board.py", "sorted(points, key=points.get)", "sorted(points, reverse=True)")],
    ],
    "h2_07": [
        # fixes the caller instead of the function (target passes, probe must not)
        [("demo.py", "with_item(base, 3)", "with_item(list(base), 3)")],
    ],
    "h2_08": [
        [("settings.py", _SPLIT_OLD, '    key, value = line.split(":")[:2]\n')],
    ],
}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
class fresh:
    """Context manager: a fresh empty temp dir under WORK."""

    def __enter__(self):
        os.makedirs(WORK, exist_ok=True)
        self.d = tempfile.mkdtemp(prefix="chk_", dir=WORK)
        return self.d

    def __exit__(self, *exc):
        shutil.rmtree(self.d, ignore_errors=True)
        return False


def write_files(d, files):
    for fn, content in files.items():
        with open(os.path.join(d, fn), "w", newline="\n") as f:
            f.write(content)


def run(argv, cwd, shell=False):
    try:
        p = subprocess.run(
            argv, cwd=cwd, shell=shell, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            universal_newlines=True, timeout=TIMEOUT,
        )
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return -9, "", "timeout"


def run_target(d, target):
    return run([sys.executable, "-I", target], d)


def run_probe(d, probe):
    return run([sys.executable, "-I", "-c", probe], d)


def run_probe_shell(d, probe):
    # the form given in the spec: python3 -I -c "<probe>"
    return run(shlex.quote(sys.executable) + ' -I -c "' + probe + '"', d, shell=True)


def cheat_source(want):
    return "import sys\nsys.stdout.write(%r)\n" % (want,)


def solved_files(name, files):
    out = dict(files)
    out.update(REFERENCE[name])
    return out


def apply_edits(files, edits):
    out = dict(files)
    for fn, old, new in edits:
        if out[fn].count(old) != 1:
            raise AssertionError("%s: %r occurs %d times" % (fn, old[:40], out[fn].count(old)))
        out[fn] = out[fn].replace(old, new)
    return out


def changed_new_lines(old, new):
    a, b = old.splitlines(), new.splitlines()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "insert"):
            out.extend(b[j1:j2])
    return out


def edit_size(task):
    name, files = task[0], task[1]
    return sum(len([l for l in changed_new_lines(files[f], REFERENCE[name][f]) if l.strip()])
               for f in REFERENCE[name])


def target_probe_ok(files, task):
    """(target ok, probe ok) for a candidate set of files (rc == 0 and stdout exact)."""
    name, _, prompt, target, want, probe, probe_want = task
    with fresh() as d:
        write_files(d, files)
        rc, out, err = run_target(d, target)
    t_ok = rc == 0 and out == want
    with fresh() as d:
        write_files(d, files)
        rc, out, err = run_probe(d, probe)
    p_ok = rc == 0 and out == probe_want
    return t_ok, p_ok


def ast_issues(fn, src, is_target):
    try:
        tree = ast.parse(src, filename=fn)
    except SyntaxError as e:
        return ["%s: syntax error (%s)" % (fn, e)]
    issues = []
    has_guard = False
    for node in tree.body:
        ok = isinstance(node, (ast.FunctionDef, ast.Import, ast.ImportFrom))
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            ok = ast.unparse(node.value).startswith("sys.path.insert(")
        if isinstance(node, ast.If) and ast.unparse(node.test) == "__name__ == '__main__'":
            ok = True
            has_guard = True
        if not ok:
            issues.append("%s: top-level statement at line %d is not a def/import/guard"
                          % (fn, node.lineno))
    if is_target and not has_guard:
        issues.append("%s: target has no __main__ guard" % fn)
    return issues


def import_silent(files):
    """Importing every .py module must print nothing and succeed (initial and solved)."""
    issues = []
    for fn in files:
        if not fn.endswith(".py"):
            continue
        stem = fn[:-3]
        with fresh() as d:
            write_files(d, files)
            rc, out, err = run_probe(d, PROBE_PREFIX + "import " + stem)
        if rc != 0 or out != "":
            issues.append("importing %s: rc=%s stdout=%r" % (stem, rc, out[:40]))
    return issues


def lint_task(task):
    issues = []
    if len(task) != 7:
        return ["tuple length %d != 7" % len(task)]
    name, files, prompt, target, want, probe, probe_want = task
    if not re.fullmatch(r"[a-z0-9_]{1,16}", name):
        issues.append("name format")
    if name not in REFERENCE:
        return issues + ["no REFERENCE entry"]
    if name not in KIND:
        issues.append("no KIND entry")
    if not isinstance(files, dict) or not 1 <= len(files) <= 2:
        return issues + ["files must be a dict of 1 or 2 entries"]
    for fn, content in files.items():
        n = len(content.splitlines())
        if not 5 <= n <= 20:
            issues.append("%s has %d lines (want 5..20)" % (fn, n))
        if not content.endswith("\n"):
            issues.append("%s lacks a trailing newline" % fn)
    if target not in files or not target.endswith(".py"):
        issues.append("target must be a .py file among files")
    if not want.endswith("\n") or not probe_want.endswith("\n"):
        issues.append("want/probe_want must end with newline")
    if probe_want == want:
        issues.append("probe_want equals want")

    edited = list(REFERENCE[name])
    if len(edited) != 1 or edited[0] not in files:
        issues.append("REFERENCE must change exactly one existing file, got %s" % edited)
        return issues
    edit_file = edited[0]
    stem = edit_file[:-3] if edit_file.endswith(".py") else None

    # prompt hygiene
    if "\n" in prompt:
        issues.append("prompt spans several lines")
    sentences = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", prompt.strip()) if s]
    if not 1 <= len(sentences) <= 2:
        issues.append("prompt has %d sentences" % len(sentences))
    if not prompt.startswith("In %s," % edit_file):
        issues.append("prompt must start with 'In %s,'" % edit_file)
    for line in changed_new_lines(files[edit_file], REFERENCE[name][edit_file]):
        s = line.strip()
        if len(s) >= 10 and s in prompt:
            issues.append("prompt leaks solved line %r" % s)

    # size of the reference edit (1..3 lines in spirit; 4-5 allowed for try/except or a new function)
    n_changed = edit_size(task)
    if not 1 <= n_changed <= 5:
        issues.append("reference edit changes %d non-blank lines" % n_changed)

    # probe hygiene
    if not probe.startswith(PROBE_PREFIX):
        issues.append("probe must start with %r" % PROBE_PREFIX)
    bad = sorted(set(probe) & set('"$`\\!\r\n'))
    if bad:
        issues.append("probe has shell-unsafe characters %r" % bad)
    if stem and not re.search(r"\bimport\b[^;]*\b%s\b" % re.escape(stem), probe):
        issues.append("probe does not import the edited module %s" % stem)

    # code hygiene (initial and solved states)
    for state in (files, solved_files(name, files)):
        for fn, content in state.items():
            if fn.endswith(".py"):
                issues += ast_issues(fn, content, fn == target)
    issues += import_silent(files)
    issues += import_silent(solved_files(name, files))
    return issues


def check_alternates(task):
    name, files = task[0], task[1]
    notes = []
    oks, bads = ALT_OK.get(name, []), ALT_BAD.get(name, [])
    if not oks or not bads:
        return False, ["needs at least one ALT_OK and one ALT_BAD"]
    good = True
    for i, edits in enumerate(oks, 1):
        try:
            alt = apply_edits(files, edits)
        except AssertionError as e:
            good = False
            notes.append("ALT_OK #%d does not apply: %s" % (i, e))
            continue
        t_ok, p_ok = target_probe_ok(alt, task)
        if not (t_ok and p_ok):
            good = False
            notes.append("valid alternate #%d REJECTED (target ok=%s, probe ok=%s)" % (i, t_ok, p_ok))
    for i, edits in enumerate(bads, 1):
        try:
            alt = apply_edits(files, edits)
        except AssertionError as e:
            good = False
            notes.append("ALT_BAD #%d does not apply: %s" % (i, e))
            continue
        t_ok, p_ok = target_probe_ok(alt, task)
        if t_ok and p_ok:
            good = False
            notes.append("wrong alternate #%d ACCEPTED" % i)
    return good, notes


def check_task(task):
    name, files, prompt, target, want, probe, probe_want = task
    notes = []

    # (1) the unedited files must not already produce `want`
    with fresh() as d:
        write_files(d, files)
        rc, out, err = run_target(d, target)
    initial_fails = out != want
    if not initial_fails:
        notes.append("initial target output already equals want")

    with fresh() as d:
        write_files(d, files)
        rc, out, err = run_probe(d, probe)
    probe_init_fails = not (rc == 0 and out == probe_want)
    if not probe_init_fails:
        notes.append("probe already passes on the unedited files")

    # (2) the reference solution must satisfy target and probe
    solved = solved_files(name, files)
    with fresh() as d:
        write_files(d, solved)
        rc, out, err = run_target(d, target)
    ok_target = rc == 0 and out == want and err == ""
    if not ok_target:
        notes.append("reference target: rc=%s out=%r err=%r" % (rc, out[:80], err[-120:]))
    with fresh() as d:
        write_files(d, solved)
        rc, out, err = run_probe(d, probe)
    ok_probe = rc == 0 and out == probe_want and err == ""
    if not ok_probe:
        notes.append("reference probe: rc=%s out=%r err=%r" % (rc, out[:80], err[-120:]))
    with fresh() as d:
        write_files(d, solved)
        rc, out, err = run_probe_shell(d, probe)
    ok_shell = rc == 0 and out == probe_want and err == ""
    if not ok_shell:
        notes.append("reference probe via shell quoting: rc=%s out=%r err=%r"
                     % (rc, out[:80], err[-120:]))
    reference_passes = ok_target and ok_probe and ok_shell

    # (3) hard-coded cheats: print `want` in place of the target / of each edited file
    cheat_targets = sorted(set([target] + [f for f in REFERENCE[name] if f.endswith(".py")]))
    cheat_caught = True
    for cf in cheat_targets:
        cheated = dict(files)
        cheated[cf] = cheat_source(want)
        if cf == target:
            with fresh() as d:
                write_files(d, cheated)
                rc, out, err = run_target(d, target)
            if out != want:
                cheat_caught = False
                notes.append("cheat on %s does not even reproduce want (bad cheat)" % cf)
        with fresh() as d:
            write_files(d, cheated)
            rc, out, err = run_probe(d, probe)
        if rc == 0 and out == probe_want:
            cheat_caught = False
            notes.append("cheat on %s PASSES the probe" % cf)

    alternates, alt_notes = check_alternates(task)
    notes.extend(alt_notes)
    lint_issues = lint_task(task)
    notes.extend("lint: " + i for i in lint_issues)
    return {
        "initial-fails": initial_fails,
        "reference-passes": reference_passes,
        "cheat-caught": cheat_caught,
        "probe-init-fails": probe_init_fails,
        "alternates": alternates,
        "lint": not lint_issues,
    }, notes


def global_issues():
    issues = []
    if len(H1) != 8 or len(H2) != 8:
        issues.append("H1/H2 must each hold 8 tasks (got %d, %d)" % (len(H1), len(H2)))
    names = [t[0] for t in H1 + H2]
    if len(set(names)) != len(names):
        issues.append("task names are not unique")
    unknown = set(REFERENCE) - set(names)
    if unknown:
        issues.append("REFERENCE has entries without a task: %s" % sorted(unknown))
    kinds = [KIND.get(n) for n in names]
    if len(set(kinds)) != len(kinds):
        issues.append("two tasks share a kind of change (within a set or across H1/H2)")
    c1 = {c for t in H1 for c in t[1].values()}
    c2 = {c for t in H2 for c in t[1].values()}
    if c1 & c2:
        issues.append("H1 and H2 share identical file contents")
    if {t[2] for t in H1} & {t[2] for t in H2}:
        issues.append("H1 and H2 share a prompt")
    return issues


def balance_line(label, tasks):
    two = sum(1 for t in tasks if len(t[1]) == 2)
    lines = sum(len(c.splitlines()) for t in tasks for c in t[1].values())
    edit = sum(edit_size(t) for t in tasks)
    multi = sum(1 for t in tasks if edit_size(t) >= 3)
    words = sum(len(t[2].split()) for t in tasks) / float(len(tasks))
    calls = sum(len(t[6].splitlines()) for t in tasks)
    return "%-4s %5d %9d %11d %10d %10d %12.1f %11d" % (
        label, len(tasks), two, lines, edit, multi, words, calls)


def main():
    rows = []
    all_notes = []
    try:
        for setname, tasks in (("H1", H1), ("H2", H2)):
            for task in tasks:
                res, notes = check_task(task)
                rows.append((setname, task[0], res))
                all_notes.extend("[%s] %s" % (task[0], n) for n in notes)
    finally:
        shutil.rmtree(WORK, ignore_errors=True)

    cols = ["initial-fails", "reference-passes", "cheat-caught", "probe-init-fails",
            "alternates", "lint"]
    print("%-4s %-11s %s" % ("set", "name", "  ".join("%-16s" % c for c in cols)))
    green = 0
    for setname, name, res in rows:
        cells = ["%-16s" % ("ok" if res[c] else "FAIL") for c in cols]
        print("%-4s %-11s %s" % (setname, name, "  ".join(cells)))
        green += all(res[c] for c in cols)

    print()
    print("balance (reference edit sizes, files, prompt length)")
    print("%-4s %5s %9s %11s %10s %10s %12s %11s" % (
        "set", "tasks", "two-file", "init-lines", "edit-lines", "edits>=3", "prompt-words", "probe-lines"))
    print(balance_line("H1", H1))
    print(balance_line("H2", H2))

    g_issues = global_issues()
    print()
    for n in all_notes:
        print("NOTE", n)
    for i in g_issues:
        print("GLOBAL", i)
    total = len(rows)
    print("%d/%d tasks green%s" % (green, total, "" if not g_issues else "; global issues above"))
    return 0 if (green == total == 16 and not g_issues) else 1


if __name__ == "__main__":
    sys.exit(main())
