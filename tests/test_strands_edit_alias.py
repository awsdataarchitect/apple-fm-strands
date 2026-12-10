"""Reproduces the real bug logged in today's Strands suite run: the model's edit used Strands'
own argument names (path/old_str/new_str) with line-number labels copied in, and repair_call
never touched them because it only recognised OpenCode's filePath/oldString/newString."""
import importlib.util, json, os, tempfile

spec = importlib.util.spec_from_file_location("proxy", __import__("os").environ.get("PROXY", str(__import__("pathlib").Path(__file__).resolve().parent.parent / "proxy.py")))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

d = tempfile.mkdtemp(prefix="strands-alias-test-")
fp = os.path.join(d, "hello.py")
open(fp, "w").write("for i in range(1, 4):\n    print(i)\n")

args = json.dumps({"path": fp, "old_str": "     1\tfor i in range(1, 4):\n     2\t    print(i)",
                   "new_str": "     1\tfor i in range(1, 5):\n     2\t    print(i)"})
out = json.loads(P.with_filepath_alias(P.repair_call, "edit", args, d))
print(out)
assert "old_str" in out and "path" in out, "must return Strands' own argument names"
assert "1\t" not in out["old_str"] and "1\t" not in out["new_str"], "line-number labels must be stripped"
assert out["old_str"] == "for i in range(1, 4):\n    print(i)", "must match the real file text exactly"
print("ALL PASS")
