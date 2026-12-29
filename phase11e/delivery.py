"""One delivery per session. Explicit checkpoints take priority over observation."""
import asyncio
import json
import re
import secrets
import shlex
import time
from pathlib import Path, PurePosixPath

from checkpoint_task import safe


def declared_zip(instruction, workdir):
    """Accept one explicit, quoted ZIP destination under a scoped task workdir."""
    work = PurePosixPath(workdir)
    if not work.is_absolute() or work == PurePosixPath("/") or not safe(str(work)[1:]):
        return None
    paths = re.findall(r"\b(?:write|save|submit)\s+(?:(?:your|the)\s+)?(?:final\s+)?"
                       r"(?:deliverable|archive|submission)\s+(?:to|at|as)\s+`([^`\r\n]+)`",
                       instruction, re.I)
    if len(set(paths)) != 1:
        return None
    path = work / paths[0]
    if (not path.is_relative_to(work) or path.suffix.lower() != ".zip" or not safe(str(path)[1:])
            or not re.fullmatch(r"[A-Za-z0-9_./+ -]+", paths[0])):
        return None
    return path


def declared_ifc(instruction, workdir):
    """One explicit path, under the working directory, never inferred from an input list."""
    work = PurePosixPath(workdir)
    if not work.is_absolute() or not safe(str(work)[1:]) or work == PurePosixPath("/"):
        return None
    matches = re.findall(r"(?im)^[ \t]*(?:submit|deliver|save|write)\s+(?:to\s+)?\x60([^\x60\r\n]+)\x60", instruction)
    if len(set(matches)) != 1:
        return None
    raw = matches[0]
    if not re.fullmatch(r"[A-Za-z0-9_./+ -]+", raw) or not safe(raw.removeprefix("/")):
        return None
    path = work / raw
    if path.suffix.lower() != ".ifc" or not path.is_relative_to(work) or path == work:
        return None
    return path


def declared_python(instruction, workdir):
    """Recognize a single explicitly declared script. Ignore examples and ambiguous targets."""
    work = PurePosixPath(workdir)
    if not work.is_absolute() or not safe(str(work)[1:]):
        return None
    hits = re.findall(
        r"(?im)^[ \t]*(?:(?:one|a|the)\s+(?:self-contained\s+)?python script\s+(?:at|to)\s+"
        r"|(?:submit|deliver|write|save)\s+(?:(?:the|a)\s+)?(?:python script\s+)?(?:(?:at|as|to)\s+)?)"
        r"`?([A-Za-z0-9_./+-]+\.py)`?(?=\s|[.,;](?:\s|$)|$)", instruction)
    if len(set(hits)) != 1 or not safe(hits[0].removeprefix("/")):
        return None
    path = work / hits[0]
    return path if path.is_relative_to(work) and path != work and safe(str(path)[1:]) else None


