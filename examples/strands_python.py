"""Strands Python harness 0.7.0 through the proxy.  pip install strands-harness "strands-agents[litellm]" """
from strands.models.litellm import LiteLLMModel
from strands_harness import create_harness

model = LiteLLMModel(
    model_id="openai/system",
    client_args={"api_base": "http://127.0.0.1:1977/v1", "api_key": "local"},
    params={"max_tokens": 2000},
)
agent = create_harness(model=model, builtin_tools=["read", "write", "edit", "shell"],
                       skills=False, memory=False, session=False)
print(agent("Read note.txt and tell me what it says"))
