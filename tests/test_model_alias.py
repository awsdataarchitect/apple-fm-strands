"""Strands CLI 0.6.0 sends the model id 'openai/system' verbatim; fm serve only knows 'system' and
answered 400 "Unknown model 'openai/system'" (reproduced live with `strands -p --model litellm/openai/system`).
The proxy now strips LiteLLM provider prefixes. Offline test of the helper."""
import importlib.util

spec = importlib.util.spec_from_file_location("proxy", __import__("os").environ.get("PROXY", str(__import__("pathlib").Path(__file__).resolve().parent.parent / "proxy.py")))
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

cases = {
    "openai/system": "system",
    "litellm/openai/system": "system",
    "system": "system",
    "pcc": "pcc",
    "openai/pcc": "pcc",
    "acme/other": "acme/other",   # unknown providers are left alone
    "": "",
    None: None,
}
fails = []
for given, want in cases.items():
    got = P.normalize_model(given)
    ok = got == want
    print(("PASS " if ok else "FAIL ") + f"{given!r} -> {got!r}")
    if not ok:
        fails.append(given)
assert not fails, fails
print("ALL PASS")
