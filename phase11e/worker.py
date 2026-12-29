"""Run the pinned Freehand loop with a PLE-backed Bash implementation."""

from pathlib import Path
import json
import os
import re
import sys
import time
from typing import Any

import harness
from upstream.runtime import agent as freehand
from upstream.runtime.agent import Agent, Cancelled, truncate_middle
from upstream.runtime.providers import Chat


class PLEAgent(Agent):
    """Only replace the execution of Bash. Freehand still owns the conversation."""

    record_tool_payloads = True

    def tool_bash(self, args: dict[str, Any], k: int) -> str:
        command = str(args.get("command") or "")
        requested = args.get("timeout_s")
        try:
            timeout = int(float(requested if requested is not None else self.cfg["bash_timeout_s"]))
        except (TypeError, ValueError, OverflowError):
            return "bash: timeout_s must be a number of seconds"
        if not command.strip() or not 1 <= timeout <= 86400:
            return "bash: a command and timeout_s between 1 and 86400 are required"

        started = time.monotonic()
        self.observe_dispatch()
        try:
            print(json.dumps({"command": command, "timeout_sec": timeout}), flush=True)
            response = sys.stdin.buffer.readline()
            if not response:
                raise Cancelled()
            result = json.loads(response)
        except (OSError, ValueError) as exc:
            raise Cancelled() from exc

        self.meta["bash_calls"] += 1
        self.observe_bash(command, result)
        if "management" in result:
            output = json.dumps(result["management"], ensure_ascii=False, separators=(",", ":"))
            if self.record_tool_payloads:
                path = self.out_path(k)
                path.write_text(f"$ {command}\n{output}\n", encoding="utf-8")
                self.journal("tool_result", tool="bash", management=True, chars=len(output), output=str(path))
            return output
        error = result.get("error")
        if error:
            return f"bash: {error}"

        elapsed = time.monotonic() - started
        output = result["output"]
        code = result["exit_code"]
        timed_out = result["timed_out"]
        if self.record_tool_payloads:
            path = self.out_path(k)
            path.write_text(f"$ {command}\n{output}", encoding="utf-8")
            self.journal("tool_result", tool="bash", exit_code=code, killed=timed_out,
                         duration_s=round(elapsed, 1), chars=len(output), output=str(path))
        shown = truncate_middle(output, int(self.cfg["tool_output_max_chars"]), "").rstrip()
        status = f"[PLE timeout, exit {code}]" if timed_out else f"[exit {code}, {elapsed:.1f}s]"
        notes = [shown, "[PLE output truncated]" if result["truncated"] else "",
                 result.get("context_note", ""), status]
        return "\n".join(note for note in notes if note)

    def observe_bash(self, command: str, result: dict[str, Any]) -> None:
        pass

    def observe_dispatch(self) -> None:
        pass


class DisabledTrace:
    def request(self, *args: Any) -> int:
        return 0

    def discard(self, *args: Any, **fields: Any) -> None:
        pass

    response = note = edit = discard


class CompetitionAgent(PLEAgent):
    """Keep the stock loop and the two active transcript snapshots in tmpfs."""

    record_tool_payloads = False

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.trace = DisabledTrace()
        self._await_compaction = None

    def log(self, msg: str) -> None:
        pass

    def journal(self, kind: str, **fields: Any) -> None:
        if kind == "model_call":
            counters = ("input_tokens", "output_tokens", "cached_tokens")
            super().journal(kind, **{key: fields.get(key, 0) if type(fields.get(key)) is int else 0 for key in counters})

    def compact_context(self, *, force: bool = False) -> bool:
        if self._await_compaction is not None:
            return False
        before = (self.items, self.edited_pending, list(self.request_ends), self.context_est,
                  self.meta.get("compaction_usage"))
        # Only the isolated worker imports the pinned runtime. Keep its compaction
        # behavior while suppressing the diagnostic copy of the pre-compaction history.
        write = freehand.write_json

        def write_live_state(path: Path, data: Any) -> bytes:
            if path.parent == self.out_dir and path.name.startswith("compaction-"):
                return b""
            return write(path, data)

        freehand.write_json = write_live_state
        try:
            changed = super().compact_context(force=force)
            if changed:
                self._await_compaction = (before, self.items, self.transcript_sha)
            return changed
        finally:
            freehand.write_json = write

    def call_model(self):
        # A later user edit always wins. Roll back the context only, never the usage ledger.
        pending = self._await_compaction
        try:
            result = super().call_model()
        except (freehand.ModelError, harness.Terminal) as exc:
            if pending is None:
                raise
            before, candidate, version = pending
            self._await_compaction = None
            self.load_transcript_if_edited()
            if self.items is candidate and self.transcript_sha == version:
                self.items, self.edited_pending, self.request_ends, self.context_est, usage = before
                if usage is not None:
                    self.meta["compaction_usage"] = usage
                else:
                    self.meta.pop("compaction_usage", None)
                self.save_transcript()
                self.save_meta()
                Agent.journal(self, "compaction_rollback", turn=self.meta["turn"])
            if isinstance(exc, harness.Terminal):
                raise
            raise RejectedContinuation() from None
        self._await_compaction = None
        return result

    def run_task(self, instruction: str) -> int:
        self.start()
        self.items = [self.provider.user([{"type": "input_text", "text": instruction}])]
        self.save_transcript()
        try:
            status, summary = self.run_turn()
        except RejectedContinuation:
            status, summary = "compaction_rejected", ""
        # The server reads this one terminal result and sends it on the official wire.
        self.meta.update(status=status, finish_summary=summary if status == "done" else None)
        self.save_meta()
        return 0 if status == "done" else 1


