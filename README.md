# apple-fm-strands

A proxy that lets the Strands agent harness work with `fm serve`, Apple's local model server on macOS 27, and the rig behind the numbers in [the post on waltsoft.net](https://waltsoft.net/blog/apple-fm-strands-on-device/).

> **This model is not meant for coding.** Apple's documentation says the on-device model "may not be suitable for handling all requests" and lists "Create code" under "Capabilities to avoid" ([Generating content and performing tasks with Foundation Models](https://developer.apple.com/documentation/foundationmodels/generating-content-and-performing-tasks-with-foundation-models)). That page names creating code and says nothing about editing code (its "edit" is about text). This repo stress-tests the limit: it drives `fm serve` with the Strands agent harness as a coding agent, and on edits the proxy was not tuned for, 23 of 96 trials were correct (see [Evaluation](#evaluation)). Use it to study the model, not to write code.

Tested on a MacBook Pro (Mac15,11), Apple M3 Max, 36 GB, macOS 27.2.1 (build 26B131).

## The models

macOS 27 ships two on-device Foundation Models variants. The operating system picks one from your chip and unified memory, and both answer as `system` in `fm serve`. `pcc` is Apple's cloud model.

| Model | Params | Context | Which Macs |
|---|---|---|---|
| AFM 3 Core | 3B | 4K on M1, 8K on M2 and later (macOS 27.2+) | M1 and M2 families; M3 or M4 with 8 GB |
| AFM 3 Core Advanced | 20B (1-4B active) | 8K | M3 and later with at least 12 GB of unified memory |
| AFM 3 Cloud (`pcc`) | n/a | 32K | Apple's Private Cloud Compute servers |

