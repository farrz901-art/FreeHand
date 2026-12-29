"""Competition-only Chat transport. No local auth, replay queue or provider fallback."""
import http.client
import json
import socket
import ssl
from urllib.error import URLError

import critique,review2
import harness
from economy import View
from upstream.runtime import providers as api

# Policy reserves, not measured usage or a guarantee about provider tokenization.
CALL_HEADROOM = 2_097_152
MAX_OUT = 65_536
BACKOFF = (4, 12, 30, 60)


def reserve(size):
    return max(CALL_HEADROOM, size + 2 * MAX_OUT)


def transient(exc):
    if isinstance(exc, api.HTTPStatusError):
        try:
            code = json.loads(exc.body)["error"]["code"]
        except (KeyError, TypeError, ValueError):
            code = None
        return code not in ("insufficient_quota", "billing_hard_limit_reached", harness.QUOTA_CODE) and (
            exc.status in (408, 429, 500, 502, 503, 504))
    if isinstance(exc, api.StreamFailure):
        return exc.code in ("server_error", "rate_limit_exceeded", "unavailable", "timeout")
    cause = exc.reason if isinstance(exc, URLError) else exc
    return isinstance(cause, (api.StreamInterrupted, TimeoutError, ConnectionError, ssl.SSLEOFError,
                              socket.gaierror, http.client.IncompleteRead))


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate argument")
    return obj


def check_output(result, finish, previous):
    msg = result["output"]
    calls = msg.get("tool_calls") or []
    if finish not in ("stop", "tool_calls") or result.get("refusal") or result.get("status") != "completed":
        raise harness.Terminal("unfinished_or_refused")
    if not calls:
        if finish != "stop" or not isinstance(msg.get("content"), str) or not msg["content"].strip():
            raise harness.Terminal("empty_reply")
    ids = set(previous)
    for tc in calls:
        ident = tc.get("id")
        fn = tc.get("function") or {}
        if (not isinstance(ident, str) or not ident or ident in ids or tc.get("type") != "function"
                or fn.get("name") != "bash" or not isinstance(fn.get("arguments"), str)):
            raise harness.Terminal("invalid_tool_call")
        ids.add(ident)
        try:
            args = json.loads(fn["arguments"], object_pairs_hook=_unique_fields)
        except ValueError:
            raise harness.Terminal("incomplete_arguments") from None
        if not isinstance(args, dict) or not isinstance(args.get("command"), str) or not args["command"].strip():
            raise harness.Terminal("invalid_tool_call")


class Gateway(api.Chat):
    """One actual POST per invocation. Use FreeHand's native stream assembler."""
    def __init__(self, owner):
        self.owner = owner
        self.view = View()
        self.raw_usage = {}
        self.size = 0

    def body(self, agent):
        if getattr(self,"review_packet",None) is not None:
            return dict(model=agent.cfg["model"],stream=True,stream_options={"include_usage":True},
                        messages=[dict(role="system",content=critique.SYSTEM),
                                  dict(role="user",content=critique.visual_content(self.review_packet,getattr(self,"review_images",{})))])
        body = super().body(agent)
        body["messages"] = self.view.project(body["messages"])
        from economy import wire_images
        body["messages"],self.image_savings=wire_images(body["messages"])
        body.pop("reasoning_effort", None)  # use the sponsored gateway default
        return body

    def usage(self, raw):
        self.raw_usage = dict(raw)
        self.view.observe(raw)
        return super().usage(raw)

    def frames(self, lines, model):
        self.finish = None
        self.ids = {}
        for event, data in api.iter_sse(lines):
            if data.strip() == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                raise api.StreamInterrupted("malformed stream") from None
            if chunk.get("model") not in (None, "", model):
                raise harness.Terminal("model_mismatch")
            if chunk.get("error"):
                raise api.StreamFailure((chunk["error"] or {}).get("code"), "gateway")
            if chunk.get("usage"):
                self.raw_usage = chunk["usage"]
            for c in chunk.get("choices") or []:
                if c.get("index", 0) != 0 or self.finish is not None:
                    raise harness.Terminal("invalid_choice_order")
                for tc in (c.get("delta") or {}).get("tool_calls") or []:
                    index = tc.get("index")
                    if type(index) is not int or index < 0 or tc.get("type", "function") != "function":
                        raise harness.Terminal("invalid_tool_call")
                    if tc.get("id"):
                        if self.ids.setdefault(index, tc["id"]) != tc["id"]:
                            raise harness.Terminal("changed_tool_id")
                self.finish = c.get("finish_reason")
            yield b"data: " + json.dumps(chunk).encode() + b"\n"
            yield b"\n"
        if not self.finish:
            raise api.StreamInterrupted("missing finish reason")
        yield b"data: [DONE]\n"
        yield b"\n"

    def send(self, agent, token, kind):
        body = self.body(agent)
        self.size = len(json.dumps(body).encode())
        self.raw_usage = {}
        self.owner.admit(self.size)
        model = self.owner.cfg["model"]
        prior = {tc.get("id") for m in body["messages"] for tc in m.get("tool_calls") or []}
        agent.sending(body, "messages")
        def read(lines):
            result = self.read_stream(self.frames(lines, model), agent)
            calls = result["output"].get("tool_calls") or []
            if [self.ids.get(i) for i in range(len(calls))] != [c["id"] for c in calls]:
                raise harness.Terminal("missing_tool_id")
            return result, self.finish
        self.owner.sent = True
        answer = api._post(agent, self.owner.cfg["api_base"].rstrip("/") + "/chat/completions",
                           {"Content-Type":"application/json", "Authorization":"Bearer " + token}, body, read)
        if isinstance(answer, tuple):
            result, finish = answer
        else:
            if len(answer.get("choices") or []) != 1:
                raise harness.Terminal("invalid_reply")
            finish = answer["choices"][0].get("finish_reason")
            result = self.from_json(answer)
        if result.get("model") != model:
            raise harness.Terminal("model_mismatch")
        if getattr(self,"review_packet",None) is not None and result["output"].get("tool_calls"):
            raise harness.Terminal("review_tools_forbidden")
        check_output(result, finish, prior)
        return result
