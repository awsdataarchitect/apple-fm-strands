# pcc over quota: raw capture

Captured 2026-12-10 00:17:50 UTC, about fifteen minutes after the benchmark's last answered `pcc` request, from the `fm serve` started in the Terminal app
(the one every suite used). No benchmark was running against it at that moment. The request is a chat completion with no `stream` field, and `fm serve` streamed the answer.

## 1. A one-line request to `pcc`

```
curl -sS -H 'Content-Type: application/json' -d '{"model":"pcc","messages":[{"role":"user","content":"Say OK"}],"max_tokens":20}' http://127.0.0.1:1986/v1/chat/completions
```

HTTP status: 200

```
data: {"choices":[{"delta":{"role":"assistant"},"index":0}],"id":"chatcmpl-0313F497-E500-4ED7-8791-4554DF9E27A1","object":"chat.completion.chunk","created":1796861870,"model":"pcc"}

event: error
data: {"error":{"message":"Your quota has been reached. Please try again later.","type":"insufficient_quota","code":"429"}}
```

The error is inside the stream (`event: error`, code 429, type `insufficient_quota`), not in the HTTP status.

## 2. `/health` at the same moment

```
curl -sS http://127.0.0.1:1986/health
{"models":[{"name":"system","available":true},{"name":"pcc","available":true,"quota":{"limit_reached":false,"approaching_limit":false}}],"status":"fm serve is running"}
```

`/health` reported `limit_reached: false` and `approaching_limit: false` while `pcc` refused requests.

## 2b. The same request with `"stream": false`, which is what the proxy sends

Captured about three hours later (2026-12-10, roughly 03:05 UTC), `pcc` still over quota and `/health` still saying `limit_reached: false`.

```
curl -sS -H 'Content-Type: application/json' -d '{"model":"pcc","stream":false,"messages":[{"role":"user","content":"Say OK"}],"max_tokens":20}' http://127.0.0.1:1986/v1/chat/completions
HTTP 429
{"error":{"type":"insufficient_quota","message":"Your quota has been reached. Please try again later.","code":"429"}}
```

A plain HTTP 429. The proxy passes an upstream HTTP error straight back to the harness without logging it, which is why the quota-hit suite shows requests arriving (`[compact]` lines) and no `[model]` lines after the last answered one.

## 3. The on-device model on the same server, at the same moment

HTTP status: 200, with a normal reply (first lines):

```
data: {"object":"chat.completion.chunk","id":"chatcmpl-374C8DAE-74FE-4ACB-8947-9B8760D63F6D","choices":[{"index":0,"delta":{"role":"assistant"}}],"created":1796861870,"model":"system"}

data: {"object":"chat.completion.chunk","id"
```

## What the benchmark saw

The practice-edit suite for the CLI on `pcc` (`bench/runs/_archive-pcc-quota-hit-1/`, not published: 17 trials answered, then every trial got no model reply and was marked INVALID by the rig) stopped being answered at trial 3. Before that the benchmark had 60 answered agent turns in the `pcc` capability suite and 68 in the practice-edit suite, 128 in all (both logs are in this folder's sibling `quota-hit/` and `suites/`), plus three one-trial smoke tests of about four requests each that were not kept: fewer than 150 requests. The proxy's check and rewrite calls are fixed to the on-device model (`proxy.py`, the two `"model": "system"` requests), so only the agent's own turns count against the `pcc` quota.
