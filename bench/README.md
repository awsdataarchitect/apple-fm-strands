# Bench

The rig behind the numbers in the post. One fresh folder per trial, one agent process, a hard
time limit, and a verdict from the files the agent leaves behind: edits are judged by running the file, and the read and MCP checks also read the agent's final answer.

Apple lists "Create code" under "Capabilities to avoid" for the on-device model, so these tasks measure how the model does at something Apple says to avoid. The top-level README has the numbers.

## Run everything

```bash
cd bench
FAKE=reference SET=H2 python3 -I harness_suite.py     # self-test: no agent, no model; the oracle must pass the reference
export STRANDS_BIN=/path/to/strands PIVENV_PY=/path/to/venv/bin/python
(cd rust_driver && cargo build --release --locked)     # only for the Rust harness
./run_all.sh cli && ./run_all.sh py && ./run_all.sh rs && ./run_all.sh creative
python3 -I summarize.py > ../results/RESULTS.md
```

`run_all.sh` starts its own copy of `../proxy.py` on :1977, so nothing may listen there, and `fm serve` must be up at `UP_URL` (default `http://127.0.0.1:1976`). It runs the capability checks, the five practice edits and the eight new edits for one harness, skips a suite that already finished, and refuses to reuse one that ran on different code. `SETS="H2"` picks the sets and their order.

`MODEL=pcc ./run_all.sh cli` runs the same suites on Private Cloud Compute, but only the agent's own turns go to `pcc`: the proxy's check and rewrite calls are fixed to `system`. `fm serve` must be started from the Terminal app, prompts leave the Mac, and the daily quota is small: when it runs out, a request with no `stream` field gets HTTP 200 with the error inside the stream, a `stream: false` request gets HTTP 429, and `/health` still says the quota is fine. Trials that get no answer are marked INVALID, but `run_all.sh` still marks the suite done. Check `invalid=` in its score line (or `RESULTS.md`); if it is not 0, delete the suite's folder and its `.out` file and run it again after the quota resets.

## What is in here

| File | What it does |
|---|---|
| `run_all.sh` | Runs the suites for one harness and one model. |
| `harness_suite.py` | The practice (`SET=dev`) and new-edit (`SET=H2`) suites. Writes `meta.json` with the commit, the `proxy.py` hash and the install versions. |
| `capabilities.py` | The seven capability checks, with a stub MCP server (`stub_mcp.py`, 12 tools). |
| `holdout_tasks.py` | The eight new edits, written by a separate AI session that never saw `proxy.py`. |
| `creative_test.py`, `svg_direct_compare.py`, `svg_checklist.py`, `make_sheets.py` | The pelican and sun drawings, the same requests with no agent, the objective checks and the contact sheets. `svg_direct_compare.py` asks `fm serve` on :1976 directly. |
| `summarize.py` | Builds the tables in `../results/RESULTS.md` from `runs/`. |
| `attribution.py` | Sorts each correct edit into the agent's own edit or the proxy's rewrite. |
| `selfcheck.py` | Checks `holdout_tasks.py`: the unedited files fail, the reference solution passes, and a hard-coded answer is caught by the probe. |

Results land in `runs/` (ignored by git). The runs behind the published numbers are in `../results/suites/`.
