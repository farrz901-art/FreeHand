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


def documents(instruction,workdir):
    base=PurePosixPath(workdir)
    if not base.is_absolute() or not safe(str(base)[1:]):return [],[]
    matches=re.findall(r"(?i)\b(?:sav(?:e|ed)|writ(?:e|ten)|submit|return|deliver|named?)\b[^.\n]{0,68}?(?:\bas\b|\bto\b|\bat\b|\bnamed\b|(?<=named)|(?<=submit)|(?<=deliver))\s+[\x60\"']?([A-Z0-9_./+-]+\.(?:docx|pdf|xlsx|pptx|ics|csv|md|dxf))\b",instruction)
    targets=[]
    for value in matches:
        p=base/value
        if not p.is_relative_to(base) or not safe(value.lstrip("/")):continue
        rel=str(p.relative_to(base))
        if rel not in targets:targets.append(rel)
    folders=["output"] if re.search(r"(?i)(?:under|into|in|to)\s+[\x60'\"]?output/",instruction) else []
    if not targets and not folders and re.search(r"(?i)\b(?:docx|word|spreadsheet|workbook|pdf)\b",instruction):
        folders=[""]
    return targets,folders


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
        self.names,self.folders=[],[]
        self.copies={}
        self.checked_sets={}
        self.inputs=set()
        self.group_ok=False

    def paths(self):
        views={a:b["sha"] for a,b in self.copies.items()}
        if self.active:
            views[str(PurePosixPath(self.active[0]).relative_to(self.session.workdir))]=self.active[3]
        return views

    async def batch(self,action):
        start=time.monotonic()
        self.group_ok=False
        try:
            left=self.session.time_left()
            if self.session.cancelled.is_set() or left is not None and left<5:return {}
            src=Path(__file__).with_name("checkpoint_task.py").read_text("utf8")
            args=["group",str(self.session.workdir),self.names,self.folders,self.copies,action,
                  sorted(self.inputs)]
            cmd=shlex.join(["python3","-I","-B","-c",src,json.dumps(args)])
            r=await asyncio.wait_for(self.session.exec(cmd,timeout_sec=3),4)
            if r["exit_code"] or r["timed_out"] or r["truncated"]:return {}
            out=json.loads(r["output"])
            self.group_ok=not out["limited"]
            result=out["files"]
            for k,row in result.items():
                if not safe(k):raise ValueError()
                if action=="baseline" and row["state"]!="absent":self.inputs.add(k)
                if row["state"]=="saved":
                    if not re.fullmatch("fh-[a-f0-9]{36}",row["id"]) or not re.fullmatch("[a-f0-9]{64}",row["sha256"]):raise ValueError()
                    self.copies[k]=dict(id=row["id"],sha=row["sha256"])
                    self.stats["saved"]+=1
            self.stats["group_count"]=len(self.copies)
            self.stats["group_"+action]=[a["state"] for a in result.values()]
            return result
        except Exception:
            self.stats["group_"+action]=["unconfirmed"]
            return {}
        finally:
            self.spent+=time.monotonic()-start
            self.stats["observer_ms"]=round(self.spent*1000)

    async def checked_io(self,action,group):
        start=time.monotonic()
        try:
            if self.session.cancelled.is_set() or (self.session.time_left() or 0)<5:return False
            src=Path(__file__).with_name("checkpoint_task.py").read_text("utf8")
            args=["checked",str(self.session.workdir),action,group]
            cmd=shlex.join(["python3","-I","-B","-c",src,json.dumps(args)])
            r=await asyncio.wait_for(self.session.exec(cmd,timeout_sec=3),4)
            return not (r["exit_code"] or r["truncated"] or r["timed_out"]) and json.loads(r["output"])["state"]=="complete"
        except Exception:return False
        finally:
            self.spent+=time.monotonic()-start
            self.stats["checked_ms"]=self.stats.get("checked_ms",0)+round((time.monotonic()-start)*1000)

    async def retain(self,key,basis,versions,passed,regression):
        # Do not replace the normal structural recovery slot, execute code or
        # write back from an engineering observation. Never infer application state.
        if self.mode=="off" or self.spent+4>self.budget or not versions:return
        old=self.checked_sets.get(key)
        if old:
            same=old[0]==basis and set(old[1])==set(versions)
            if not same:return "basis_or_scope_changed"
            if all(old[1][k][1]==v for k,v in versions.items()):return "same_version"
            if regression and await self.checked_io("verify",old[1]):
                self.stats["checked_alerts"]=self.stats.get("checked_alerts",0)+1
                return "Previously consistent scope now conflicts. Compare fh-cap checkpoint --checked before deciding. Never replay an application write."
        if not passed or not set(versions)<=set(self.paths()) or len(versions)>8:return
        if not old and len(self.checked_sets)>=3:return "retention_limit"
        group={k:["fh-"+secrets.token_hex(18),v] for k,v in versions.items()}
        if not await self.checked_io("pin",group):return "unconfirmed"
        self.checked_sets[key]=(basis,group)
        self.stats["checked_saved"]=self.stats.get("checked_saved",0)+1
        if old:await self.checked_io("discard",old[1])
        return "retained_selected_checks_only"

    async def checked_view(self):
        result=[]
        for key,(basis,group) in self.checked_sets.items():
            if await self.checked_io("verify",group):
                result.append(dict(check=key,scope=basis,files={k:dict(path="/tmp/"+v[0],sha256=v[1]) for k,v in group.items()}))
        return dict(versions=result,unconfirmed=len(self.checked_sets)-len(result),
                    scope="Prior selected checks only. Compare all related files before any manual changes. No service rollback.")

    async def protect(self,inventory):
        # Re-read the live set AND the stored bytes. No protection by intent.
        covered=self.paths()
        required=set(inventory)|set(self.names)|set(covered)
        valid=set()
        if self.active and (await self.invoke("verify",self.active))["state"]=="unchanged":
            valid.add(str(PurePosixPath(self.active[0]).relative_to(self.session.workdir)))
        limited=False
        if self.names or self.folders:
            checks=await self.batch("verify")
            limited=not self.group_ok or not checks
            required.update(checks)
            valid.update(k for k,r in checks.items() if r["state"]=="unchanged")
        if self.watch:required.add(str(self.watch.relative_to(self.session.workdir)))
        valid={k for k in valid if k in covered and inventory.get(k,{}).get("sha256")==covered[k]}
        ok=bool(valid) and valid==required and not limited
        self.stats["protection"]="covered" if ok else "partial" if valid else "none"
        if ok:
            self.review_hold=True
            self.stats["review_base"]=list(covered.values())
        return dict(ok=ok,files=len(valid),state=self.stats["protection"],application_undo=False)


    async def arm(self, worker_seconds=None):
        target = declared_zip(self.session.instruction, self.session.workdir)
        if target is None and self.mode == "protect":
            target = declared_ifc(self.session.instruction, self.session.workdir)
            script = declared_python(self.session.instruction, self.session.workdir)
            if target is not None and script is not None:
                return
            target = target or script
        if self.mode=="protect":
            self.names,self.folders=documents(self.session.instruction,self.session.workdir)
            if target and not self.names:self.folders=[]
        if not target and not (self.names or self.folders):return
        left = self.session.time_left()
        # The observer retains its own cap even when only the evaluator sets a deadline.
        windows = [t for t in (worker_seconds, left) if t is not None]
        self.budget = min(180.0, max(0.0, min(windows) / 25)) if windows else 180.0
        self.stats["observer_budget_s"] = round(self.budget, 3)
        if self.budget < 4:
            self.stats["baseline"] = "skipped"
            return
        if self.names or self.folders:
            await self.batch("baseline")
            if not self.group_ok or "unconfirmed" in self.stats.get("group_baseline",[]):
                self.names,self.folders=[],[]
            self.names=[k for k in self.names if k not in self.inputs]
        if not target:return
        start = time.monotonic()
        result = await self.invoke("baseline", [str(target), [], "unused", None])
        self.spent += time.monotonic() - start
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
        if getattr(self,"review_hold",False):
            return
        if self.names or self.folders:
            if self.spent+4<=self.budget:
                await self.batch("observe")
                if self.mode=="protect" and not self.copies and not self.watch:
                    self.stats["awaiting_files"]=self.stats.get("awaiting_files",0)+1
                    if self.stats["awaiting_files"]==6:
                        self.stats["notices"]+=1
                        return ("[PLE delivery] No document checkpoint yet. When warranted save a usable "
                                "version in the intended location and verify it. Avoid placeholders and duplicate writes.")
            else:self.stats["observer_budget_stop"]=True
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
        if (self.mode == "protect" and state == "absent" and not self.active
                and counts["absent"] >= 6 and not self.stats["notices"]):
            self.stats["notices"] += 1
            return ("[PLE delivery] No file at the declared destination yet. When evidence permits, "
                    "save an honest usable first version there and check it before further refinement. "
                    "Do not publish placeholders or repeat uncertain application writes.")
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
        return dict(watching=bool(self.watch or self.folders or self.names), files=self.paths(), checkpoint_sha256=self.active[3] if self.active else None,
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

    async def finish(self, abnormal, *, explicit=False):
        self.watch = None
        if self.active:
            if abnormal or getattr(self,"review_hold",False) or (not explicit and self.mode=="protect" and self.automatic):
                action = "restore_complete" if (self.mode != "off" or getattr(self,"review_hold",False)) and self.automatic else "restore"
                args = self.active
                if self.automatic and self.active[0].lower().endswith((".ifc", ".py")):
                    args = [*args, None, self.initial_hash]
                live=await self.invoke(action, args)
                self.stats.update(live)
                if live.get("previous")=="member_swap_unverified":self.stats["member_review"]=True
            else:
                self.progress = None
                self.stats["state"] = "released"
            self.stats["cleanup"] = (await self.invoke("discard", self.active))["state"]
            self.active = None
        if self.copies:
            if abnormal or getattr(self,"review_hold",False) or not explicit:
                rows=await self.batch("restore_complete")
                recovered=sum(x["state"]=="restored" for x in rows.values())
                self.stats["group_restored"]=recovered
                if recovered:self.stats["state"]="restored"
                self.stats["group_unconfirmed"]=sum(rows.get(k,{}).get("state") not in ("restored","kept_valid") for k in self.copies)
            await self.batch("discard")
        if self.checked_sets:
            self.stats["checked_released"]=0
            for _,group in self.checked_sets.values():
                self.stats["checked_released"]+=int(await self.checked_io("discard",group))
            self.checked_sets.clear()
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
