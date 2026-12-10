#!/usr/bin/env bash
# Strands CLI 0.7.0 through the proxy. Use litellm/system: litellm/openai/system sends a model id fm serve rejects.
LITELLM_BASE_URL=http://127.0.0.1:1977/v1 LITELLM_API_KEY=local \
  strands -p --model litellm/system "Read note.txt and tell me what it says"
