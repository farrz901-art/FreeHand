"""Use official PLE TaskBridge for a process running the pinned Freehand Agent."""

from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
import json
import os
from pathlib import Path
import shlex
import signal
import sys
import tempfile
from typing import Any

import taskbridge
import harness
from management import CAPABILITY_FILES, Management
from delivery import Delivery

SOURCE = Path(__file__).resolve().parent
TRANSCRIPT_LIMIT = 10_000_000  # Official PLE read_file limit.
CANCEL_SUMMARY = "Freehand stopped after evaluator cancellation. Already-written task files remain available."
CONTEXT_UNAVAILABLE = "[PLE editable context is unavailable in the task shell; kept local context]"
PROXY_VARS = {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
COMPETITION = "competition"


def memory_scratch() -> str:
    """Select an actual tmpfs, including the official serve container's /tmp."""
    mounts = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        entry, detail = line.split(" - ", 1)
        mounts.append((entry.split()[4], detail.split()[0]))
    for name in ("/tmp", "/dev/shm"):
        actual = Path(name).resolve().as_posix()
        relevant = [(path, kind) for path, kind in mounts
                    if actual == path or actual.startswith(path.rstrip("/") + "/")]
        if relevant and max(relevant, key=lambda mount: len(mount[0]))[1] == "tmpfs" and os.access(actual, os.W_OK):
            return actual
    raise RuntimeError("Competition mode requires writable memory-backed session storage")


def shell_command(command: str, root: Path, *, context_available: bool = True) -> str:
    prefix = f"export FREEHAND_SESSION={shlex.quote(str(root))}\n"
    if not context_available:
        prefix += 'rm -f -- "$FREEHAND_SESSION/transcript.json"\n'
    return prefix + command


async def bash_request(
    session: taskbridge.Session, root: Path, request: dict[str, Any],
) -> dict[str, Any]:
    """Project the editable transcript around a single evaluator-owned exec."""
    transcript = root / "transcript.json"
    remote = str(transcript)
    original = None
    timeout = min(request["timeout_sec"], 600)
    try:
        with transcript.open("rb") as handle:
            contents = handle.read(TRANSCRIPT_LIMIT + 1)
        if len(contents) <= TRANSCRIPT_LIMIT:
            await session.write_file(remote, contents)
            original = contents
    except (OSError, taskbridge.TaskError):
        pass  # The command removes any stale or partially uploaded copy first.
    try:
        result = await session.exec(shell_command(request["command"], root, context_available=original is not None),
                                    timeout_sec=timeout)
    except taskbridge.TaskError as exc:
        result = {"error": str(exc)}

    if original is None:
        return {**result, "context_note": CONTEXT_UNAVAILABLE}

    # Freehand's normal reload detects the edit after consuming the tool result.
    # An unavailable read must never replace the worker's complete local copy.
    try:
        reply = await session.read_result(remote)
        if not reply.get("ok") or reply.get("truncated"):
            result["context_note"] = "[PLE could not read a complete editable context; kept local context]"
        else:
            updated = base64.b64decode(reply["content_b64"], validate=True)
            if updated != original:
                temporary = transcript.with_suffix(".incoming")
                temporary.write_bytes(updated)
                temporary.replace(transcript)
    except (taskbridge.TaskError, ValueError, KeyError):
        result["context_note"] = "[PLE could not read a complete editable context; kept local context]"
    return result


async def relay_bash(
    process: asyncio.subprocess.Process, session: taskbridge.Session, root: Path,
) -> None:
    assert process.stdout is not None and process.stdin is not None
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    competition = config.get("ple_competition") is True
    if competition:
        process.stdin.write(json.dumps({"instruction": session.instruction}).encode() + b"\n")
        await process.stdin.drain()
    management = Management(session, root, vision=config.get("ple_vision") is True,
                            provider=config.get("provider", "openai-chat"), discovery=config.get("ple_discovery", "both"))
    while line := await process.stdout.readline():
        request = json.loads(line)
        response = await route_request(session, root, management, request, competition=competition)
        if ("exit_code" in response and not response.get("timed_out")
                and getattr(session, "delivery", None) is not None):
            notice = await session.delivery.observe()
            if notice:
                response["context_note"] = "\n".join(filter(None, [response.get("context_note"), notice]))
        process.stdin.write(json.dumps(response).encode() + b"\n")
        await process.stdin.drain()


async def route_request(
    session: taskbridge.Session, root: Path, management: Management, request: dict[str, Any],
    *, competition: bool = False,
) -> dict[str, Any]:
    result = await management.dispatch(request["command"], request["timeout_sec"])
    if result is not None:
        return {"management": result}
    if competition:
        try:
            return await session.exec(shell_command(request["command"], root),
                                      timeout_sec=min(request["timeout_sec"], 600))
        except taskbridge.TaskError:
            return {"error": "The evaluator could not execute the command"}
    return await bash_request(session, root, request)


async def stop_worker(process: asyncio.subprocess.Process) -> None:
    """Reap the Linux worker, including a blocked local model request."""
    if process.returncode is None:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(process.wait(), timeout=0.5)
        except asyncio.TimeoutError:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()


def worker_environment(root: Path, config: dict[str, Any]) -> dict[str, str]:
    env = {
        "PATH": os.defpath,
        "HOME": str(root),
        "FREEHAND_HOME": str(root / "home"),
        "FREEHAND_SESSION": str(root),
    }
    if config["auth"] == "api_key":
        env.update({key: value for key, value in os.environ.items() if key.upper() in PROXY_VARS})
        env["MODEL_API_KEY"] = os.environ["MODEL_API_KEY"]
    else:
        env["NO_PROXY"] = "*"
    return env


async def run_worker(session: taskbridge.Session, root: Path) -> tuple[int, bool]:
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-B", str(SOURCE / "worker.py"),
        cwd=root, env=worker_environment(root, config), start_new_session=True,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=taskbridge.MAX_FRAME,
    )
    print(f"freehand worker started pid={process.pid}", file=sys.stderr, flush=True)
    exited = asyncio.create_task(process.wait())
    cancelled = asyncio.create_task(session.cancelled.wait())
    tools = asyncio.create_task(relay_bash(process, session, root))
    left = session.time_left()
    worker_limit = harness.limited(left, config["deadline_s"])
    limits = [value for value in (None if left is None else max(left, 0) + 1, worker_limit) if value is not None]
    stopped = False
    try:
        done, _ = await asyncio.wait(
            {exited, cancelled, tools}, timeout=min(limits, default=None),
            return_when=asyncio.FIRST_COMPLETED,
        )
        stopped = session.cancelled.is_set()
        if not stopped:
            if not done:
                if worker_limit is not None:
                    raise harness.Terminal("deadline")
                raise RuntimeError("Freehand exceeded the evaluator deadline")
            if tools in done:
                await tools
            await asyncio.wait_for(asyncio.shield(exited), timeout=1)
    finally:
        tools.cancel()
        cancelled.cancel()
        try:
            await stop_worker(process)
        finally:
            await asyncio.gather(tools, cancelled, exited, return_exceptions=True)
            print(f"freehand worker reaped pid={process.pid}", file=sys.stderr, flush=True)
    assert process.returncode is not None
    return process.returncode, stopped