class RejectedContinuation(RuntimeError):
    pass


class ObservedChat(Chat):
    def usage(self, raw):
        usage = super().usage(raw)
        self.reported_usage = {
            **usage, "input_tokens": raw.get("prompt_tokens"), "output_tokens": raw.get("completion_tokens"),
        } if raw else {}
        return usage


class ObservedAgent(CompetitionAgent):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.request_count = 0
        self.logical_calls = 0
        self.last_dispatched_call = 0
        self.usage_event = {}
        self.failed_commands: dict[str, list[int]] = {}
        self.pending_revision = None

    def observe_dispatch(self):
        Agent.journal(self, "bash_dispatch", sequence=self.meta["bash_calls"] + 1)

    def observe_bash(self, command, result):
        sequence = self.meta["bash_calls"]
        if (data := result.get("management")) is not None:
            words = command.split(maxsplit=2)[:2]
            operation = " ".join(words)
            if operation not in self.MANAGEMENT_OPERATIONS:
                operation = "management"
            fields = {}
            if operation == "fh-context patch" and data.get("effect") == "committed":
                fields = {key: data[key] for key in ("base_revision", "previous_revision", "revision",
                                                     "before_bytes", "after_bytes", "before_items", "after_items")}
                self.pending_revision = data["revision"]
            if self.cfg.get("ple_discovery", "both") != "both" and operation in ("fh-mcp search", "fh-mcp tools"):
                fields["listed_tools"] = [tool["name"] for tool in data.get("tools", [])
                                          if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", tool["name"])]
            Agent.journal(self, "model_operation", sequence=sequence, operation=operation,
                          protocol_ok=data.get("ok") is True, tool_status=data.get("application_status"),
                          state_match=data.get("matched") if operation == "fh-mcp compare" else None,
                          context_committed="revision" in fields, image_attached=data.get("status") == "attached", **fields)
            return
        status = "bridge_error" if "error" in result else "timeout" if result.get("timed_out") else (
            "success" if result.get("exit_code") == 0 else "nonzero_exit")
        recovered = []
        if status == "success":
            recovered = self.failed_commands.pop(command, [])
        else:
            self.failed_commands.setdefault(command, []).append(sequence)
        Agent.journal(self, "model_operation", sequence=sequence, operation="bash", bash_status=status,
                      exit_code=result.get("exit_code"), recovered_sequences=recovered, tool_exit_zero=status == "success")

    MANAGEMENT_OPERATIONS = frozenset(f"{group} {verb}" for group, verbs in {
        "fh-mcp": ("servers", "tools", "search", "describe", "call", "result", "compare"),
        "fh-context": ("inspect", "patch", "attach-image"), "fh-cap": ("list", "stage", "checkpoint"),
    }.items() for verb in verbs)

    def start(self):
        resumed = super().start()
        if self.provider.name == Chat.name:
            self.provider = ObservedChat()
        return resumed

    def call_model(self):
        self.logical_calls += 1
        return super().call_model()

    def _on_stream(self, kind, data):
        observation = getattr(self.provider, "observation", None)
        if observation is not None:
            observation.phase = "stream"
        if kind in ("response.completed", "response.incomplete", "response.failed"):
            self.usage_event = data.get("response") or {}
        return super()._on_stream(kind, data)

    def _send_once(self, token, kind):
        self.request_count += 1
        retry = self.last_dispatched_call == self.logical_calls
        self.last_dispatched_call = self.logical_calls
        self.usage_event = {}
        if isinstance(self.provider, ObservedChat):
            self.provider.reported_usage = {}
        Agent.journal(self, "model_request", attempt=self.request_count, retry=retry)
        try:
            result = super()._send_once(token, kind)
        except BaseException as exc:
            status = getattr(exc, "status", None)
            code = getattr(exc, "code", None)
            outcome = "subscription_quota" if code == harness.QUOTA_CODE else "provider_error"
            self.record_attempt(self.usage_event, outcome, status, code)
            if isinstance(exc, Exception) and not isinstance(exc, (Cancelled, harness.Terminal)):
                raise harness.Terminal(outcome) from None
            raise
        measurement = result
        if isinstance(self.provider, ObservedChat):
            measurement = {**result, "usage": self.provider.reported_usage}
        self.record_attempt(measurement, "completed", edit_accepted=self.edited_pending)
        if self.edited_pending:
            self.pending_revision = None
        return result

    def record_attempt(self, response, outcome, status=None, error=None, edit_accepted=False):
        def tokens(data, key):
            value = data.get(key) if isinstance(data, dict) else None
            return value if type(value) is int and value >= 0 else None

        usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
        model = response.get("model")
        counters = {"input_tokens": tokens(usage, "input_tokens"), "output_tokens": tokens(usage, "output_tokens"),
                    "cached_tokens": tokens(usage.get("input_tokens_details"), "cached_tokens"),
                    "reasoning_tokens": tokens(usage.get("output_tokens_details"), "reasoning_tokens")}
        self.record_tokens(counters)
        Agent.journal(self, "model_response", attempt=self.request_count, outcome=outcome, model=model if model == self.cfg["model"] and isinstance(model, str)
                      and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", model) else None,
                      http_status=status if type(status) is int else None,
                      error_code=error if isinstance(error, str) and error in (harness.QUOTA_CODE, "rate_limit_exceeded",
                          "server_error", "response_incomplete", "invalid_request_error") else None,
                      context_revision_accepted=edit_accepted, accepted_revision=self.pending_revision if edit_accepted else None,
                      **counters)

    def record_tokens(self, counters):
        pass

    def journal(self, kind, **fields):
        if kind == "transcript_revert":
            Agent.journal(self, kind, revision=self.pending_revision)
            self.pending_revision = None
        else:
            super().journal(kind, **fields)


class MeteredAgent(ObservedAgent):
    def __init__(self, root):
        super().__init__(root)
        self.confirmed_tokens = 0

    def start(self):
        resumed = super().start()
        if self.cfg["provider"] == harness.providers.RESPONSES:
            self.provider = harness.LocalResponses()
        return resumed

    def credentials(self, force_refresh=False):
        key = os.environ.get("MODEL_API_KEY")
        if not key:
            raise harness.Terminal("no_model_credential")
        return key, "api_key"

    def _send_once(self, token, kind):
        if self.request_count >= self.cfg["max_requests"]:
            raise harness.Terminal("request_budget")
        if self.confirmed_tokens >= self.cfg["token_soft_limit"]:
            raise harness.Terminal("token_budget")
        return super()._send_once(token, kind)

    def record_attempt(self, response, outcome, status=None, error=None, edit_accepted=False):
        super().record_attempt(response, outcome, status, error, edit_accepted)
        if outcome == "subscription_quota":
            return
        if self.meter_problem:
            raise harness.Terminal(self.meter_problem) from None
        if outcome == "completed" and response.get("model") != self.cfg["model"]:
            raise harness.Terminal("model_mismatch")

    def record_tokens(self, counters):
        i, o, c, r = (counters[k] for k in ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens"))
        self.meter_problem = None
        if i is None or o is None:
            self.meter_problem = "usage_unknown"
        elif (c is not None and c > i) or (r is not None and r > o):
            self.meter_problem = "usage_invalid"
        else:
            self.confirmed_tokens += i + o

    def run_task(self, instruction):
        try:
            return super().run_task(instruction)
        except harness.Terminal as exc:
            self.meta.update(status=str(exc), finish_summary=None)
            self.save_meta()
            return 1


def main() -> int:
    root = Path(os.environ["FREEHAND_SESSION"])
    config = json.loads((root / "config.json").read_bytes())
    if not config["ple_competition"] or config["auth"] != "api_key":
        raise RuntimeError("Expected the Kit runtime")
    task = json.loads(sys.stdin.buffer.readline())
    return MeteredAgent(root).run_task(task["instruction"])


if __name__ == "__main__":
    sys.exit(main())
