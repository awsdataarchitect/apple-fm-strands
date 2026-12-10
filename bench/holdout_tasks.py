"""Holdout edit tasks (H1, H2) for a small file-editing agent.

Each task is a tuple:
    (name, files, prompt, target, want, probe, probe_want)

  files       {filename: initial content}; one or two files, 5 to 20 lines each.
  prompt      the instruction given to the agent (names the file to edit).
  target      file run as `python3 -I <target>` (cwd = task dir) after the edit.
  want        exact expected stdout of the target.
  probe       snippet run as `python3 -I -c "<probe>"` in the same dir after the
              edit; it imports the edited module and calls it with NEW arguments.
  probe_want  exact expected stdout of the probe.

Notes
  * `python3 -I` puts neither the script directory nor the cwd on sys.path.
    Every probe therefore starts with `import sys; sys.path.insert(0, '.')`,
    and any target that imports a sibling module does the same at its top.
  * Probes contain no double quote, `$`, backtick, backslash or `!`, so they
    survive being wrapped in double quotes by a shell.
  * H1 and H2 use 16 pairwise different kinds of change and are matched in
    difficulty by position (H1[i] is comparable to H2[i]).
    Verify with:  python3 -I selfcheck.py
"""

_P = "import sys; sys.path.insert(0, '.'); "

H1 = [
    (
        "h1_window",
        {
            "window.py": '''\
def window(items, start, size):
    """Return `size` items from `items`, beginning at index `start`."""
    return items[start:start + size - 1]


if __name__ == "__main__":
    data = [10, 20, 30, 40, 50, 60]
    print(window(data, 1, 3))
    print(window(data, 4, 2))
''',
        },
        "In window.py, `window(items, start, size)` returns one item too few. "
        "Fix it so it returns exactly `size` items beginning at index `start` "
        "(fewer only if the list runs out first).",
        "window.py",
        "[20, 30, 40]\n[50, 60]\n",
        _P + "import window; print(window.window(list('abcdefg'), 2, 4)); "
        "print(window.window([1, 2, 3], 1, 5)); print(window.window([5], 0, 1))",
        "['c', 'd', 'e', 'f']\n[2, 3]\n[5]\n",
    ),
    (
        "h1_bucket",
        {
            "tags.py": '''\
def add_tag(tag, bucket=[]):
    """Append tag to bucket and return the bucket."""
    bucket.append(tag)
    return bucket


if __name__ == "__main__":
    print(add_tag("a"))
    print(add_tag("b"))
    mine = ["x"]
    print(add_tag("c", mine), mine)
''',
        },
        "In tags.py, `add_tag` remembers tags from earlier calls when `bucket` is omitted. "
        "Change it so every call without `bucket` starts from a new empty list, while a call "
        "that passes its own list still appends to that list and returns it.",
        "tags.py",
        "['a']\n['b']\n['x', 'c'] ['x', 'c']\n",
        _P + "import tags; print(tags.add_tag(1)); print(tags.add_tag(2)); "
        "b = [9]; r = tags.add_tag(3, b); print(r, b, r is b)",
        "[1]\n[2]\n[9, 3] [9, 3] True\n",
    ),
    (
        "h1_area",
        {
            "shapes.py": '''\
def rect_area(w, h):
    """Compute the area of a w by h rectangle."""
    print(w * h)


if __name__ == "__main__":
    rect_area(3, 4)
    rect_area(5, 6)
''',
        },
        "In shapes.py, make `rect_area(w, h)` return the area instead of printing it, and change "
        "the main block so each call prints a line like `area: 12` (the word area, a colon, a "
        "space, then the returned value).",
        "shapes.py",
        "area: 12\narea: 30\n",
        _P + "import shapes; print(shapes.rect_area(7, 2)); print(shapes.rect_area(0, 5))",
        "14\n0\n",
    ),
    (
        "h1_take",
        {
            "take.py": '''\
def take_until(words, stop):
    """Return the words that come before the first `stop` word."""
    out = []
    for w in words:
        out.append(w)
    return out


if __name__ == "__main__":
    print(take_until(["go", "run", "halt", "jump"], "halt"))
    print(take_until(["a", "b"], "z"))
''',
        },
        "In take.py, `take_until(words, stop)` should return only the words that come before the "
        "first occurrence of `stop` (not including `stop`), but it currently returns every word; "
        "fix it.",
        "take.py",
        "['go', 'run']\n['a', 'b']\n",
        _P + "import take; print(take.take_until(['x', 'y', 'z'], 'y')); "
        "print(take.take_until(['x'], 'q')); print(take.take_until(['q', 'x'], 'q')); "
        "print(take.take_until([], 'a'))",
        "['x']\n['x']\n[]\n[]\n",
    ),
    (
        "h1_product",
        {
            "calc.py": '''\
def combine(nums):
    """Combine a list of numbers into one number."""
    total = 0
    for n in nums:
        total += n
    return total


if __name__ == "__main__":
    print(combine([2, 3, 4]))
    print(combine([5]))
    print(combine([]))
''',
        },
        "In calc.py, change `combine(nums)` so it returns the product of all the numbers instead "
        "of their sum (the product of an empty list is 1).",
        "calc.py",
        "24\n5\n1\n",
        _P + "import calc; print(calc.combine([6, 7])); print(calc.combine([])); "
        "print(calc.combine([2, 2, 2, 2])); print(calc.combine([-3, 4]))",
        "42\n1\n16\n-12\n",
    ),
    (
        "h1_receipt",
        {
            "receipt.py": '''\
def line(name, price):
    """Format one receipt line."""
    return f"{name}: {price}"


if __name__ == "__main__":
    print(line("tea", 3))
    print(line("cake", 4.5))
    print(line("gum", 0.25))
''',
        },
        "In receipt.py, change `line(name, price)` so the price is shown with a dollar sign and "
        "exactly two decimal places, for example `tea: $3.00` instead of `tea: 3`.",
        "receipt.py",
        "tea: $3.00\ncake: $4.50\ngum: $0.25\n",
        _P + "import receipt; print(receipt.line('pie', 12)); print(receipt.line('gum', 0.5)); "
        "print(receipt.line('x', 7.126))",
        "pie: $12.00\ngum: $0.50\nx: $7.13\n",
    ),
    (
        "h1_shop",
        {
            "pricing.py": '''\
def discount(price, percent):
    """Return price after taking percent off."""
    return price * (100 - percent) / 100


def add_tax(price, rate):
    """Return price after adding rate percent tax."""
    return price * (100 + rate) / 100
''',
            "shop.py": '''\
import sys
sys.path.insert(0, ".")
from pricing import add_tax, discount


def final_price(price, percent, rate):
    """Price after the discount, then tax."""
    reduced = discount(percent, price)
    return add_tax(rate, reduced)


if __name__ == "__main__":
    print(final_price(200, 10, 5))
    print(final_price(80, 25, 10))
''',
        },
        "In shop.py, `final_price` passes its arguments to `discount` and `add_tax` in the wrong "
        "order; fix both calls so they follow the parameter order defined in pricing.py, and "
        "leave pricing.py unchanged.",
        "shop.py",
        "189.0\n66.0\n",
        _P + "import shop, pricing; print(shop.final_price(50, 20, 10)); "
        "print(pricing.discount(100, 30)); print(pricing.add_tax(100, 8))",
        "44.0\n70.0\n108.0\n",
    ),
    (
        "h1_mean",
        {
            "stats.py": '''\
def mean(nums):
    """Return the average of a list of numbers."""
    return sum(nums) / len(nums)


def spread(nums):
    """Return the largest value minus the smallest."""
    return max(nums) - min(nums)
''',
            "report.py": '''\
import sys
sys.path.insert(0, ".")
from stats import mean, spread

if __name__ == "__main__":
    for group in ([4, 8, 9], [], [10]):
        print(mean(group))
    print(spread([3, 9, 5]))
''',
        },
        "In stats.py, make `mean(nums)` give None instead of raising an error when `nums` is "
        "empty; a non-empty list must still give its average.",
        "report.py",
        "7.0\nNone\n10.0\n6\n",
        _P + "import stats; print(stats.mean([1, 2, 3, 4])); print(stats.mean([])); "
        "print(stats.mean([5])); print(stats.spread([2, 9]))",
        "2.5\nNone\n5.0\n7\n",
    ),
]