def journal_entries(root: Path):
    journal = root / "log" / "journal.jsonl"
    if not journal.exists():
        return
    with journal.open(encoding="utf-8") as records:
        for line in records:
            with suppress(ValueError, TypeError):
                yield json.loads(line)


async def report_usage(session: taskbridge.Session, records, name: str, *, observed: bool = False) -> None:
    kind = "model_response" if observed else "model_call"
    for record in records:
        if record.get("kind") == kind and all(record.get(k) is not None for k in ("input_tokens", "output_tokens")):
            await session.usage(record.get("model") or name, record["input_tokens"] or 0,
                                record["output_tokens"] or 0, record["cached_tokens"] or 0)


def run_metrics(records, config: dict[str, Any], status: str) -> dict[str, Any]:
    dispatched = [row for row in records if row.get("kind") == "model_request"]
    responses = [row for row in records if row.get("kind") == "model_response"]
    completed = {row["attempt"]: row for row in responses}
    unreported = []
    for request in dispatched:
        response = completed.get(request["attempt"])
        if response is None or any(response[key] is None for key in ("input_tokens", "output_tokens")):
            unreported.append({"request": request, "response": response})
    operations = [row for row in records if row["kind"] == "model_operation"]
    bash = [row for row in operations if row["operation"] == "bash"]
    failures = [row["sequence"] for row in bash if row["bash_status"] != "success"]
    no_reply = sorted({row["sequence"] for row in records if row["kind"] == "bash_dispatch"}
                      - {row["sequence"] for row in operations})
    recovered = sorted(sequence for row in bash for sequence in row["recovered_sequences"])
    rollbacks = [row for row in records if row["kind"] == "transcript_revert"]
    source = "evaluator_gateway"
    limits = {"request_hard_limit": config["max_requests"], "reported_token_soft_limit": config["token_soft_limit"],
              "native_turn_limit": config["max_turns"], "worker_deadline_s": config["deadline_s"]}
    return {"requested_model": config["model"], "model_source": source, "requested_effort": config["reasoning_effort"], "status": status, "limits": limits,
              "requests": len(dispatched),
              "retry_requests": sum(row["retry"] for row in dispatched),
              "backoff_seconds": round(sum(row["wait_s"] for row in records if row["kind"] == "model_backoff"), 3),
              "usage_unreported_requests": len(unreported), "unreported_request_details": unreported,
              "reasoning_effort": config.get("reasoning_effort"),
              "cache_unknown_attempts": [r["attempt"] for r in dispatched
                                         if completed.get(r["attempt"], {}).get("cached_tokens") is None],
              "reported_tokens": {key: sum(row[key] or 0 for row in responses) for key in
                                  ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens")},
              "bash": {"successful": len(bash) - len(failures), "failed": len(failures),
                       "unreplied_sequences": no_reply, "recovered_sequences": recovered,
                       "unresolved_sequences": sorted((set(failures) - set(recovered)) | set(no_reply)),
                       "recovery_rule": "same_exact_command_later_succeeded"},
              "context_rollbacks": len(rollbacks), "context_rollback_events": rollbacks,
              "transport": [row for row in records if row["kind"] == "transport"],
              "responses": responses, "operations": operations}


async def solve(session: taskbridge.Session) -> str:
    try:
        return await solve_task(session)
    except (harness.Terminal, taskbridge.Cancelled, asyncio.CancelledError):
        raise
    except Exception:
        raise RuntimeError("Isolated worker failed") from None


async def solve_task(session: taskbridge.Session) -> str:
    config = harness.model_config()
    progress = config["ple_progress"]
    with tempfile.TemporaryDirectory(prefix="ple-freehand-", dir=memory_scratch()) as directory:
        root = Path(directory) / "session"
        root.mkdir()
        (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
        prompt = (SOURCE / "competition_prompt.md").read_text(encoding="utf-8")
        prompt += ("\nTo edit context, run standalone Bash `fh-context inspect`, then create a task file"
                   " containing JSON with schema=1, base_revision from the inspection, and operations."
                   " Use `fh-context patch --file PATH` standalone. To replace plain text, use"
                   ' {"op":"replace_text","item_id":"i0","text":"..."}. Preserve relevant evidence.')
        if config["ple_vision"]:
            prompt += (" Render or crop drawings in the task container, then use standalone Bash"
                       " `fh-context attach-image --file PATH` to add a PNG or JPEG to the next model request.")
        if session.mcp_servers:
            prompt += (" This task declares MCP services. Use standalone Bash `fh-mcp servers`, then choose"
                       " `fh-mcp tools SERVICE` or `fh-mcp search SERVICE --query 'WORDS'` to find tools."
                       " Use `fh-mcp describe SERVICE TOOL` for its schema, then"
                       " `fh-mcp call SERVICE TOOL --args-file PATH` with a JSON-object file in the task workdir."
                       " Fetch a returned result_ref using `fh-mcp result REF --cursor N`."
                       " Do not replay uncertain writes. Check the target object using an appropriate read tool.")
        (root / "prompt.md").write_text(prompt, encoding="utf-8")
        deadline_stop = None
        session.delivery = Delivery(session, mode=progress)
        await session.delivery.arm(config["deadline_s"])
        try:
            code, stopped = await run_worker(session, root)
        except harness.Terminal as exc:
            deadline_stop = exc
            code, stopped = 1, False
        records = list(journal_entries(root))
        status_path = root / ".state" / "meta.json"
        status = json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {}
        terminal = str(deadline_stop) if deadline_stop else "cancelled" if stopped else status.get("status", "worker_error")
        delivery = await session.delivery.finish(not session.cancelled.is_set() and (stopped or code != 0 or terminal != "done"))
        progress = (session.delivery.progress_on_stop(terminal, records)
                    if not stopped and code == 1 and not session.final_message else "")
        delivery["partial_summary"] = bool(progress)
        if config["ple_evidence"]:
            prefix = "PLE_METRICS "
            print(prefix + json.dumps(dict(run_metrics(records, config, terminal), delivery=delivery)), file=sys.stderr, flush=True)
        if stopped:
            session.final_message = CANCEL_SUMMARY
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(report_usage(session, records, config["model"], observed=config["ple_evidence"]), timeout=0.4)
        if stopped:
            return session.final_message
        if terminal in {"subscription_quota", "request_budget", "token_budget", "deadline",
                                       "usage_unknown", "usage_invalid", "model_mismatch", "provider_error"}:
            if progress and not session.cancelled.is_set():
                session.final_message = progress
            raise harness.Terminal(terminal)
        if code or status.get("status") != "done":
            raise RuntimeError(f"Freehand exited with {code} ({status.get('status', 'no terminal state')})")
        session.final_message = str(status["finish_summary"])
        remote = shlex.quote(str(root))
        parent = shlex.quote(str(root.parent))
        staged = " ".join(shlex.quote(str(root / local.name)) for local in CAPABILITY_FILES.values())
        with suppress(asyncio.TimeoutError, taskbridge.Cancelled, taskbridge.TaskError):
            await asyncio.wait_for(
                session.exec(f"rm -f -- {remote}/transcript.json {staged}; "
                             f"rmdir -- {remote} {parent} 2>/dev/null || true",
                             timeout_sec=2),
                timeout=1.5,
            )
        return session.final_message


if __name__ == "__main__":
    taskbridge.run(solve)
