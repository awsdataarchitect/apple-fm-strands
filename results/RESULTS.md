# Results

Generated from `bench/runs/` by `bench/summarize.py`. Edits are judged by running the file the agent left. The capability checks
look at the files it wrote and, for the read and MCP checks, at its final answer. A trial in which the proxy saw no model request
is INVALID and left out.

## Baseline

One table row per suite. Every column except the suite name, the model and the harness install should be identical down the table. The drawings (`final-creative`) are not in it: they ran the same `proxy.py`, but their `meta.json` has fewer fields and the no-agent control asks `fm serve` directly. The `repo commit` ids come from the history before it was squashed into one commit, so they are not in this repository; check the `proxy.py` column instead.

| run | model | repo commit | tree | proxy.py sha256 | fm serve | harness install |
|---|---|---|---|---|---|---|
| final-caps-strands_cli | system | 9ad885eeda3c | clean | 8b2049d5 | http://127.0.0.1:1986 | 0.7.0 |
| final-dev-strands_cli | system | 9ad885eeda3c | clean | 8b2049d5 | http://127.0.0.1:1986 | 0.7.0 |
| final-H2-strands_cli | system | 9ad885eeda3c | clean | 8b2049d5 | http://127.0.0.1:1986 | 0.7.0 |
| final-caps-strands_py | system | 9ad885eeda3c | clean | 8b2049d5 | http://127.0.0.1:1986 | {'strands-harness': '0.7.0', 'strands-agents': '1.69.0', 'litellm': '1.106.12'} |
| final-dev-strands_py | system | 9ad885eeda3c | clean | 8b2049d5 | http://127.0.0.1:1986 | {'strands-harness': '0.7.0', 'strands-agents': '1.69.0', 'litellm': '1.106.12'} |
| final-H2-strands_py | system | 9ad885eeda3c | clean | 8b2049d5 | http://127.0.0.1:1986 | {'strands-harness': '0.7.0', 'strands-agents': '1.69.0', 'litellm': '1.106.12'} |
| final-caps-strands_rs | system | 9ad885eeda3c | clean | 8b2049d5 | http://127.0.0.1:1986 | 3838e4b0 |
| final-dev-strands_rs | system | 9ad885eeda3c | clean | 8b2049d5 | http://127.0.0.1:1986 | 3838e4b0 |
| final-H2-strands_rs | system | 9ad885eeda3c | clean | 8b2049d5 | http://127.0.0.1:1986 | 3838e4b0 |
| final-pcc-caps-strands_cli | pcc | 9ad885eeda3c | clean | 8b2049d5 | http://127.0.0.1:1986 | 0.7.0 |
| final-pcc-dev-strands_cli | not run |  |  |  |  |  |
| final-pcc-H2-strands_cli | not run |  |  |  |  |  |
| final-pcc-caps-strands_py | not run |  |  |  |  |  |
| final-pcc-dev-strands_py | not run |  |  |  |  |  |
| final-pcc-H2-strands_py | not run |  |  |  |  |  |
| final-pcc-caps-strands_rs | not run |  |  |  |  |  |
| final-pcc-dev-strands_rs | not run |  |  |  |  |  |
| final-pcc-H2-strands_rs | not run |  |  |  |  |  |

Distinct (commit, tree, proxy, fm serve) combinations across the runs: **1**

## Headline

Trials per cell: capability checks 27, practice edits 40, new edits 32 (8 tasks x 4). `own edit` and `proxy rewrite` split the correct new edits by who wrote the file that passed.

| row | capability checks | practice edits | new edits correct | own edit | proxy rewrite |
|---|---|---|---|---|---|
| CLI 0.7.0, `system` | 21/27 | 40/40 | **8/32** (13% to 42%) | 0 | 8 |
| Python 0.7.0, `system` | 20/27 | 40/40 | **8/32** (13% to 42%) | 0 | 8 |
| Rust 0.1.0, `system` | 20/27 | 40/40 | **7/32** (11% to 39%) | 1 | 6 |
| CLI 0.7.0, `pcc` | 24/27 | not run | not run | - | - |
| Python 0.7.0, `pcc` | not run | not run | not run | - | - |
| Rust 0.1.0, `pcc` | not run | not run | not run | - | - |

### Why the new edits that were not correct failed

| row | correct | changed, wrong result | left a broken file | file left unchanged | timed out (120 s) | invalid |
|---|---|---|---|---|---|---|
| CLI 0.7.0, `system` | 8 | 9 | 0 | 14 | 1 | 0 |
| Python 0.7.0, `system` | 8 | 8 | 0 | 14 | 2 | 0 |
| Rust 0.1.0, `system` | 7 | 8 | 0 | 16 | 1 | 0 |
| CLI 0.7.0, `pcc` | not run | not run | not run | not run | not run | not run |
| Python 0.7.0, `pcc` | not run | not run | not run | not run | not run | not run |
| Rust 0.1.0, `pcc` | not run | not run | not run | not run | not run | not run |

## Capability checks

3 trials per check, 6 for the two MCP checks.