class Delivery:
    def __init__(self, session, *, mode="off"):
        if mode not in ("off", "protect", "feedback"):
            raise ValueError("invalid delivery experiment")
        self.mode = mode
        self.unchanged = 0
        self.session = session
        self.active = None
        self.progress = None
        self.stats = dict(saved=0, state="not_requested")
        if mode != "off":
            self.stats.update(mode=mode, notices=0, last_observation=None, unchanged_run=0)
        self.watch = None
        self.initial_hash = None
        self.automatic = False
        self.spent = 0.0
        self.budget = 30.0

    async def arm(self, worker_seconds=None):
        target = declared_zip(self.session.instruction, self.session.workdir)
        if target is None and self.mode == "protect":
            target = declared_ifc(self.session.instruction, self.session.workdir)
            script = declared_python(self.session.instruction, self.session.workdir)
            if target is not None and script is not None:
                return
            target = target or script
        if target is None:
            return
        left = self.session.time_left()
        if worker_seconds is not None:
            window = worker_seconds if left is None else min(worker_seconds, left)
            self.budget = min(180.0, max(0.0, window / 25))
        self.stats["observer_budget_s"] = round(self.budget, 3)
        if self.budget < 4:
            self.stats["baseline"] = "skipped"
            return
        start = time.monotonic()
        result = await self.invoke("baseline", [str(target), [], "unused", None])
        self.spent = time.monotonic() - start
        self.stats["observer_ms"] = round(self.spent * 1000)
        self.stats["baseline"] = result["state"]
        if result["state"] == "absent":
            self.watch = target
        elif result["state"] == "preexisting" and target.suffix.lower() in (".ifc", ".py"):
            value = result.get("current_sha256")
            if isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value):
                self.initial_hash = value
                self.watch = target

    async def observe(self):
        if not self.watch:
            return
        # An observation can take 4s, plus up to 4s to retire an older copy.
        if self.spent + (8 if self.active else 4) > self.budget:
            self.stats["observer_budget_stop"] = True
            self.watch = None
            return
        start = time.monotonic()
        prior = self.active
        item = [str(self.watch), [], "fh-" + secrets.token_hex(18), prior[3] if prior else None]
        args = [*item, prior[2] if prior else None]
        if self.watch.suffix.lower() in (".ifc", ".py"):
            args.append(self.initial_hash)
        result = await self.invoke("observe", args)
        state = result["state"]
        counts = self.stats.setdefault("observations", {})
        counts[state] = counts.get(state, 0) + 1
        if state == "saved":
            await self.commit(item, result, automatic=True)
        elif state in ("unconfirmed", "backup_invalid", "skipped"):
            self.watch = None
        self.spent += time.monotonic() - start
        self.stats["observer_ms"] = round(self.spent * 1000)
        if self.mode != "off":
            self.unchanged = self.unchanged + 1 if state == "unchanged" else 0
            self.stats.update(last_observation=state, unchanged_run=self.unchanged)
        if self.mode == "feedback" and self.watch and self.active:
            if state == "saved":
                text = "ZIP checkpoint saved. Contents have not been verified for engineering correctness."
            elif state == "unchanged" and (self.unchanged == 4 or self.unchanged % 12 == 0):
                text = (f"The delivery ZIP is unchanged across {self.unchanged} checks. "
                        "If you have verified improvements, consider publishing them atomically. "
                        "Scratch work is not in the ZIP. See fh-cap list for optional tools.")
            elif state in ("member_loss", "damaged", "incomplete"):
                text = "The latest ZIP did not replace the checkpoint (" + state + "). Check its contents."
            else:
                return
            self.stats["notices"] += 1
            return "[PLE delivery] " + text

    def checkpoint_status(self):
        # Metadata only. A snapshot is not a fresh read of the live destination.
        return dict(watching=bool(self.watch), checkpoint_sha256=self.active[3] if self.active else None,
                    saved=self.stats["saved"], last_observation=self.stats.get("last_observation"),
                    unchanged_run=self.unchanged, engineering_verified=None)

    async def invoke(self, action, item):
        left = self.session.time_left()
        if self.session.cancelled.is_set() or left is not None and left < 5:
            return dict(state="skipped")
        source = Path(__file__).with_name("checkpoint_task.py").read_text(encoding="utf-8")
        command = shlex.join(["python3", "-I", "-B", "-c", source, json.dumps([action, *item])])
        try:
            reply = await asyncio.wait_for(self.session.exec(command, timeout_sec=3), 4)
            if not reply["exit_code"] and not reply["timed_out"] and not reply["truncated"]:
                result = json.loads(reply["output"])
                state = result.get("state")
                if state not in {"absent", "preexisting", "saved", "restored", "unchanged", "member_loss",
                                 "backup_invalid", "kept_valid", "kept_unsupported", "discarded", "missing",
                                 "damaged", "incomplete", "unsupported", "changed", "unconfirmed"}:
                    raise ValueError()
                if state == "saved" and (not re.fullmatch("[a-f0-9]{64}", result["sha256"])
                                         or type(result["size"]) is not int or not 0 < result["size"] <= 8 << 20):
                    raise ValueError()
                if state == "restored" and result.get("sha256") != item[3]:
                    raise ValueError()
                return {k: v for k, v in result.items() if k in
                        ("state", "size", "sha256", "previous", "current_sha256")}
        except Exception:
            pass
        return dict(state="unconfirmed")

    async def save(self, path, members):
        if (not path.is_relative_to(PurePosixPath(self.session.workdir)) or path.suffix.lower() != ".zip"
                or not safe(str(path)[1:]) or not isinstance(members, list) or not 1 <= len(members) <= 128
                or not all(safe(x) for x in members) or len(set(members)) != len(members)
                or self.active and not self.automatic and self.active[:2] != [str(path), members]):
            raise ValueError()
        item = [str(path), members, "fh-" + secrets.token_hex(18), None]
        result = await self.invoke("save", item)
        if result["state"] != "saved":
            self.stats["last_rejection"] = result["state"]
            return dict(ok=False, code="CHECKPOINT_FAILED", **result)
        self.watch = None
        self.unchanged = 0
        if self.mode != "off":
            self.stats.update(unchanged_run=0, last_observation="manual")
        return await self.commit(item, result, automatic=False)

    async def commit(self, item, result, *, automatic):
        self.automatic = automatic
        item[3] = result["sha256"]
        old, self.active = self.active, item
        # A factual progress note exists before any subsequent provider request.
        checked = ("Only archive structure and a nonempty member were checked. " if automatic else
                   "Only archive structure and required member presence were checked. ")
        self.progress = (item[3], "Work in progress. A ZIP checkpoint was recorded (SHA-256 "
                         + item[3] + "). " + checked +
                         "Engineering correctness and task completion are unconfirmed.")
        if automatic and item[0].lower().endswith(".ifc"):
            self.progress = (item[3], "Work in progress. An IFC checkpoint was recorded (SHA-256 "
                             + item[3] + "). Only file framing was checked. Geometry and engineering "
                             "correctness are unconfirmed.")
        if automatic and item[0].lower().endswith(".py"):
            self.progress = (item[3], "Python draft preserved (SHA-256 " + item[3] +
                             "). Syntax checked only. Execution and engineering correctness remain unverified.")
        self.stats.setdefault("revisions", []).append(dict(sha256=item[3], size=result["size"],
            previous=old[3] if old else self.initial_hash, automatic=automatic))
        self.stats.update(result, saved=self.stats["saved"] + 1, source="auto" if automatic else "manual")
        if old:
            if (await self.invoke("discard", old))["state"] != "discarded":
                self.stats["prior_cleanup_unknown"] = True
                self.watch = None
        return result

    async def finish(self, abnormal):
        self.watch = None
        if self.active:
            if abnormal:
                action = "restore_complete" if self.mode != "off" and self.automatic else "restore"
                args = self.active
                if self.automatic and self.active[0].lower().endswith((".ifc", ".py")):
                    args = [*args, None, self.initial_hash]
                self.stats.update(await self.invoke(action, args))
            else:
                self.progress = None
                self.stats["state"] = "released"
            self.stats["cleanup"] = (await self.invoke("discard", self.active))["state"]
            self.active = None
        return self.stats

    def progress_on_stop(self, reason, records):
        """Release only an earlier progress note backed by a confirmed file and provider stop."""
        if (not self.progress or self.active or self.session.cancelled.is_set()
                or reason not in {"usage_unknown", "provider_error", "subscription_quota"}
                or self.stats.get("cleanup") != "discarded"):
            return ""
        expected, note = self.progress
        state = self.stats.get("state")
        if state not in {"restored", "kept_valid"}:
            return ""
        key = "sha256" if state == "restored" else "current_sha256"
        if self.stats.get(key) != expected:
            return ""
        events = [r for r in records if r.get("kind") in {"siwc_request", "transport", "siwc_response"}]
        if [r["kind"] for r in events[-3:]] != ["siwc_request", "transport", "siwc_response"]:
            return ""
        request, transport, response = events[-3:]
        if (not request.get("attempt") or request["attempt"] != transport.get("attempt")
                or request["attempt"] != response.get("attempt")
                or response.get("outcome") not in {"error", "subscription_quota"}
                or transport.get("category") not in {"stream_interrupted", "stream_idle", "http_status",
                    "provider_stream_error", "connection_reset", "incomplete_body", "timeout",
                    "connection_refused", "dns_temporary", "tls_eof", "no_status_line", "invalid_status"}):
            return ""
        return note + " Execution interrupted (" + reason + "). No further model calls were made."
