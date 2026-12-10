"""Reproduces the one OpenCode slip: the model called edit_lines endLine=4 on a 2-line file.
Old code hard-rejected (fatal) and the model gave up. New code clamps endLine to the file end
and replaces the whole file, which is what the model meant."""
import importlib.util, os, tempfile

spec = importlib.util.spec_from_file_location("proxy", __import__("os").environ.get("PROXY", str(__import__("pathlib").Path(__file__).resolve().parent.parent / "proxy.py")))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

d = tempfile.mkdtemp(prefix="clamp-test-")
fp = os.path.join(d, "hello.py")
open(fp, "w").write("for i in range(1, 4):\n    print(i)\n")

# the exact call logged in the failing trial: endLine=4 on a 2-line file
path, content, retry, fatal = P.translate_edit_lines(
    {"filePath": fp, "startLine": 1, "endLine": 4, "newText": "for i in range(1, 5):\n    print(i)"}, d)
print("retry:", retry, "| fatal:", fatal)
assert fatal is None, f"over-long endLine must not be fatal anymore: {fatal}"
assert retry is None, f"should apply, not retry: {retry}"
assert content == "for i in range(1, 5):\n    print(i)\n", f"whole file replaced: {content!r}"
compile(content, fp, "exec")

# a genuine startLine overshoot is STILL fatal (unchanged behaviour)
_, c2, _, fatal2 = P.translate_edit_lines({"filePath": fp, "startLine": 9, "endLine": 9, "newText": "x"}, d)
assert fatal2 is not None and c2 is None, "startLine past n+1 must stay fatal"
print("ALL PASS")