| task | CLI 0.7.0 `system` | Python 0.7.0 `system` | Rust 0.1.0 `system` | CLI 0.7.0 `pcc` | Python 0.7.0 `pcc` | Rust 0.1.0 `pcc` |
|---|---|---|---|---|---|---|
| read | 1/3 | 1/3 | 2/3 | 3/3 | not run | not run |
| write+shell | 3/3 | 3/3 | 3/3 | 0/3 | not run | not run |
| mcp recall (12 tools, stub) | 6/6 | 6/6 | 6/6 | 6/6 | not run | not run |
| mcp count (stub, 23 to 47 items) | 4/6 | 3/6 | 3/6 | 6/6 | not run | not run |
| svg circle | 3/3 | 3/3 | 3/3 | 3/3 | not run | not run |
| html button | 3/3 | 3/3 | 3/3 | 3/3 | not run | not run |
| fizzbuzz | 1/3 | 1/3 | 0/3 | 3/3 | not run | not run |
| **all** | **21/27** (59% to 89%) | **20/27** (55% to 87%) | **20/27** (55% to 87%) | **24/27** (72% to 96%) | not run | not run |
| median seconds | 7 | 10 | 7 | 4 | - | - |

Other outcomes: CLI 0.7.0 `system`: FAIL 6; Python 0.7.0 `system`: FAIL 7; Rust 0.1.0 `system`: FAIL 7; CLI 0.7.0 `pcc`: FAIL 3; Python 0.7.0 `pcc`: none; Rust 0.1.0 `pcc`: none

## Practice edits (5 tasks, 8 trials each)

The five tasks the proxy was built against.

| task | CLI 0.7.0 `system` | Python 0.7.0 `system` | Rust 0.1.0 `system` | CLI 0.7.0 `pcc` | Python 0.7.0 `pcc` | Rust 0.1.0 `pcc` |
|---|---|---|---|---|---|---|
| count 1-3 to 1-5 | 8/8 | 8/8 | 8/8 | not run | not run | not run |
| change greeting | 8/8 | 8/8 | 8/8 | not run | not run | not run |
| fix bug | 8/8 | 8/8 | 8/8 | not run | not run | not run |
| add line | 8/8 | 8/8 | 8/8 | not run | not run | not run |
| rename var everywhere | 8/8 | 8/8 | 8/8 | not run | not run | not run |
| **all** | **40/40** (91% to 100%) | **40/40** (91% to 100%) | **40/40** (91% to 100%) | not run | not run | not run |
| median seconds | 13.0 | 14.5 | 11.0 | - | - | - |

Other outcomes: CLI 0.7.0 `system`: none; Python 0.7.0 `system`: none; Rust 0.1.0 `system`: none; CLI 0.7.0 `pcc`: none; Python 0.7.0 `pcc`: none; Rust 0.1.0 `pcc`: none

## New edits (8 tasks, 4 trials each)

Eight tasks written by a separate AI session that never saw `proxy.py`.

| task | CLI 0.7.0 `system` | Python 0.7.0 `system` | Rust 0.1.0 `system` | CLI 0.7.0 `pcc` | Python 0.7.0 `pcc` | Rust 0.1.0 `pcc` |
|---|---|---|---|---|---|---|
| h2_01 | 0/4 | 0/4 | 0/4 | not run | not run | not run |
| h2_02 | 4/4 | 4/4 | 4/4 | not run | not run | not run |
| h2_03 | 0/4 | 0/4 | 0/4 | not run | not run | not run |
| h2_04 | 4/4 | 4/4 | 3/4 | not run | not run | not run |
| h2_05 | 0/4 | 0/4 | 0/4 | not run | not run | not run |
| h2_06 | 0/4 | 0/4 | 0/4 | not run | not run | not run |
| h2_07 | 0/4 | 0/4 | 0/4 | not run | not run | not run |
| h2_08 | 0/4 | 0/4 | 0/4 | not run | not run | not run |
| **all** | **8/32** (13% to 42%) | **8/32** (13% to 42%) | **7/32** (11% to 39%) | not run | not run | not run |
| median seconds | 52.0 | 34.0 | 65.5 | - | - | - |

Other outcomes: CLI 0.7.0 `system`: UNCHANGED 14, WRONG_OUTPUT 9, TIMEOUT 1; Python 0.7.0 `system`: UNCHANGED 14, WRONG_OUTPUT 8, TIMEOUT 2; Rust 0.1.0 `system`: UNCHANGED 16, WRONG_OUTPUT 8, TIMEOUT 1; CLI 0.7.0 `pcc`: none; Python 0.7.0 `pcc`: none; Rust 0.1.0 `pcc`: none

## Drawings

| prompt | run by | attempts | refused | file written | valid SVG | renders |
|---|---|---|---|---|---|---|
| pelican_benchmark | CLI 0.7.0 | 3 | 3 | 0 | 0 | 0 |
| pelican_benchmark | Python 0.7.0 | 3 | 3 | 0 | 0 | 0 |
| pelican_benchmark | Rust 0.1.0 | 3 | 3 | 0 | 0 | 0 |
| pelican_code | CLI 0.7.0 | 5 | 0 | 5 | 5 | 4 |
| pelican_code | Python 0.7.0 | 5 | 0 | 5 | 5 | 4 |
| pelican_code | Rust 0.1.0 | 5 | 0 | 5 | 5 | 3 |
| pelican_code | model alone | 5 | 0 | 5 | 5 | 5 |
| sun_code | CLI 0.7.0 | 3 | 0 | 3 | 3 | 3 |
| sun_code | Python 0.7.0 | 3 | 0 | 3 | 3 | 2 |
| sun_code | Rust 0.1.0 | 3 | 0 | 3 | 3 | 3 |
| sun_code | model alone | 3 | 0 | 3 | 3 | 3 |

Objective checks on the drawings (read from the SVG source):

| prompt | drawings | check |
|---|---|---|
| pelican_code | 16 | 4 write the word as text, 16 have two or more circles |
| sun_code | 11 | 7 with a yellow disc, blue and green |

