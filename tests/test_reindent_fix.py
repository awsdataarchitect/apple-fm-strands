"""Reproduces the real change_greeting failure logged today (the model's newText was a
whole mixed-level block with no indentation at all) and proves the fix handles it, without
touching the suite's pass/fail counting."""
import importlib.util, os, tempfile

spec = importlib.util.spec_from_file_location("proxy", __import__("os").environ.get("PROXY", str(__import__("pathlib").Path(__file__).resolve().parent.parent / "proxy.py")))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

d = tempfile.mkdtemp(prefix="reindent-test-")
fp = os.path.join(d, "greet.py")
open(fp, "w").write("def greet(name):\n    return 'hello ' + name\n\nprint(greet('bob'))\n")

# the exact newText the model sent (logged try=0 of change_greeting_0), unindented throughout
path, content, retry, fatal = P.translate_edit_lines(
    {"filePath": fp, "startLine": 1, "endLine": 4,
     "newText": "def greet(name):\nreturn 'goodbye ' + name\nprint(greet('bob'))"}, d)

print("retry:", retry)
print("fatal:", fatal)
print("content:\n" + (content or "<none>"))
assert fatal is None, "should not be fatal"
assert retry is None, f"should not need a retry/resample: {retry}"
compile(content, fp, "exec")  # must be valid Python
ns = {}
exec(compile(content, fp, "exec"), ns)
print("ALL PASS -- compiles and runs")
