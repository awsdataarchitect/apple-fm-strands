"""Reproduces today's real rename_var_everywhere failure: the model issued 4 separate `edit`
calls for the same file in one message. Processing each against the stale on-disk original left
some occurrences renamed and some not (a NameError). Proves the fix merges them correctly."""
import importlib.util, json, os, tempfile

spec = importlib.util.spec_from_file_location("proxy", __import__("os").environ.get("PROXY", str(__import__("pathlib").Path(__file__).resolve().parent.parent / "proxy.py")))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
P.log = lambda *a: None
P.judge_edit = lambda request, path, content: (True, "3\n")  # offline: this test is about merging edits, not about the judge

d = tempfile.mkdtemp(prefix="coalesce-test-")
fp = os.path.join(d, "v.py")
open(fp, "w").write("total = 1\ntotal = total + 2\nprint(total)\n")
P._T.request = "Edit v.py: rename the variable total to result everywhere."
P._T.write_arg = "path"
P._T.shell = "shell"

calls = [
    {"function": {"name": "edit", "arguments": json.dumps({"old_str": "total = 1", "new_str": "result = 1", "path": fp})}},
    {"function": {"name": "edit", "arguments": json.dumps({"old_str": "total = total + 2", "new_str": "result = result + 2", "path": fp})}},
    {"function": {"name": "edit", "arguments": json.dumps({"old_str": "print(total)", "new_str": "print(result)", "path": fp})}},
]
msg = {"tool_calls": calls}
P.coalesce_same_file_edits(msg, d)

names = [tc["function"]["name"] for tc in calls]
print("names after coalesce:", names)
assert names[0] == "write", "the group should collapse to one write"
assert all(n == "shell" for n in names[1:]), "the rest should become harmless no-ops"
content = json.loads(calls[0]["function"]["arguments"])["content"]
print("content:\n" + content)
compile(content, fp, "exec")
ns = {}
exec(compile(content, fp, "exec"), ns)
print("ALL PASS")
