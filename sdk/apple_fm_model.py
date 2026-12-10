"""A Strands model provider backed by Apple's Foundation Models SDK for Python (apple-fm-sdk), no server and no proxy.

Strands runs the agent loop and the tools. This class only answers "what happens next" on every turn, with the
on-device model, in up to two constrained steps:

  1. pick the next tool, or "reply", with a one-field JSON schema (guided generation, so the answer is always a valid choice)
  2. for a tool, generate its arguments against that tool's own JSON schema (guided generation again);
     for "reply", generate plain text

The model never writes tool-call JSON freehand. The history is rendered as text into one prompt per turn, so every
turn is a fresh session and the 8,192-token window is the only limit; old tool results are cut to fit.
"""
import asyncio, json, os, re, time, urllib.request, uuid
from typing import Any, AsyncGenerator, Optional

import apple_fm_sdk as fm
from strands.models import Model

KEEP = {"type", "properties", "required", "items", "enum", "description"}


def slim(schema: Any) -> Any:
    """Fallback only: keep the JSON Schema keywords a small model needs, give untyped properties a type."""
    if isinstance(schema, list):
        return [slim(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: (slim(v) if k in ("properties", "items") else v) for k, v in schema.items() if k in KEEP}
    if "properties" in out:
        out["properties"] = {k: slim(v) for k, v in schema["properties"].items()}
        for k, v in out["properties"].items():
            v.setdefault("type", "string")
    if isinstance(out.get("type"), list):
        out["type"] = next((t for t in out["type"] if t != "null"), "string")
    if out.get("type") == "array" and "items" not in out:
        out["items"] = {"type": "string"}
    return out


LABEL = re.compile(r"^\s*\d+\t", re.M)


def unlabel(text: str) -> str:
    """The harness's read tool prefixes every line with its number and a tab. A small model copies them into the file it writes."""
    lines = text.splitlines()
    return "\n".join(LABEL.sub("", l) for l in lines) if lines and sum(bool(LABEL.match(l)) for l in lines) >= len(lines) / 2 else text


def _flat(blocks: list) -> str:
    parts = []
    for b in blocks:
        if "text" in b:
            parts.append(b["text"])
        elif "json" in b:
            parts.append(json.dumps(b["json"]))
    return "\n".join(parts)


class SdkBackend:
    """The on-device model, in process, through apple-fm-sdk."""
    label = "system (on-device, SDK)"

    def __init__(self):
        self.model = fm.SystemLanguageModel()
        self.schema_fallbacks = 0

    async def json(self, instructions, prompt, schema):
        session = fm.LanguageModelSession(instructions=instructions)
        try:
            return json.loads((await session.respond(prompt, json_schema=schema)).to_json())
        except fm.FoundationModelsError:
            self.schema_fallbacks += 1
            session = fm.LanguageModelSession(instructions=instructions)
            return json.loads((await session.respond(prompt, json_schema=slim(schema))).to_json())

    async def text(self, instructions, prompt, max_tokens):
        session = fm.LanguageModelSession(instructions=instructions)
        return str(await session.respond(prompt, options=fm.GenerationOptions(maximum_response_tokens=max_tokens)))


class ServeBackend:
    """Any model behind `fm serve` (Chat Completions): system, or pcc when the server was started from the Terminal app.
    Prompts to pcc leave the Mac for Apple's Private Cloud Compute and count against its daily quota."""

    def __init__(self, base_url="http://127.0.0.1:1986/v1", model="pcc"):
        self.base_url, self.model_name = base_url.rstrip("/"), model
        self.label = f"{model} ({'cloud' if model == 'pcc' else 'on-device'}, fm serve)"
        self.schema_fallbacks = 0

    def _post(self, instructions, prompt, schema, max_tokens):
        body = {"model": self.model_name, "stream": False, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": prompt}]}
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "schema": schema}}
        req = urllib.request.Request(self.base_url + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            if e.code == 429 and os.environ.get("AFM_CALL_LOG"):  # quota: the test rig must not count this trial as a model failure
                open(os.path.join(os.path.dirname(os.environ["AFM_CALL_LOG"]), "quota_hit"), "w").write(f"{self.model_name} quota reached")
            raise

    async def json(self, instructions, prompt, schema):
        try:
            return json.loads(await asyncio.to_thread(self._post, instructions, prompt, schema, 1500))
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            self.schema_fallbacks += 1
            return json.loads(await asyncio.to_thread(self._post, instructions, prompt, slim(schema), 1500))

    async def text(self, instructions, prompt, max_tokens):
        return await asyncio.to_thread(self._post, instructions, prompt, None, max_tokens)


class AppleFMModel(Model):
    def __init__(self, backend=None, budget_chars: int = 11000, tool_result_chars: int = 2500, max_tokens: int = 2000, **_):
        self.config = {"budget_chars": budget_chars, "tool_result_chars": tool_result_chars, "max_tokens": max_tokens}
        self.backend = backend or SdkBackend()
        self.calls = 0

    @property
    def schema_fallbacks(self):  # tool schemas refused as written and rewritten by slim()
        return self.backend.schema_fallbacks

    def update_config(self, **cfg: Any) -> None:
        self.config.update(cfg)

    def get_config(self) -> Any:
        return self.config

    async def structured_output(self, output_model, prompt, system_prompt=None, **kw):
        raise NotImplementedError("not used by the harness")
        yield  # pragma: no cover

    def _render(self, messages: list) -> str:
        cut = self.config["tool_result_chars"]
        lines, names = [], {}
        for m in messages:
            for b in m["content"]:
                if "text" in b:
                    lines.append(("User: " if m["role"] == "user" else "Assistant: ") + b["text"])
                elif "toolUse" in b:
                    u = b["toolUse"]
                    names[u["toolUseId"]] = u["name"]
                    lines.append(f"Assistant called {u['name']} with {json.dumps(u['input'])}")
                elif "toolResult" in b:
                    r = b["toolResult"]
                    text = unlabel(_flat(r["content"]))
                    if len(text) > cut:
                        text = text[:cut] + " ...[cut]"
                    lines.append(f"Result of {names.get(r['toolUseId'], 'tool')} ({r.get('status', 'success')}): {text}")
        text = "\n".join(lines)
        budget = self.config["budget_chars"]
        return text if len(text) <= budget else text[:2000] + "\n...[older turns cut]\n" + text[-(budget - 2000):]

    async def stream(self, messages, tool_specs=None, system_prompt=None, *, tool_choice=None, **kw) -> AsyncGenerator[dict, None]:
        self.calls += 1
        if os.environ.get("AFM_CALL_LOG"):  # lets a test prove the model was really called
            open(os.environ["AFM_CALL_LOG"], "a").write(json.dumps({"t": time.time(), "backend": self.backend.label}) + "\n")
        history = self._render(messages)
        specs = {t["name"]: t for t in (tool_specs or [])}
        instructions = system_prompt or "You are a helpful coding assistant."
        yield {"messageStart": {"role": "assistant"}}

        choice = "reply"
        if specs:
            menu = "\n".join(f"- {n}: {(t.get('description') or '').split('. ')[0][:160]}" for n, t in specs.items())
            pick = await self.backend.json(
                instructions,
                f"{history}\n\nTools you can call:\n{menu}\n\nIf the request is not finished, name the next tool to call. "
                f"If the last result already answers it, choose reply.",
                {"type": "object", "properties": {"next": {"type": "string", "enum": [*specs, "reply"]}}, "required": ["next"]},
            )
            choice = pick.get("next", "reply")

        if choice in specs:
            schema = (specs[choice].get("inputSchema") or {}).get("json") or {"type": "object", "properties": {}}
            args = await self.backend.json(instructions, f"{history}\n\nThe current directory is {os.getcwd()}. File paths must be absolute, so start them with it.\nWhen you write a file, content is the complete new file: keep every line you are not changing.\nGive the arguments for the {choice} tool call that does the next step.", schema)
            uid = "tooluse_" + uuid.uuid4().hex[:12]
            yield {"contentBlockStart": {"start": {"toolUse": {"toolUseId": uid, "name": choice}}}}
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(args)}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            text = await self.backend.text(instructions, f"{history}\n\nAnswer the user now.", self.config["max_tokens"])
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": text}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
        yield {"metadata": {"usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}, "metrics": {"latencyMs": 0}}}