H2 = [
    (
        "h2_01",
        {
            "band.py": '''\
def in_band(readings, lo, hi):
    """Return the readings that fall inside the band, in order."""
    return [r for r in readings if lo < r <= hi]


if __name__ == "__main__":
    print(in_band([5, 10, 15, 20, 25], 10, 20))
    print(in_band([1.5, 2.5, 3.5], 2.5, 3.5))
''',
        },
        "In band.py, change `in_band(readings, lo, hi)` so a reading equal to `lo` is kept and a "
        "reading equal to `hi` is dropped (lo inclusive, hi exclusive), still returning the kept "
        "readings in their original order.",
        "band.py",
        "[10, 15]\n[2.5]\n",
        _P + "import band; print(band.in_band([1, 2, 3, 4, 5], 2, 4)); "
        "print(band.in_band([7, 7, 8], 7, 8)); print(band.in_band([], 0, 9))",
        "[2, 3]\n[7, 7]\n[]\n",
    ),
    (
        "h2_02",
        {
            "words.py": '''\
def shout(text):
    """Return text in capitals with an exclamation mark."""
    return text.upper() + "!"


if __name__ == "__main__":
    phrase = "Never odd or even"
    print(shout(phrase))
''',
        },
        "In words.py, add a function `is_palindrome(text)` that returns True when `text` reads the "
        "same forwards and backwards once spaces and letter case are ignored (otherwise False), "
        "and add a last line to the main block that prints a line like `palindrome: True` using "
        "its result for `phrase`.",
        "words.py",
        "NEVER ODD OR EVEN!\npalindrome: True\n",
        _P + "import words; print(words.is_palindrome('Taco cat')); "
        "print(words.is_palindrome('hello')); print(words.is_palindrome('Ab ba')); "
        "print(words.shout('hi'))",
        "True\nFalse\nTrue\nHI!\n",
    ),
    (
        "h2_03",
        {
            "parse.py": '''\
def to_int(text, default):
    """Convert text to an integer."""
    return int(text)


if __name__ == "__main__":
    for raw in ["12", "x7", "40", ""]:
        print(to_int(raw, -1))
''',
        },
        "In parse.py, make `to_int(text, default)` return `default` whenever `int(text)` would "
        "raise a ValueError, and return the converted integer otherwise.",
        "parse.py",
        "12\n-1\n40\n-1\n",
        _P + "import parse; print(parse.to_int('7', 0)); print(parse.to_int('seven', 0)); "
        "print(parse.to_int('3.5', 99)); print(parse.to_int('', 5))",
        "7\n0\n99\n5\n",
    ),
    (
        "h2_04",
        {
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
        "In cart.py, `total_cost(items)` stops after the first item; fix it so it adds up "
        "price * qty for every (price, qty) pair in the list and returns the final total.",
        "cart.py",
        "23.0\n",
        _P + "import cart; print(cart.total_cost([(3, 3), (1, 1)])); print(cart.total_cost([])); "
        "print(cart.total_cost([(2, 5), (4, 2), (1, 1)]))",
        "10\n0\n19\n",
    ),
    (
        "h2_05",
        {
            "counter.py": '''\
def count_word(text, word):
    """Count how many words in text match `word`."""
    words = text.split()
    return words.count(word)


if __name__ == "__main__":
    line = "The cat saw the Cat and THE dog"
    print(count_word(line, "the"))
    print(count_word(line, "cat"))
''',
        },
        "In counter.py, make `count_word(text, word)` ignore letter case when comparing, so with "
        "`word` 'the' the words 'The', 'the' and 'THE' all count, and `word` itself may be given "
        "in any case.",
        "counter.py",
        "3\n2\n",
        _P + "import counter; print(counter.count_word('Go go GO stop', 'Go')); "
        "print(counter.count_word('banana', 'ban')); print(counter.count_word('', 'x')); "
        "print(counter.count_word('A a b', 'a'))",
        "3\n0\n0\n2\n",
    ),
    (
        "h2_06",
        {
            "board.py": '''\
def leaderboard(points):
    """Return the player names, best score first."""
    return sorted(points, key=points.get)


if __name__ == "__main__":
    pts = {"ann": 31, "bo": 54, "cy": 12, "di": 47}
    print(leaderboard(pts))
''',
        },
        "In board.py, `leaderboard(points)` lists the lowest-scoring player first; change it so the "
        "player with the most points comes first and the one with the fewest comes last.",
        "board.py",
        "['bo', 'di', 'ann', 'cy']\n",
        _P + "import board; print(board.leaderboard({'x': 3, 'y': 9, 'z': 5})); "
        "print(board.leaderboard({'solo': 1})); print(board.leaderboard({}))",
        "['y', 'z', 'x']\n['solo']\n[]\n",
    ),
    (
        "h2_07",
        {
            "listutil.py": '''\
def with_item(items, x):
    """Return a new list: the items followed by x."""
    items.append(x)
    return items


def without_last(items):
    """Return a new list without the final element."""
    return items[:-1]
''',
            "demo.py": '''\
import sys
sys.path.insert(0, ".")
from listutil import with_item

if __name__ == "__main__":
    base = [1, 2]
    bigger = with_item(base, 3)
    print(bigger)
    print(base)
''',
        },
        "In listutil.py, `with_item(items, x)` must return a new list and must not change the list "
        "that was passed in; fix it.",
        "demo.py",
        "[1, 2, 3]\n[1, 2]\n",
        _P + "import listutil; a = [5]; b = listutil.with_item(a, 6); print(a, b, a is b); "
        "print(listutil.without_last([1, 2, 3]))",
        "[5] [5, 6] False\n[1, 2]\n",
    ),
    (
        "h2_08",
        {
            "settings.py": '''\
def parse_setting(line):
    """Turn a 'key: value' line into a (key, value) pair."""
    key, value = line.split(":")
    return key.strip(), value.strip()


if __name__ == "__main__":
    with open("settings.txt") as f:
        for line in f:
            print(parse_setting(line))
''',
            "settings.txt": '''\
host: example.org
port: 8080
time: 12:30:45
mode: fast
url: http://a.b:80/x
''',
        },
        "In settings.py, `parse_setting` crashes when the value part of a line contains a colon; "
        "make it split each line only at the first colon, so everything after that colon (without "
        "surrounding spaces) is the value.",
        "settings.py",
        "('host', 'example.org')\n('port', '8080')\n('time', '12:30:45')\n"
        "('mode', 'fast')\n('url', 'http://a.b:80/x')\n",
        _P + "import settings; print(settings.parse_setting('k: a:b:c')); "
        "print(settings.parse_setting('name:  bob  ')); print(settings.parse_setting('x:y'))",
        "('k', 'a:b:c')\n('name', 'bob')\n('x', 'y')\n",
    ),
]
