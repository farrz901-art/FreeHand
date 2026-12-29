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
        from economy import wire_images
        payload["input"],self.image_savings=wire_images(payload["input"])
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
    if provider == "openai-compatible" and name == "gpt-6.3-astra":
        if effort != "xhigh":
            raise ValueError("This Astra Solver profile requires xhigh")
    elif not (provider == "google-cloud" and effort == "xhigh") and effort not in ("low", "medium", "high"):
        raise ValueError("Invalid reasoning effort")
    # Model-family protocol selection never changes the task policy or the assigned model.
    responses = provider == "openai-compatible" and name.startswith("gpt-6")
    sponsor = provider == "google-cloud"
    if sponsor and name != "gemini-4-neon":
        raise ValueError("This candidate targets the declared Neon gateway")
    # Neon follows the gateway's default. Do not translate a local High knob.
    return dict(ple_profile="sponsor" if sponsor else "local", provider=providers.RESPONSES if responses else providers.CHAT,
                model=name, api_base=endpoint.rstrip("/"), auth="api_key", api_key_env="MODEL_API_KEY",
                stream=True, parallel_tool_calls=False, mid_turn_steering=False, reasoning_effort=None if sponsor else effort,
                unbounded_connection_retries=False, request_max_retries=0, stream_max_retries=0,
                retry_budget_s=0, stream_idle_timeout_ms=420000 if sponsor or (responses and effort=="xhigh") else (150000 if responses else 45000),
                max_turns=None, max_requests=None,
                token_soft_limit=100_000_000 if sponsor else None,
                deadline_s=21600 if sponsor else None,
                ple_competition=True, ple_evidence=True, ple_discovery="both", ple_vision=True,
                ple_progress="protect", status_line=False)

def limited(seconds_left, deadline):
    if seconds_left is None:
        return deadline
    available = max(0, seconds_left - 5)
    return available if deadline is None else min(deadline, available)