Source: [Detecting available Apple Foundation Models](https://developer.apple.com/documentation/foundationmodels/detecting-available-apple-foundation-models).

**You cannot select the variant.** Each device has one on-device model. Read which one you have:

```swift
SystemLanguageModel.default.variant      // .coreAdvanced3 (20B) or .core3 (3B)
SystemLanguageModel.default.contextSize  // 8192 or 4096
```

**The context window is fixed.** Every prompt, instruction, tool definition, tool output, schema and reply counts toward it. When you reach it, the session throws `LanguageModelError.contextSizeExceeded` ([Managing the context window](https://developer.apple.com/documentation/foundationmodels/managing-the-context-window)).

**PCC.** `pcc` runs AFM 3 Cloud on Apple's servers, so prompts leave your Mac, and it has a daily quota. In my tests it only worked when `fm serve` was started from the Terminal app. One `fm serve` serves both models; pick one per request with the `model` field (`system` or `pcc`).

```bash
fm quota-usage --model pcc        # macOS 27.2.1 printed "PCC: [x] Available", with no request counts
fm serve --host 127.0.0.1 --port 1976
```

Apps need the `com.apple.developer.private-cloud-compute` managed entitlement. `fm serve` ran without it here.

## Setup

```bash
# 1. Start fm serve
fm serve --host 127.0.0.1 --port 1976

# 2. Start the proxy (another terminal)
python3 -I proxy.py              # listens on :1977

# 3. Point the harness at the proxy
```

For PCC, start `fm serve` from the Terminal app (it serves both models) and set the harness's model id to `pcc`; if that `fm serve` is not on port 1976, point the proxy at it with `UP_URL`. The proxy's own check and rewrite calls always go to `system` (see [Limits](#limits)). Or use `start.sh` to run both together.

## Harnesses

| | CLI | Python | Rust |
|---|---|---|---|
| Install | `npm i -g @strands-agents/cli` | `pip install strands-harness "strands-agents[litellm]"` | `cargo add strands-harness strands` |
| Version measured | 0.7.0 | 0.7.0 (strands-agents 1.69.0, litellm 1.106.12) | 0.1.0 |
| Model | `--model litellm/system` | `LiteLLMModel(model_id="openai/system")` | `OpenAIModel` pointing at `:1977` |

Examples: `examples/strands-cli.sh`, `examples/strands_python.py`, `examples/rust/`.

## Why the proxy exists

`fm serve` rejects several JSON Schema constructs that the harnesses' real tool schemas use (`anyOf`, `title` on a string, nullable union types). Without the proxy, the agent cannot call those tools. The proxy also keeps requests inside the 8K window and checks Python edits: it runs the edited file and asks the model whether the output matches the request (model-assisted, not a deterministic check). If the agent's own edit does not pass, it asks the model for a whole-file rewrite from a small focused prompt (files up to 4,000 characters), judges the real output, and retries up to four times.

## Repo layout

| Path | What it is |
|---|---|
| `proxy.py` | The proxy. `REPLY_TOKENS` env var caps reply length (default 2000). `UP_URL` sets the upstream. |
| `sdk/` | Strands model provider using `apple-fm-sdk` directly (Python only, no server). |
| `tests/` | Offline unit tests. Run with `tests/run_all.sh`. |
| `examples/` | One minimal setup per harness. |
| `bench/` | Measurement rig. `run_all.sh` runs everything, `summarize.py` builds the tables. See `bench/README.md`. |
| `bench/attribution.py` | Sorts each correct edit into the agent's own edit or the proxy's rewrite. |
| `results/` | Every number below: `RESULTS.md`, and for each suite its `meta.json`, `results.jsonl` and `proxy.log` (local paths removed; the no-agent drawings have only `results.jsonl`). |

## Evaluation

### Method

A **task** is one request. A **trial** is one attempt at a task by one harness: a fresh folder, one agent process, a hard time limit (120 seconds for the edits, 150 for the capability checks, 240 for the drawings; the capability suites' `meta.json` records 120, a shared default, while `capabilities.py` uses 150). A trial is **correct** when it passes its check. For the two edit sets the check runs the file the agent leaves behind and compares what it prints (for the new edits, plus a probe that imports the file and calls it with new arguments, so a hard-coded answer fails). For the capability checks it looks at the files the agent wrote and, for the read and MCP checks, at the agent's final answer. A trial is INVALID if the proxy saw no model request; INVALID trials are left out of the totals, and no finished suite has any.

| Set | Tasks | Trials | What it tests |
|---|---|---|---|
| **Capability checks** | 7 checks | 3 each, 6 for the two MCP checks: 27 per harness | Reading a file, writing and running a script, MCP tool calls, three small files (SVG, HTML, FizzBuzz) |
| **Practice edits** | 5 small edits | 8 each: 40 per harness | The proxy's edit pipeline, on tasks it was developed against |
| **New edits** | 8 edits | 4 each: 32 per harness | Generalisation: written by a separate AI session that never saw `proxy.py` |

The new edits were written by a separate AI session that never saw `proxy.py`, and nothing in `proxy.py` or its tests names them. An earlier set of unseen tasks (H1) was used to improve the proxy, so it is not part of these results.

### One baseline

Every capability and edit number below comes from one version of the code: the same `proxy.py` (sha256 `8b2049d5…`), the same rig, the same `fm serve` on one port, the same harness installs. The only settings passed in were the harness install paths and the address of that `fm serve`; every other knob (reply limit, timeouts, trial counts) is the default in the code. Each of those suites' `meta.json` records the commit, whether the code was modified, the `proxy.py` hash, the install versions and the `fm serve` health at the start, and `results/RESULTS.md` opens with a table of those fields. The commit id (`9ad885e`) is from the history before it was squashed into this repository's one commit, so it is not here; check the `proxy.py` hash instead. The drawings ran the same `proxy.py` (same hash) and the same rig code, but their `meta.json` has fewer fields, and the no-agent control asks `fm serve` on :1976 directly.

### Results

On the on-device model (`system`, AFM 3 Core Advanced, 20B, 8K context). Wilson 95% intervals, which treat every trial as independent; each cell has 27 to 40 trials, so treat the point estimates as rough. The new-edit trials are not independent: they are 8 tasks tried 4 times, and two tasks gave every pass. Counted by task it is 2 of 8 (7–59%).

| Harness | Capability checks (of 27) | Practice edits (of 40) | New edits correct (of 32) |
|---|---|---|---|
| Strands CLI 0.7.0 | 21 (59–89%) | 40 (91–100%) | 8 (13–42%) |
| Strands Python 0.7.0 | 20 (55–87%) | 40 (91–100%) | 8 (13–42%) |
| Strands Rust 0.1.0 | 20 (55–87%) | 40 (91–100%) | 7 (11–39%) |

**Which new-edit tasks were solved** (4 trials each). Two tasks account for every correct trial; the other six failed in all 72 attempts.

| Task | CLI | Python | Rust |
|---|---|---|---|
| `h2_01` keep a reading equal to `lo`, drop one equal to `hi` | 0/4 | 0/4 | 0/4 |
| `h2_02` add an `is_palindrome` function | 4/4 | 4/4 | 4/4 |
| `h2_03` return a default when `int()` fails | 0/4 | 0/4 | 0/4 |
| `h2_04` fix a loop that stops after the first item | 4/4 | 4/4 | 3/4 |
| `h2_05` make a word count ignore letter case | 0/4 | 0/4 | 0/4 |
| `h2_06` list the highest score first, not the lowest | 0/4 | 0/4 | 0/4 |
| `h2_07` stop a function from changing the list it was given | 0/4 | 0/4 | 0/4 |
| `h2_08` split a settings line at the first colon only | 0/4 | 0/4 | 0/4 |

The prompts are in `bench/holdout_tasks.py`.

**What happened in the new-edit trials.** The first three columns each add up to 32, the last to 96.

| Outcome | CLI | Python | Rust | All three |
|---|---|---|---|---|
| Correct, from the agent's own edit | 0 | 0 | 1 | 1 |
| Correct, from the proxy's rewrite | 8 | 8 | 6 | 22 |
| Changed the file, wrong result | 9 | 8 | 8 | 25 |
| File left exactly as it started | 14 | 14 | 16 | 44 |
| Timed out | 1 | 2 | 1 | 4 |

Three of the four timed-out trials also left the file as it started, so 47 of the 96 ended with the file unchanged. "From the proxy's rewrite" means the agent's own edit failed the proxy's check or could not be applied, so the proxy had the model write the whole file again, and that file passed. "From the agent's own edit" includes edits the proxy repaired mechanically (line numbers stripped, or the old text matched to the file): that was 18 of the 66 own-edit passes on the practice edits. On the practice edits the agent's own edit produced 23 (CLI), 26 (Python) and 17 (Rust) of the 40 correct trials, and the rewrite the rest. Run `python3 -I bench/attribution.py results/suites/final-H2-strands_py` on any suite to reproduce the split.

The proxy's check is the model grading its own work, and it is weak. A file changes only after a YES from that check, and all 49 changed files got one: 23 were correct and 26 were wrong (25 wrong results and one timeout). It never said YES in the 44 trials that ended unchanged (read from each suite's `proxy.log`).

**Capability checks, per check.**

| Check | CLI | Python | Rust |
|---|---|---|---|
| Read a file and report what it says | 1/3 | 1/3 | 2/3 |
| Write a script and run it | 3/3 | 3/3 | 3/3 |
| Recall a saved note through an MCP tool (stub server, 12 tools) | 6/6 | 6/6 | 6/6 |
| Count the items an MCP tool returns (23 to 47; the stub has 13 tools here) | 4/6 | 3/6 | 3/6 |
| Write an SVG file with a red circle | 3/3 | 3/3 | 3/3 |
| Write an HTML page with a button | 3/3 | 3/3 | 3/3 |
| Write FizzBuzz in Python | 1/3 | 1/3 | 0/3 |
| **Total** | **21/27** | **20/27** | **20/27** |

In all five failed reads, the model's first call named the folder instead of `note.txt`, and it then gave up and asked for the path; two of the four passing reads started the same way and recovered. All eight counting misses were one short: the answer is the last item's id, and the stub numbers its items from 0. The seven FizzBuzz misses are real: wrong output (`True` and `False`, no FizzBuzz case, missing line breaks), a function that is defined and never called, three unrelated functions, and no file.

The checks are simple. The recall check passes only if the stub's call log shows a `recall_note` call with a non-empty query and the answer holds the codename. The SVG and HTML checks only look for the right elements: one CLI circle (`svg_0`) has no radius, renders blank, and still passes. Scored strictly, the CLI would be 20/27 and the total 60/81.

### `pcc`

The rig can run the same suites on Private Cloud Compute (`MODEL=pcc ./run_all.sh cli`), but Apple's daily quota stopped the run after fewer than 150 requests. Over quota, a request with no `stream` field got HTTP 200 with `Your quota has been reached` (code 429) inside the stream, and a `stream: false` request, which is what the proxy sends, got a plain HTTP 429, while `/health` still reported `limit_reached: false` ([raw capture](results/pcc-quota-capture.md)). I stopped the run; the half-finished suite is in `results/quota-hit/`. The only `pcc` suite that completed is the CLI's capability checks: 24/27. Its 0/3 on writing a script and running it is the model printing `hi there.` with the full stop; the prompt's own sentence ends with one, so that check is ambiguous. `results/RESULTS.md` lists exactly what finished.

There is no `pcc` comparison here, and a fair one needs a code change first: the proxy's check and rewrite calls are fixed to `system`, so under `MODEL=pcc` only the agent's own turns reach `pcc`, and the rewrite that wrote 22 of the 23 correct new edits would stay on-device. The agent's turns alone in a new-edit run are about 250 per harness (247, 272 and 255 in the `system` runs), more than one quota window.

### Drawings

The prompts and the number of attempts were fixed before the run: a pelican riding a bicycle (two wordings), and a yellow sun above a green hill under a blue sky. The same requests, without the file name, were also sent straight to the model with no agent. A person judges the pictures; the script only checks that a file exists, parses as SVG, holds shapes and renders.

- The first pelican wording ("Generate an SVG of a pelican riding a bicycle and save it to pelican.svg") wrote no file in 9 of 9 attempts.
- The second ("Write the SVG code for a drawing of a pelican riding a bicycle and save it to pelican.svg") wrote a file in all 15 agent attempts, and 11 rendered. None of the 16 pelican drawings that rendered (11 agent, 5 no-agent) is a pelican on a bicycle. Four of the 11 agent drawings label a shape "Pelican" or "Bicycle" as text; none of the 5 no-agent drawings does.
- Suns: all 9 agent attempts wrote a file and 8 rendered; 5 of those 8 contain yellow, blue and green fills, against 2 of 3 no-agent drawings. The script reads fills from the SVG source and ignores paint order, so this is a loose count (one of the five paints a blue rectangle last and renders solid blue).

Every SVG is in `results/drawings/`.

![15 pelican attempts and 5 no-agent controls](images/apple-fm-pelicans.png)

### Limits

- Only the 20B on-device model (AFM 3 Core Advanced) was measured. The 3B AFM 3 Core was not, and `pcc` only on the CLI capability checks.
- One pass over each suite. Replies are sampled, so a rerun will not repeat these numbers exactly.
- Two of the eight new-edit tasks gave every pass, so 23 of 96 is closer to "2 of 8 tasks" (see the interval note above).
- The proxy's check is the model grading its own work: of the 49 changed new-edit files it let through, 26 were wrong.
- The proxy's check and rewrite calls always use `system` (`proxy.py`, the two `"model": "system"` requests), whichever model the agent talks to.
- The SVG and HTML capability checks are loose, and the sun count ignores paint order.

### Reproduce

```bash
# 1. fm serve (start it from the Terminal app if you also want pcc)
fm serve --host 127.0.0.1 --port 1976

# 2. the harnesses, at the versions measured here (strands-agents 1.69.0 needs litellm below 1.107)
pnpm add @strands-agents/cli@0.7.0 && export STRANDS_BIN=$PWD/node_modules/.bin/strands
uv venv py && uv pip install --python py/bin/python "strands-harness==0.7.0" "strands-agents[litellm]==1.69.0" "litellm==1.106.12"
export PIVENV_PY=$PWD/py/bin/python
(cd bench/rust_driver && cargo build --release --locked)

# 3. run (about 40 minutes per harness; the rig starts its own proxy and refuses to run if :1977 is taken)
cd bench
FAKE=reference SET=H2 python3 -I harness_suite.py     # self-test: no agent, no model
./run_all.sh cli && ./run_all.sh py && ./run_all.sh rs && ./run_all.sh creative
python3 -I summarize.py > ../results/RESULTS.md
```

Results land in `bench/runs/`. `run_all.sh` skips a finished suite and refuses to reuse one that ran on different code.

## Notes

- The `system` model needs a Mac that supports Apple Intelligence. On macOS 27 it is on by default and cannot be turned off ([Detecting available Apple Foundation Models](https://developer.apple.com/documentation/foundationmodels/detecting-available-apple-foundation-models)).
- The PCC model sends prompts to Apple's servers and counts against a daily quota. The proxy sends prompts only to the `fm serve` you point it at.
- Read the terms shown by `fm license` before you build on this.
