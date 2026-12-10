"""Collateral-change audit of the 40-trial Strands CLI run (runs/pre1-dev-strands_cli, edit_quality.py): in all 8
'change greeting' trials the focused rewrite also renamed the function greet -> goodbye, which nobody asked for
(output right, edit too big). The rewrite prompt now tells the model to change only what the request asks for.
Offline test: the request the proxy sends to the model for a rewrite carries that instruction."""
import importlib.util, io, json, urllib.request

spec = importlib.util.spec_from_file_location("proxy", __import__("os").environ.get("PROXY", str(__import__("pathlib").Path(__file__).resolve().parent.parent / "proxy.py")))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

sent = []


class FakeResponse(io.BytesIO):
    pass


def fake_urlopen(req, timeout=None):
    sent.append(json.loads(req.data))
    return FakeResponse(json.dumps({"choices": [{"message": {"content": "```python\nx = 1\n```"}}]}).encode())


urllib.request.urlopen = fake_urlopen
code, raw = P._ask_rewrite("greet.py", "def greet(name):\n    return 'hello ' + name\n", "Say goodbye instead of hello.", [])
user = sent[0]["messages"][1]["content"]
assert "Change only what the request asks for" in user, user
assert "names, blank lines and comments" in user, user
assert "Return the complete updated greet.py" in user, user
assert code == "x = 1\n", code
print("ALL PASS")
