"""Transport and limits for the evaluator-owned FreeHand runtime."""
import os
import re
from urllib.parse import urlsplit
from upstream.runtime import providers

class Terminal(RuntimeError):
    """A stop code that is safe to report outside the worker."""

QUOTA_CODE = "subscription_sharing_usage_limit_exceeded"

class LocalResponses(providers.Responses):
    """Use the Kit's scoped credential. The user's login never enters this process."""
    def body(self, agent, plan):
        payload = super().body(agent, plan)
        tools = payload.pop("tools", [])
        if tools:
            payload["input"].insert(0, {"type": "additional_tools", "role": "developer", "tools": tools})
        return payload

def model_config():
    api = os.environ["MODEL_API"]
    name = os.environ["MODEL_NAME"]
    key = os.environ["MODEL_API_KEY"]
    endpoint = os.environ["MODEL_BASE_URL"]
    url = urlsplit(endpoint)
    provider, _, slug = api.partition("/")
    if (not key or not name or slug != name or provider not in ("openai-compatible", "google-cloud")
            or not url.hostname or url.scheme not in ("https", "http") or url.port == 0
            or url.username is not None or url.password is not None or url.query or url.fragment
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]*", name)
            or any(ord(c) < 33 for c in key + endpoint)):
        raise ValueError("Malformed evaluator model configuration")
    effort = os.environ.get("FREEHAND_PLE_REASONING_EFFORT", "low")
    if effort not in ("low", "medium", "high"):
        raise ValueError("Invalid reasoning effort")
    # Model-family protocol selection never changes the task policy or the assigned model.
    responses = provider == "openai-compatible" and name.startswith("gpt-6")
    return dict(provider=providers.RESPONSES if responses else providers.CHAT,
                model=name, api_base=endpoint.rstrip("/"), auth="api_key", api_key_env="MODEL_API_KEY",
                stream=True, parallel_tool_calls=False, mid_turn_steering=False, reasoning_effort=effort,
                unbounded_connection_retries=False, request_max_retries=0, stream_max_retries=0,
                retry_budget_s=0, stream_idle_timeout_ms=45000, max_turns=120,
                max_requests=128, token_soft_limit=5000000, deadline_s=5400,
                ple_competition=True, ple_evidence=True, ple_discovery="both", ple_vision=True,
                ple_progress="protect", status_line=False)

def limited(seconds_left, deadline):
    return deadline if seconds_left is None else min(deadline, max(0, seconds_left - 5))
