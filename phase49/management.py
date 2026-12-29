"""Single-Bash management commands backed by the official task session."""

from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
from hashlib import sha256
import json
from math import ceil
from pathlib import Path, PurePosixPath
import re
import shlex
from typing import Any
from uuid import uuid4

import review2, revision, critique
import taskbridge
from visual_window import Window
from economy import read_output
from context_view import ContextError, ContextView, ITEM_ID
from upstream.runtime.agent import image_part, image_payload, image_size, write_json
from upstream.runtime.providers import CHAT, RESPONSES, get as get_provider

ARG_BYTES = 48_000  # Fits in one base64-encoded official exec response.
MAX_RECEIPT = 1_000_000
MAX_DISCOVERY_PAGES = 24
MAX_CATALOG_BYTES = 2_000_000
IMAGE_BYTES = 4_000_000
CONTEXT_PATCH_BYTES = 256 * 1024
IMAGE_CONTEXT_BYTES = 12 * 1024 * 1024
CALCULATOR = Path(__file__).with_name("capabilities") / "engineering_calcs.py"
WORKBOOK_INSPECTOR = CALCULATOR.with_name("workbook_inspection.py")
ENERGY_BALANCE = CALCULATOR.with_name("energy_balance.py")
CAPABILITY_FILES = {"engineering-audit": CALCULATOR.with_name("engineering_audit.py"),
                    "inspect-files": CALCULATOR.with_name("inspect_files.py"),
                    "design-review": CALCULATOR.with_name("design_review.py"),
                    "engineering-calcs": CALCULATOR, "workbook-inspection": WORKBOOK_INSPECTOR,
                    "energy-balance": ENERGY_BALANCE, "project": CALCULATOR.with_name("project.py")}
RESERVED = re.compile(r"^\s*(fh-mcp|fh-cap|fh-context)(?=$|\s|[;&|<>()])")

# The task-side process checks and reads through the same file descriptor.
READ_ARGUMENTS = """
import base64, hashlib, os, stat, sys
path, limit = sys.argv[1], int(sys.argv[2])
fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
try:
    parts = path[1:].split('/')
    for index, part in enumerate(parts):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        if index != len(parts) - 1:
            flags |= os.O_DIRECTORY
        child = os.open(part, flags, dir_fd=fd)
        os.close(fd)
        fd = child
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        sys.exit(3)
    with os.fdopen(os.dup(fd), 'rb') as source:
        raw = source.read(limit + 1)
    if len(raw) > limit:
        sys.exit(4)
    if len(sys.argv) == 4:
        out = os.open(sys.argv[3], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(out, 'wb') as target:
            target.write(raw)
        print(hashlib.sha256(raw).hexdigest())
    else:
        print(base64.b64encode(raw).decode('ascii'))
except FileNotFoundError:
    sys.exit(2)
except OSError:
    sys.exit(3)
finally:
    os.close(fd)
"""


class CommandError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def failure(code: str, message: str, effect: str = "no_commit") -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}, "effect": effect}


# Data roles, never problem names. Suggestions do not execute a comparison.
HEADERS={
 "relations":("id","id"),
    "objects":["id","id"],"requirements":["id","id"],"passages":["id text","id text"],
    "cases":["id zone demand capacity","id ratio","summary id peak governing"],
    "windows":["id start end rate","id start end rate","totals id volume"],
    "balance":["id x force","id x force"],"network":["from to","from to"],
    "route":["id start end class x0 y0 z0 x1 y1 z1"]*2,
    "changes":["id prior revision","id revision checked_against","links from to"]}
def draft_plan(topic,paths,headers):
    roles={r:s.split() for r,s in zip(("source","export"),HEADERS[topic])}
    for text in HEADERS[topic][2:]:
        role,*names=text.split();roles[role]=names
    if paths and len(paths)!=len(roles):raise CommandError("INVALID_ARGUMENT","Supply files in this order: "+" ".join(roles))
    plan=dict(mode=topic,tables={})
    gaps=[];options={}
    for n,(role,keys) in enumerate(roles.items()):
        opts=dict(file=paths[n] if paths else role+".csv")
        if paths:
            found=headers[n]
            if found.get("sheet"):opts["sheet"]=found["sheet"]
            cols=found["headers"]
            if len(cols)>96:raise ValueError()
            candidates={field:[k for k in cols if k.strip().casefold()==field.casefold()] for field in keys}
            if any(len(m)!=1 for m in candidates.values()):
                gaps.extend(role+"."+f for f,m in candidates.items() if len(m)!=1)
            # No partial projection: it could hide qualifiers and unnamed columns.
            options[role]=cols[:24]
        plan["tables"][role]=opts
    if topic in ("objects","requirements"):
        plan["fields"]=[];gaps.append("fields")
        if paths:options["shared_names"]=sorted(set(options["source"])&set(options["export"])-{"id"})
    if topic=="relations":plan.update(tests=[]);gaps+=["tests"]
    if topic=="network":plan.update(seeds=[],ends=[]);gaps+=["seeds","ends","assignment versus edges"]
    if topic=="passages":plan.update(passages=[]);gaps+=["passages"]
    if paths:
        for n,(role,keys) in enumerate(roles.items()):
            columns=headers[n]["headers"]
            # Keep all controls, incl. exact qualifiers when canonicalizing names.
            mapped={}
            for col in columns:
                matches=[k for k in keys if k==col.strip().casefold()]
                if matches and columns.count(col)==1 and sum(c.strip().casefold()==matches[0] for c in columns)==1:
                    mapped[matches[0]]=col
                else:mapped[col]=col
            if len(mapped)==len(columns) and any(k!=v for k,v in mapped.items()):
                plan["tables"][role]["columns"]=mapped
    return dict(proposal=plan,roles=roles,observed=options,unresolved=gaps,
        confirm="Confirm source edition, units, field meanings, identities, exclusions and missing bindings. Draft only. Save the confirmed JSON, then fh-cap prove FILE PLAN.json.")

def proof_help(topic):
    schemas={
      "relations":"Match id in source/export, optional register/summary. tests:[{name:'Load',left:['mul','export.count','source.weight'],op:'le',right:'source.limit'}]. Read numeric strings with exact:true. Ops le ge eq lt gt, same for literal text fields. DOCX table:1 reads the first simple body table. Nested expressions [add|sub|mul|div|min|max,a,b], [abs,a], [round_half_up,a] for integer scale, [sum|largest|smallest,table,field]. Optional baseline table + objective:{direction:min|max,per_row:expression} sums the same export/source formula for both versions. No code. Check units and scope separately.",
      "objects":"A source, B export, C actual comparisons. fields required. Optional inspect selects IDs. aliases map exported IDs to issued IDs. exclude maps issued IDs to reasons. register requires corresponding IDs. Use fh-cap objects --help for native rows.",
      "requirements":"Match id and plan fields (optional numeric, register and register_fields). Use a separate authority table (id,locator and optional register_required) and authority_fields to detect shared omissions. Source may have boolean applies plus exclusion, or ISO from/to with plan as_of. Use aliases for authorized output-to-original identity mappings.",
      "passages":"Use text:true on source/export. Bind passages:[{source:'para2',output:'L5',quote:'...',accepted:['...'],forbidden:['...']}]. Only exact literal alternatives; supply justified mappings. Locators: paraN, LN, pN.M or sheetN.xml!A1.",
      "balance":"Compare id, case (optional), x, force. Checks local forces, stations, resultant and moment. Plan transforms exported units: x_global=origin+axis*x (axis +/-1), F_global=sign*force (+/-1).",
      "windows":"Separate mandatory table id lists required activities. Source allowed id,start,end,rate (upper bound); export id,start,end,rate,resource (default id); totals id,volume. Consistent time/rate units. Shared outlets use export.pool and limits columns id,start,end,rate. Exclusive resource overlap is separate.",
      "cases":"Source id,zone,demand,capacity. Substitute intensity,width,span,factor for demand when applicable. Export id,ratio. Summary table id (=zone),peak,governing. Optional axes e.g. {direction:{left:1,right:-1}} multiplies demand for listed source arrays only, generating keys base|left etc.",
      "route":"Both tables id,start,end,class,x0,y0,z0,x1,y1,z1 for straight 3-D spans on shared stationing. Optional attributes and crossings table id,station,level,radius,minimum for vertical clearance.",
      "network":"Choose source_role assignment or edges. Source mandatory directed from,to. Export from,to with optional demand and capacity. List all permitted primary origins in seeds and all terminals in ends. Assignment origins must be seeds even without service. Declare permitted backups in alternates. Edge relays need not be seeds. Optional aliases for exported node names. Use require_edges:false only if alternative paths suffice. Service rows require from,to, optional alternates and outages as edge pairs.",
      "changes":"Source id,prior,revision and optional billable; links from,to; export id,revision, optional billable and checked_against map from each changed ancestor to its verified revision. Aliases map exported IDs to original ones."}
    if topic!="all" and topic not in schemas:raise ValueError()
    if topic!="all":return dict(detail=schemas[topic],**draft_plan(topic,[],[]))
    return dict(usage="fh-cap prove FILE PLAN.json. fh-cap prove --draft MODE SOURCE EXPORT [THIRD] reads headers, no execution. All table files workdir-relative; export.file must equal FILE. Use fh-cap prove MODE for details. Optional replay:true for bounded built-in rechecks against unchanged originals. XML element extracts attributes. Use source.also:[file,...] for additional identical layouts. units:{length:[mm,m]}; identity:[zone,tag]. Unknowns require investigation.",
        modes=list(schemas) if topic=="all" else schemas[topic],
        example=dict(mode="requirements",fields=["owner"],tables={"source":{"file":"issued.csv"},
            "export":{"file":"output/report.zip","members":["list.xlsx"],"sheet":"Orders","columns":{"id":"Tag","owner":"Name"}}}),
        tables="CSV/TSV headers, JSON row arrays with optional path list, XLSX named sheet/header row number (formula values unknown). Optional columns mapping and scale by field. For composite keys set identity to an ordered list of raw fields on each table (e.g. [package,tag]), omit id in columns. Per-field precision e.g. {station:{value:0.01,unit:m,basis:section}} only for comparisons. Hard limits unchanged. Use exact:true for JSON decimal strings. Reports prove only supplied comparisons. Check omitted scope and provenance separately.")

def position(token: str) -> int:
    if not re.fullmatch(r"[0-9]{1,7}", token):
        raise CommandError("INVALID_ARGUMENT", "Expected a nonnegative numeric cursor")
    return int(token)


def text_page(payload: str, offset: int) -> dict[str, Any]:
    if offset > len(payload):
        raise CommandError("INVALID_ARGUMENT", "Cursor is outside the encoded document")
    end = min(len(payload), offset + 500)
    return {"offset": offset, "text": payload[offset:end],
            "next_cursor": end if end < len(payload) else None}


async def dossier(session,query=None):
    try:
        src=Path(__file__).with_name("evidence_task.py").read_text("utf8")
        command=shlex.join(["python3","-I","-B","-c",src,json.dumps([str(session.workdir),query or []])])
        r=await asyncio.wait_for(session.exec(command,timeout_sec=6),7)
        if r["timed_out"] or r["exit_code"] or r["truncated"]:return None
        raw=r["output"]
        if raw.startswith('{"packed":'):
            import zlib
            stream=zlib.decompressobj()
            raw=stream.decompress(base64.b64decode(json.loads(raw)["packed"],validate=True),500000)
            if not stream.eof or stream.unused_data:return None
            raw=raw.decode()
        review2.protect(raw)
        return json.loads(raw)
    except (OSError,TimeoutError,ValueError,KeyError,taskbridge.TaskError,AttributeError):
        return None


def catalog(session):
    index=getattr(session,"_sources",None) or {}
    return [r for r in index.get("files",[])+index.get("deferred",[]) if review2.path_ok(r["path"])]


from investigator import Investigator,reader_command

class Management(Investigator):
    def __init__(self, session: taskbridge.Session, root: Path, *, vision: bool = False, provider: str = CHAT,
                 discovery: str = "both"):
        self.session = session
        self.root = root
        self.vision = vision
        self.images = Window()
        self.provider = get_provider(provider)
        self.discovery = discovery
        self.context = ContextView(root / "transcript.json", session.instruction, responses=provider == RESPONSES)
        self.servers = {spec["name"]: spec for spec in session.mcp_servers
                        if isinstance(spec.get("name"), str) and spec["name"]}
        self.catalogs: dict[str, tuple[taskbridge.MCPClient, dict[str, dict[str, Any]]]] = {}
        self.receipts: dict[str, str] = {}
        self.receipt_count = 0
        self.observations = {}
        self.app_receipts = []
        import state_evidence
        self.state_log=state_evidence.Ledger()
        self.trace_history = {}
        self.obligation_history = {}
        self.audit_history = {}
        self.book={};self.events=[];self.pinned=catalog(session);self.observed=set()
        self.adoption=dict(discovered=0,mapped=0,evidence=0,decision="unobserved",replayed=0,replay_deferred=0,replay_conflicts=0,replay_unknown=0,drafts=0,executed=0,conflicts=0,unknown=0,retested=0)
        self.audit_omitted = 0
        self.trace_omitted = 0
        self.serial = 0
        self.effect_pending = False
        self.uncertain_writes=set()

    def request_budget(self) -> int:
        left = self.deadline - asyncio.get_running_loop().time()
        if left <= 0:
            raise TimeoutError
        return ceil(left)

    async def dispatch(self, command: str, timeout: int) -> dict[str, Any] | None:
        if not RESERVED.match(command):
            if re.fullmatch(r"\s*cd\s+[^;&|\n]+\s*&&\s*fh-(?:cap|mcp|context)\b[^\n]*",command):
                return failure("INVALID_ARGUMENT","Use fh-cap list or another standalone management command. Paths are workdir-relative.")
            return None
        command=command.rstrip(" \t\r\n")
        self.effect_pending = False
        try:
            if "\n" in command or "\r" in command or len(command.encode()) > 96_000:
                raise CommandError("INVALID_ARGUMENT", "Use one standalone management command")
            lexer = shlex.shlex(command, posix=True, punctuation_chars="();<>|&")
            lexer.whitespace_split = True
            lexer.commenters = ""
            tokens = list(lexer)
            if any(re.fullmatch(r"[();<>|&]+", token) for token in tokens):
                raise CommandError("INVALID_ARGUMENT", "Send one management command at a time, e.g. fh-cap list audit")
            limit = min(timeout, 600)
            left = self.session.time_left()
            if left is not None:
                limit = min(limit, left)
            if limit <= 0:
                raise CommandError("BUDGET_EXHAUSTED", "No task time remains")
            self.deadline = asyncio.get_running_loop().time() + limit
            async with asyncio.timeout_at(self.deadline):
                result = await self.execute(tokens)
            return {"ok": True, **result}
        except (CommandError, ContextError) as exc:
            return failure(exc.code, str(exc), "unknown" if self.effect_pending else "no_commit")
        except TimeoutError:
            return failure("EFFECT_UNKNOWN" if self.effect_pending else "TIMEOUT",
                           "Management command timed out; no operation was replayed",
                           "unknown" if self.effect_pending else "no_commit")
        except (OSError, taskbridge.MCPError, taskbridge.TaskError):
            return failure("EFFECT_UNKNOWN" if self.effect_pending else "TASK_IO",
                           "Task request did not return a complete response",
                           "unknown" if self.effect_pending else "no_commit")
        except (TypeError, ValueError, RecursionError):
            return failure("INVALID_ARGUMENT", "Malformed or unencodable management data",
                           "unknown" if self.effect_pending else "no_commit")

    async def execute(self, tokens: list[str]) -> dict[str, Any]:
        if tokens[:2]==["fh-cap","basis"] and len(tokens)<=3:
            import assurance
            return await assurance.basis(self,position(tokens[2]) if len(tokens)>2 else 0)
        if tokens[:2]==["fh-cap","links"] and len(tokens)<=3:
            import assurance
            return await assurance.links(self,position(tokens[2]) if len(tokens)>2 else 0)
        if tokens[:2]==["fh-cap","risks"] and len(tokens)<=3:
            import assurance
            return assurance.risks(self,int(tokens[2]) if len(tokens)>2 else 0)
        if tokens[:2]==["fh-cap","objects"]:
            if tokens[2:] in ([],["--help"]):
                return dict(usage="fh-cap objects FILE [--offset N] [--page N] [--member NAME] [--find WORD] [--annotations]. PDF regions, DXF entities, IFC placements and explicit links, XLSX references. For scans use fh-cap sources --ocr.",
                   verify="fh-cap prove OUTPUT PLAN.json. mode objects compares only requested fields. For drawings set native:true plus optional where exact attributes, find, region [x,y,w,h], page, columns mapping. Use pinned SHA-256 to detect change. For straight DXF crossings set crossings_from_dxf:true with native assets and export tables filtered to segments in one frame. Source id=handle@1, fields layer,x,y. Check Z separately. For services see fh-cap prove network.",
                   example={"mode":"objects","fields":["layer"],"tables":{"source":{"file":"issued.csv"},"export":{"file":"result.dxf","native":True,"where":{"kind":"INSERT"},"columns":{"id":"block","layer":"layer"}}}})
            desc={"file":tokens[2]};it=iter(tokens[3:])
            for arg in it:
                if arg=="--annotations":desc["annotations"]=True
                elif arg in ("--page","--offset"):desc[arg[2:]]=position(next(it,""))
                elif arg=="--find":desc["find"]=next(it,"")[:120]
                elif arg=="--member":desc.setdefault("members",[]).append(next(it,""))
                else:raise ValueError()
            if not all(review2.path_ok(k) for k in [desc["file"],*desc.get("members",[])]):raise ValueError()
            from investigator import source_program
            src=source_program("capabilities/proof.py")+"\n"+(Path(__file__).parent/"capabilities/objects.py").read_text("utf8")
            src+="\nprint(json.dumps(view_records(*json.loads(sys.argv[1])),allow_nan=False))"
            try:
                result=await self.local_reader(src,[str(self.session.workdir),desc],min(45,self.request_budget()))
                review2.protect(encode(result))
                return result
            except (ValueError,KeyError,TypeError,TimeoutError):
                return dict(state="unknown",reason="Unsupported extraction, incomplete result or missing dependency. Read directly.")
        if tokens[:2]==["fh-cap","prove"]:
            if tokens[2:3]==["--draft"]:
                if len(tokens) not in (6,7) or tokens[3] not in HEADERS:raise CommandError("INVALID_ARGUMENT","fh-cap prove --draft MODE SOURCE EXPORT [THIRD]")
                from investigator import source_program
                src=source_program("capabilities/proof.py")+"\nprint(json.dumps(headers_only(*json.loads(sys.argv[1]))))"
                data=await self.local_reader(src,[str(self.session.workdir),tokens[4:]],min(self.request_budget(),12))
                review2.protect(encode(data))
                draft=draft_plan(tokens[3],tokens[4:],data)
                self.adoption["drafts"]+=1
                return draft
            if len(tokens)<=3 or tokens[2]=="--help":
                names=[k for k in tokens[2:] if k!="--help"]
                if len(names)>1 or names and names[0] not in HEADERS:
                    raise CommandError("INVALID_ARGUMENT","Use fh-cap prove --help or fh-cap prove MODE")
                result=proof_help(names[0] if names else "all")
                self.adoption["discovered"]+=1
                return result
            if len(tokens)!=4:raise ValueError()
            return await self.audit_file([tokens[2],"--proof",tokens[3]])
        if tokens[:2]==["fh-cap","audit"]:
            return await self.audit_file(tokens[2:])
        if tokens[:2]==["fh-cap","obligations"] and len(tokens)==3:
            if tokens[2]=="--help":
                return dict(usage="fh-cap obligations PLAN.json. Keep up to 40 key obligations in order. Provide exact source and output quotes. Optional at, member and PDF page. The plan stays in the project workspace. Compare later using same path. No user code executed.",
                    example={"obligations":[dict(id="capacity",source=dict(path="issue.txt",quote="maximum 10"),output=dict(path="export.csv",quote="load,9"),basis="rev2",unit="kW",tolerance=0,subject="pump",checker="verify.py",line=42,negative="excess",positive="boundary",after=[])]})
            return await self.obligations(tokens[2])
        if tokens[:2]==["fh-cap","sources"]:
            roots=catalog(self.session)
            if tokens[2:]==["--help"]:
                return dict(usage="fh-cap sources OFFSET | --all OFFSET | ID [--page N] [term] | --search 0 TERM across pinned files, all PDF pages | --next CURSOR | --ocr ID PAGE [x y width height] normalized. Partial is not absent. Inspect revisions and scans. fh-cap objects --help for native positions.")
            if tokens[2:3]==["--search"] and len(tokens)>=5:
                return await self.library(roots," ".join(tokens[4:]),position(tokens[3]))
            if len(tokens)==4 and tokens[2]=="--next":
                return await self.library(roots,"",cursor=tokens[3])
            if tokens[2:3]==["--ocr"] and len(tokens) in (5,9):
                row=next((x for x in roots if x['id']==tokens[3] and x.get('sha256')),None)
                if not row:raise ValueError()
                q=dict(id=row['id'],page=position(tokens[4]),find="",crop=list(map(float,tokens[5:])) or [0,0,1,1],ocr=True)
                r=await self.picture(row,q)
                r.pop('jpeg',None)
                return dict(original=row['path'],query=q,receipt=r,warning="OCR is not authoritative. Re-open original and compare.")
            if len(tokens)==4 and tokens[2]=="--all":
                return await dossier(self.session,{"offset":position(tokens[3])}) or dict(status="unknown")
            if not tokens[2:]:
                return dict(sources=[{k:x[k] for k in ("id","path","status")} for x in roots[:64]],next_cursor=64 if len(roots)>64 else None,
                            bounded=True,omitted=(getattr(self.session,"_sources",None) or {}).get("omitted"),
                            unindexed_examples=(getattr(self.session,"_sources",None) or {}).get("unindexed_examples",[]))
            if tokens[2].isdigit():
                i=int(tokens[2])
                return dict(partial=True,sources=roots[i:i+8],next_cursor=i+8 if i+8<len(roots) else None)
            q=next((x for x in roots if x["id"]==tokens[2] and "sha256" in x),None)
            if q:
                terms=tokens[3:];page=0
                if terms[:1]==["--page"]:
                    if len(terms)<2:raise ValueError()
                    page=position(terms[1]);terms=terms[2:]
                if terms and not page and q['path'].lower().endswith('.pdf'):
                    return await self.library([q]," ".join(terms))
                data=await dossier(self.session,[dict(q,page=page,find=" ".join(terms)[:120])])
                if data and data[0].get("matches"):self.observed.add(q["id"])
                return dict(partial=True,results=data)
            raise CommandError("NOT_FOUND","Index partial. Read source directly using Bash.")
        if tokens[:2] == ["fh-cap", "check"]:
            return await self.file_check(tokens[2:])
        if tokens[:2] == ["fh-cap", "checkpoint"]:
            guard = self.session.delivery
            if tokens[2:]==["--checked"] and hasattr(guard,"checked_view"):
                return await guard.checked_view()
            if getattr(guard,"review_hold",False) and tokens[2:]!=["--status"]:
                raise CommandError("REVIEW_HOLD","Pre-review backup is held")
            if tokens[2:] == ["--status"] and guard.mode in ("protect","feedback"):
                return dict(delivery=guard.checkpoint_status())
            if tokens[2:] == ["--clear"]:
                released=await guard.finish(False,explicit=True)
                guard.copies.clear()
                guard.names,guard.folders=[],[]
                return dict(delivery=released)
            if len(tokens) != 6 or tokens[2] != "--file" or tokens[4] != "--members-json":
                raise ValueError()
            return await guard.save(self.task_path(tokens[3]), json.loads(tokens[5]))
        if tokens[:2] == ["fh-cap", "list"] and len(tokens) in (2,3):
            groups = {
                "sources": ("Which originals, versions or exceptions govern?", ("sources", "obligations")),
                "calculations": ("Which design, balance, margin or quantity can fail?", ("prove", "engineering-audit", "engineering-calcs", "energy-balance", "design-review")),
                "files": ("Did the saved export preserve the result?", ("file-check", "inspect-files", "workbook-inspection")),
                "audit": ("Which objects, cases or dependencies were missed?", ("audit", "links", "basis", "prove", "obligations", "file-check")),
                "project": ("How can I protect a revision, inspect a drawing or confirm an action?", ("project",)),
            }
            if len(tokens)==3 and tokens[2] not in groups:raise ValueError()
            context = {"inspect": "fh-context inspect", "task_brief": "fh-context inspect --source task-brief"}
            if self.provider.name in (CHAT, RESPONSES):
                context["patch"] = "fh-context patch --file PATH"
            if self.vision:
                context["image"] = "fh-context attach-image --file PATH"
                context["batch"] = "fh-context attach-images PATH1 PATH2 ... (2 to 8 files, all or none)"
                context["recall"] = "fh-context recall-image SHA256 [--pair] [--revision HASH]"
            if self.provider.name == CHAT:
                context["output"] = "fh-context read-output SHA256 OFFSET"
            discovery = {"pages": "fh-mcp tools SERVICE [--cursor N]",
                         "search": "fh-mcp search SERVICE --query WORDS [--cursor N]"}
            mcp = ({"servers": "fh-mcp servers", "describe": "fh-mcp describe SERVICE TOOL [--cursor N]",
                    "call": "fh-mcp call SERVICE TOOL --args-file PATH", "result": "fh-mcp result REF --cursor N",
                    "compare": "fh-mcp compare WRITE_ID READ_ID --args-json '{\"id\":1,\"object_type\":\"record\",\"status\":\"sent\"}' (flat structured fields, same scope and id, annotated read only)",
                    **{key: value for key, value in discovery.items() if self.discovery in ("both", key)}}
                   if self.servers else {})
            delivery = getattr(self.session, "delivery", None)
            auto = getattr(delivery, "watch", None)
            menu = {"context": context, "mcp": mcp,
                    **({"delivery_status": "fh-cap checkpoint --status reports the saved revision, not live file state. "
                         "For optional atomic replacement, use fh-cap stage project then project.py publish SOURCE DEST "
                         "--base SHA. Verify content before publishing. Use checkpoint --clear before intentionally "
                         "removing members."} if getattr(delivery, "mode", None) == "feedback" else {}),
                    **({"automatic_checkpoint": "Declared delivery files are observed after Bash when time permits. Before intentional removal, "
                         "use fh-cap checkpoint --clear. An explicit checkpoint takes priority."}
                       if auto or getattr(delivery, "active", None) and delivery.automatic else {}),
                    "checkpoint": "Optional fh-cap checkpoint --file PATH.zip --members-json '[\"required.txt\"]' "
                    "for one complete ZIP in workdir (8 MiB). Repeat to update. On abnormal worker exit only, "
                    "restore if absent, corrupt or missing required members. fh-cap checkpoint --clear to disarm.",
                    "capabilities": [{"id":"prove","invocation":"fh-cap prove --help","scope":"Which cases, decisions, loads or dependencies do the saved files contradict?"},
                    {"id":"basis","invocation":"fh-cap basis 0","scope":"Which revision, exception, authority or application readback may change the decision? Read-only evidence, no new application calls."},
                    {"id":"links","invocation":"fh-cap links 0","scope":"Compare saved tables with original schedules, rates and references. No plan needed."},
                    {"id":"obligations","invocation":"fh-cap obligations --help","scope":"Source/output anchors, conflicting bases, checker lines and downstream changes"},
                    {"id":"audit","availability":"direct","scope":"Saved-file comparison, generated geometry and source/export/test populations. Run again after edits.",
                     "invocation":"fh-cap audit --help"},
                    {"id": "file-check", "availability": "direct",
                     "scope": "Read-only ZIP, DOCX amounts, CSV/JSON checks and linked evidence after changes",
                     "invocation": "fh-cap check --help"},
                    {"id":"engineering-audit","availability":"stageable",
                     "scope":"Loop hydraulics, dispatch/water/cost, load stages, voltage drop, takeoff, conditional records, polygon and choices. Supplied data only.",
                     "invocation":"fh-cap stage engineering-audit"},
                    {"id": "inspect-files", "availability": "stageable",
                     "scope": "Saved file or ZIP structure, optional prior version and IFC mesh contact comparison",
                     "invocation": "fh-cap stage inspect-files"},
                    {"id": "engineering-calcs", "availability": "stageable",
                    "tools": ["pipe_hydraulics", "beam_elastic_screen"],
                    "invocation": "fh-cap stage engineering-calcs"},
                    {"id": "workbook-inspection", "availability": "stageable", "scope": "workbook-structure",
                     "invocation": "fh-cap stage workbook-inspection"},
                    {"id": "energy-balance", "availability": "stageable", "scope": "power-duration-consistency",
                     "invocation": "fh-cap stage energy-balance"},
                    {"id": "project", "availability": "stageable", "scope": "document checkpoints, stale sources, atomic delivery, image and PDF regions",
                     "invocation": "fh-cap stage project"},
                    {"id": "design-review", "availability": "stageable", "scope": "parent quantities, finite options, uniform windows and box distances",
                     "invocation": "fh-cap stage design-review"}]}
            if len(tokens)==2:
                menu["groups"]={k:list(v[1]) for k,v in groups.items()}
                menu["filter"]="fh-cap list GROUP. Originals: fh-cap sources --help. Drawing identities: fh-cap objects --help."
                return menu
            group=tokens[2]
            if group=="project":
                menu["capabilities"]=[x for x in menu["capabilities"] if x["id"]=="project"]
                return menu
            tools=[x for x in menu["capabilities"] if x["id"] in groups[group][1]]
            if group in ("files","sources","audit"):
                tools.append(dict(id="objects",invocation="fh-cap objects --help",scope="Find drawing objects and compare originals, delivered identities and executed checks."))
            if group=="sources":
                tools.insert(0,dict(id="sources",invocation="fh-cap sources --help",
                                    scope="Browse pinned originals or the full live directory, investigate revisions and tail pages."))
            if group=="audit":
                tools.append(dict(id="trace",invocation="fh-cap check --trace-help",
                                  scope="Bind exact input, checker, output and dependent fields."))
            return dict(question=groups[group][0], capabilities=tools)
        if len(tokens) == 6 and tokens[:2] == ["fh-mcp", "compare"]:
            return self.compare(tokens[2], tokens[3], await self.arguments(tokens[4:]))
        if len(tokens) == 3 and tokens[:2] == ["fh-cap", "stage"] and tokens[2] in CAPABILITY_FILES:
            return await self.stage_capability(tokens[2])
        if tokens == ["fh-mcp", "servers"]:
            return self.store_or_return([{"name": name, "transport": spec.get("transport")}
                                         for name, spec in self.servers.items()])
        if len(tokens) in (3, 5) and tokens[:2] == ["fh-mcp", "result"]:
            ref = tokens[2]
            offset = self.cursor(tokens[3:])
            if ref not in self.receipts:
                raise CommandError("RESULT_EXPIRED", "Receipt is unavailable in this session")
            return {"result_ref": ref, **text_page(self.receipts[ref], offset)}
        if len(tokens) >= 3 and tokens[0] == "fh-mcp" and tokens[1] in {"tools", "search", "describe", "call"}:
            return await self.mcp(tokens[1], tokens[2], tokens[3:])
        if tokens[:2] == ["fh-context", "inspect"]:
            return self.inspect_context(tokens[2:])
        if tokens[:2] == ["fh-context", "read-output"] and len(tokens) == 4 and tokens[3].isdigit():
            data = json.loads((self.root / "transcript.json").read_bytes())
            page = read_output(data["items"], tokens[2], int(tokens[3]))
            if page is None:
                raise CommandError("NO_OUTPUT", "Result or page not found in the active task history")
            return page
        if tokens[:2] == ["fh-context", "attach-images"]:
            paths = tokens[2:]
            if not 2 <= len(paths) <= 8 or len(set(paths)) != len(paths):
                raise CommandError("INVALID_ARGUMENT", "Specify 2 to 8 distinct image paths")
            return await self.attach_image(paths[0], batch=paths)
        if len(tokens) == 4 and tokens[:3] == ["fh-context", "patch", "--file"]:
            return await self.patch_context(tokens[3])
        if tokens[:2] == ["fh-context", "recall-image"] and len(tokens) >= 3:
            opts = tokens[3:]
            pair = opts[:1] == ["--pair"]
            if pair:
                opts = opts[1:]
            if not opts or (len(opts) == 2 and opts[0] == "--revision"):
                return await self.attach_image(tokens[2], opts[1] if opts else None, recall=True, pair=pair)
        if tokens[:3] == ["fh-context", "attach-image", "--file"]:
            if len(tokens) == 4:
                return await self.attach_image(tokens[3])
            if len(tokens) == 6 and tokens[4] == "--revision":
                return await self.attach_image(tokens[3], tokens[5])
        raise CommandError("INVALID_ARGUMENT", "Use fh-cap list, fh-mcp servers, or fh-context inspect")

    def inspect_context(self, options: list[str]) -> dict[str, Any]:
        if self.session.cancelled.is_set():
            raise CommandError("CANCELLED", "The evaluator cancelled this task")
        selector = cursor = None
        if len(options) >= 2 and options[0] in {"--item", "--source"}:
            option, selector, *options = options
            if (option == "--item" and not ITEM_ID.fullmatch(selector)
                    or option == "--source" and selector != "task-brief"):
                raise CommandError("INVALID_ARGUMENT", "Expected an item ID or --source task-brief")
        if len(options) == 2 and options[0] == "--cursor":
            cursor = options[1]
        elif options:
            raise CommandError("INVALID_ARGUMENT", "Use fh-context inspect [--item ID | --source task-brief] [--cursor CURSOR]")
        return self.context.inspect(selector, cursor)

    async def patch_context(self, value: str) -> dict[str, Any]:
        if self.provider.name not in (CHAT, RESPONSES):
            raise CommandError("CONTEXT_PATCH_UNSUPPORTED", "Structured editing requires Chat or Responses history")
        if self.session.cancelled.is_set():
            raise CommandError("CANCELLED", "The evaluator cancelled this task")
        raw, _ = await self.read_task_snapshot(self.task_path(value), CONTEXT_PATCH_BYTES)
        try:
            document = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise CommandError("INVALID_PATCH", "Expected a UTF-8 JSON editing document") from exc
        return self.context.patch(document, self.session.cancelled.is_set)

    @staticmethod
    def cursor(args: list[str]) -> int:
        if not args:
            return 0
        if len(args) == 2 and args[0] == "--cursor":
            return position(args[1])
        raise CommandError("INVALID_ARGUMENT", "Expected --cursor N")

    def store_or_return(self, result: Any) -> dict[str, Any]:
        encoded = encode(result)
        size = len(encoded.encode())
        if size <= 2200:
            return {"result": result}
        if size > MAX_RECEIPT:
            raise CommandError("PAYLOAD_TOO_LARGE", "Complete result exceeds the one-megabyte receipt bound")
        if len(self.receipts) == 8:
            del self.receipts[next(iter(self.receipts))]
        self.receipt_count += 1
        ref = f"mcp-{self.receipt_count}"
        self.receipts[ref] = encoded
        return {"result_ref": ref, **text_page(encoded, 0)}

    async def catalog(self, name: str) -> tuple[taskbridge.MCPClient, dict[str, dict[str, Any]]]:
        if name in self.catalogs:
            return self.catalogs[name]
        spec = self.servers.get(name)
        if spec is None:
            raise CommandError("UNKNOWN_SERVICE", "Service is not declared in this task")
        if spec.get("transport") != "streamable-http" or not isinstance(spec.get("url"), str):
            raise CommandError("UNSUPPORTED_TRANSPORT", "Only declared Streamable HTTP services are supported")
        client = taskbridge.MCPClient(self.session, spec["url"], client="freehand-ple",
                                      timeout_sec=self.request_budget())
        await client.initialize()
        tools: dict[str, dict[str, Any]] = {}
        cursor = None
        seen = set()
        total_bytes = 0
        for _ in range(MAX_DISCOVERY_PAGES):
            client.timeout_sec = self.request_budget()
            page = await client.rpc("tools/list", {"cursor": cursor} if cursor else {})
            listed = page.get("tools")
            if not isinstance(listed, list):
                raise CommandError("MCP_ERROR", "Invalid tools/list response")
            for tool in listed:
                if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not tool["name"]:
                    raise CommandError("MCP_ERROR", "Invalid tool entry")
                key = tool["name"]
                total_bytes += len(encode(tool).encode())
                if key in tools or len(key.encode()) > 128 or len(tools) >= 512 or total_bytes > MAX_CATALOG_BYTES:
                    raise CommandError("MCP_ERROR", "Duplicate tool name or catalog bound exceeded")
                tools[key] = tool
            cursor = page.get("nextCursor")
            if not cursor:
                self.catalogs[name] = (client, tools)
                return client, tools
            if not isinstance(cursor, str) or cursor in seen:
                raise CommandError("MCP_ERROR", "Invalid or repeated service cursor")
            seen.add(cursor)
        raise CommandError("MCP_ERROR", "Catalog exceeds the discovery page bound")

    async def mcp(self, action: str, service: str, args: list[str]) -> dict[str, Any]:
        if (action == "search" and self.discovery == "pages") or (action == "tools" and self.discovery == "search"):
            raise CommandError("DISCOVERY_UNAVAILABLE", "Use the discovery capability listed by fh-cap list")
        client, tools = await self.catalog(service)
        if action == "search":
            if len(args) < 2 or args[0] != "--query" or len(args[1].encode()) > 256:
                raise CommandError("INVALID_ARGUMENT", "Expected --query WORDS [--cursor N]")
            terms = set(re.findall(r"[^\W_]+", args[1].casefold()))
            if not terms or len(terms) > 16:
                raise CommandError("INVALID_ARGUMENT", "Search requires 1 to 16 words")
            matches = []
            for name, tool in tools.items():
                names = set(re.findall(r"[^\W_]+", name.casefold()))
                schema = tool.get("inputSchema")
                properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
                fields = " ".join(properties) if isinstance(properties, dict) else ""
                text = f"{tool.get('title') or ''} {tool.get('description') or ''} {fields}"
                words = set(re.findall(r"[^\W_]+", text.casefold())) | names
                if terms <= words:
                    matches.append((-len(terms & names), name))
            ranked = {name: tools[name] for _, name in sorted(matches)}
            return {"matched": len(ranked), **self.tool_page(ranked, self.cursor(args[2:]))}
        if action == "tools":
            return self.tool_page(tools, self.cursor(args))
        if not args:
            raise CommandError("INVALID_ARGUMENT", "Expected a tool name")
        name, *opts = args
        if name not in tools:
            raise CommandError("UNKNOWN_TOOL", "Tool is not in the service catalog")
        if action == "describe":
            document = encode(tools[name])
            return {"schema_revision": sha256(document.encode()).hexdigest(),
                    **text_page(document, self.cursor(opts))}
        arguments = await self.arguments(opts)
        client.timeout_sec = self.request_budget()
        self.effect_pending = True
        annotations=tools[name].get("annotations") or {}
        readonly=isinstance(annotations,dict) and annotations.get("readOnlyHint") is True
        op=revision.stamp([service,name,arguments])
        if not readonly:
            if op in self.uncertain_writes:
                raise CommandError("PENDING_WRITE","Unresolved prior operation. Inspect the object via a read. Never resend an uncertain action.")
            self.uncertain_writes.add(op)
        self.serial+=1
        serial=self.serial
        result = await client.call_tool(name, arguments)
        if not any(key in result for key in ("content", "structuredContent", "isError")):
            raise CommandError("MCP_ERROR", "Invalid application response after dispatch")
        if not readonly and result.get("isError",False) is False:
            self.uncertain_writes.discard(op)
        observation = str(serial)
        fields = result.get("structuredContent")
        annotations = tools[name].get("annotations") or {}
        read_only = annotations.get("readOnlyHint") if isinstance(annotations, dict) else None
        try:
            self.state_log.record(serial,service,name,read_only,arguments,result)
        except (ValueError,TypeError,RecursionError,AttributeError):
            self.state_log.lost_write=True
        self.app_receipts.append(dict(seq=serial,service=service[:60],tool=name[:96],
            mode="read" if read_only is True else "write_possible" if read_only is False else "unclassified",
            status="error" if result.get("isError") else "replied"))
        self.app_receipts=self.app_receipts[-20:]
        if result.get("isError", False) is False and isinstance(fields, dict) and len(encode(fields).encode()) <= ARG_BYTES:
            if len(self.observations) >= 32:
                self.observations.pop(next(iter(self.observations)))
            self.observations[observation] = (serial, service, name, read_only, fields)
        return {"service": service, "tool": name, "observation_id": observation,
                "application_status": "error" if result.get("isError") else "ok",
                **({"warning":"Application reported an error. Check state independently. Do not replay an uncertain write."}
                   if result.get("isError") else {}),
                "effect": "unknown", **self.store_or_return(result)}

    def compare(self, first, later, expected):
        """Compare observed state only. No new call and no assertion of causality."""
        a, b = self.observations.get(first), self.observations.get(later)
        obj = expected.get("id")
        # A single remote endpoint can multiplex unrelated applications with overlapping IDs.
        scope = expected.get("object_type")
        if (not a or not b or a[0] >= b[0] or b[0] != self.serial or a[1] != b[1] or a[2] == b[2]
                or a[3] is not False or b[3] is not True or type(obj) not in (int, str) or obj == ""
                or not isinstance(scope, str) or not scope.strip() or a[4].get("object_type") != scope
                or b[4].get("object_type") != scope or len(expected) < 3
                or any(type(x) not in (int, str, bool) for x in expected.values())
                or any(encode(r[4].get("id")) != encode(obj) for r in (a,b))):
            raise CommandError("UNVERIFIED", "Need matched object and fresh structured readback")
        matched = all(encode(b[4].get(k)) == encode(v) for k,v in expected.items())
        fresh={k:b[4].get(k) for k in expected}
        wrong=[k for k,v in expected.items() if encode(fresh[k])!=encode(v)]
        self.app_receipts.append(dict(write=first,read=later,matched=matched,scope="selected_fields_only",
                fields=len(expected),differences=len(wrong),
                read_sha256=sha256(encode(fresh).encode()).hexdigest(),
                expected_sha256=sha256(encode(expected).encode()).hexdigest()))
        self.checked_app=(b[0],fresh)
        self.app_receipts=self.app_receipts[-20:]
        return {"service": b[1], "observations": [first, later], "matched": matched,
                "effect": "observed_state" if matched else "unknown", "engineering_correctness": "unknown",
                "expected_sha256": sha256(encode(expected).encode()).hexdigest()}

    @staticmethod
    def tool_page(tools: dict[str, dict[str, Any]], offset: int) -> dict[str, Any]:
        if offset > len(tools):
            raise CommandError("INVALID_ARGUMENT", "Cursor is outside the tool results")
        end = min(len(tools), offset + 4)
        return {"tools": [{"name": name, "summary": str(tools[name].get("description") or "")[:80]}
                          for name in list(tools)[offset:end]],
                "next_cursor": end if end < len(tools) else None}

    async def arguments(self, opts: list[str]) -> dict[str, Any]:
        if len(opts) != 2 or opts[0] not in ("--args-json", "--args-file"):
            raise CommandError("INVALID_ARGUMENT", "Use --args-json JSON or --args-file PATH")
        value = opts[1] if opts[0] == "--args-json" else await self.read_arguments(opts[1])
        if len(value.encode()) > ARG_BYTES:
            raise CommandError("PAYLOAD_TOO_LARGE", "Arguments exceed 48000 UTF-8 bytes")
        data = json.loads(value)
        if not isinstance(data, dict):
            raise CommandError("INVALID_ARGUMENT", "Arguments must be a JSON object")
        encode(data).encode()  # Reject nonfinite numbers and invalid Unicode before dispatch.
        return data

    def task_path(self, value: str) -> PurePosixPath:
        work = PurePosixPath(self.session.workdir)
        requested = work / value
        if (".." in requested.parts or "\x00" in value or not requested.is_absolute()
                or requested.anchor != "/" or not value or not any(
                    requested.is_relative_to(root) and requested != root
                    for root in (work, PurePosixPath(self.root.as_posix())))):
            raise CommandError("DENIED", "File must be under the task workdir or session scratch")
        return requested

    async def read_scoped_file(self, path: PurePosixPath, limit: int, *extra: str) -> str:
        command = shlex.join(["python3", "-c", READ_ARGUMENTS, str(path), str(limit), *extra])
        result = await self.session.exec(command, timeout_sec=self.request_budget())
        if result.get("truncated"):
            raise CommandError("TRUNCATED", "Task file was not read completely")
        code = result.get("exit_code")
        if code != 0:
            errors = {2: "NOT_FOUND", 3: "DENIED", 4: "PAYLOAD_TOO_LARGE"}
            raise CommandError(errors.get(code, "TASK_IO"), "Task could not read a bounded regular file")
        return result["output"].strip()

    async def read_arguments(self, value: str) -> str:
        encoded = await self.read_scoped_file(self.task_path(value), ARG_BYTES)
        return base64.b64decode(encoded, validate=True).decode()

    async def read_task_snapshot(self, source: PurePosixPath, limit: int) -> tuple[bytes, str]:
        scratch = f"/tmp/ple-read-{uuid4().hex}"
        try:
            expected = await self.read_scoped_file(source, limit, scratch)
            reply = await self.session.read_result(scratch)
            if reply.get("truncated"):
                raise CommandError("TRUNCATED", "The evaluator returned a truncated task file")
            if not reply.get("ok"):
                raise CommandError("TASK_IO", "The evaluator could not read the staged snapshot")
            raw = base64.b64decode(reply["content_b64"], validate=True)
        finally:
            with suppress(taskbridge.TaskError, taskbridge.Cancelled, TimeoutError):
                await asyncio.wait_for(self.session.exec(shlex.join(["rm", "-f", "--", scratch]), timeout_sec=1), 1)
        digest = sha256(raw).hexdigest()
        if len(raw) > limit or digest != expected:
            raise CommandError("TASK_IO", "Task snapshot exceeds its limit or failed hash verification")
        return raw, digest

    async def attach_image(self, value: str, revision: str | None = None, *, recall=False, pair=False, batch=None) -> dict[str, Any]:
        if not self.vision:
            raise CommandError("VISION_UNSUPPORTED", "This session was not declared image-capable")
        names = batch or [value]
        sources = [None if recall else self.task_path(path) for path in names]
        transcript = self.root / "transcript.json"
        original = transcript.read_bytes()
        original_revision = sha256(original).hexdigest()
        if revision is not None and revision != original_revision:
            raise CommandError("STALE_REVISION", "The requested context revision has changed")
        context = json.loads(original)
        items = context.get("items") if isinstance(context, dict) else None
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise CommandError("INVALID_CONTEXT", "Expected the native Freehand transcript format")
        window = Window()
        window.assets = self.images.assets.copy()
        receipts, retired = [], []
        for name, source in zip(names, sources):
            item, change = await self.prepare_image(name, source, window, items, recall, pair)
            receipts.append(item)
            retired.extend(change["offloaded"])
        if transcript.read_bytes() != original:
            raise CommandError("STALE_REVISION", "The transcript changed during attachment")
        if self.session.cancelled.is_set():
            raise CommandError("CANCELLED", "The evaluator cancelled before attaching the image")
        updated = write_json(transcript, context)
        self.images.assets = window.assets
        change.update(previous_image_bytes=receipts[0].get("initial_bytes"), offloaded=retired)
        for item in receipts:
            item.pop("initial_bytes")
        payload = {"files": receipts} if batch else receipts[0]
        return {"status": "attached", **payload, **change, "revision": sha256(updated).hexdigest()}

    async def prepare_image(self, value, source, window, items, recall, pair):
        if recall:
            saved = self.images.retrieve(value)
            if saved is None:
                raise CommandError("IMAGE_UNAVAILABLE", "Reattach the source from this task")
            name, raw = saved
            digest = value
        else:
            raw, digest = await self.read_task_snapshot(source, IMAGE_BYTES)
            name = source.name
        part = image_part(raw)
        if (not part or not (raw.startswith(b"\x89PNG\r\n\x1a\n") and raw.endswith(b"IEND\xaeB`\x82")
                            or raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9"))):
            raise CommandError("INVALID_IMAGE", "Expected a complete PNG or JPEG image")
        dimensions = image_size(image_payload(part))
        width, height = dimensions.get("w", 0), dimensions.get("h", 0)
        if not (1 <= width <= 4096 and 1 <= height <= 4096):
            raise CommandError("INVALID_IMAGE", "Image dimensions are unavailable or exceed 4096 pixels per side")
        change = window.prepare(items, self.provider, name, raw, digest, pair)
        if change is None:
            raise CommandError("PAYLOAD_TOO_LARGE", "Session image store full. Prefer smaller regions")
        if change["active_image_bytes"] > IMAGE_CONTEXT_BYTES:
            raise CommandError("PAYLOAD_TOO_LARGE", "Total encoded images in context exceed 12 MiB")
        window.assets[digest] = (name, raw)
        return dict(name=name, sha256=digest, bytes=len(raw), width=width, height=height,
                    initial_bytes=change["previous_image_bytes"]), change

    async def obligations(self,plan):
        root=Path(__file__).parent
        code=(root/"evidence_task.py").read_text("utf8").split('if __name__==')[0]
        code+=(root/"requirements_task.py").read_text("utf8")
        code+="\nprint(json.dumps(coverage(*sys.argv[1:])))"
        command=shlex.join(["python3","-I","-B","-c",code,str(self.session.workdir),plan])
        r=await self.session.exec(command,timeout_sec=min(8,self.request_budget()))
        if r["exit_code"] or r["timed_out"] or r["truncated"]:raise ValueError()
        reply=json.loads(r["output"])
        prior=self.obligation_history.get(plan)
        current={}
        affected=[]
        for key,row in reply["rows"].items():
            current[key]=row["version"]
            if prior and prior.get(key)!=row["version"]:row["attention"].append("version_change")
            if any(d in affected for d in row["after"]):row["attention"].append("dependency")
            if row["attention"]:affected.append(key)
        reply["removed"]=sorted((prior or {}).keys()-current.keys())
        reply["affected"]=affected
        reply["status"]="review" if affected or reply["removed"] else "anchors_only"
        if len(self.obligation_history)>=6 and plan not in self.obligation_history:
            raise ValueError("Too many plans")
        self.obligation_history.pop(plan,None)
        self.obligation_history[plan]=current
        return reply

    async def probe_audit(self,mode,plans):
        folder=Path(__file__).parent
        src=(folder/"evidence_task.py").read_text("utf8").split("if __name__")[0]
        if any("proof" in x for x in plans):
            src+=(folder/"capabilities"/"proof.py").read_text("utf8")+"\n"
            if mode=="inspect":src+=(folder/"capabilities/objects.py").read_text("utf8")+"\n"
        if not all("proof" in x for x in plans):
            src+=CAPABILITY_FILES["inspect-files"].read_text("utf8").split("if __name__")[0]
        src+=(folder/"witness_task.py").read_text("utf8")
        req=encode([str(self.session.workdir),mode,plans])
        if len(req.encode())>12000:raise ValueError()
        command=reader_command(src,req)
        r=await self.session.exec(command,timeout_sec=min(self.request_budget(),120) if mode=="inspect" else 5)
        if r["timed_out"] or r["exit_code"] or r["truncated"] or len(r["output"].encode())>20000:
            raise CommandError("INCOMPLETE","Check workdir-relative paths, file size, format and options. Use direct Bash if needed.")
        review2.protect(r["output"])
        return json.loads(r["output"],object_pairs_hook=review2.distinct)

    async def audit_file(self,args):
        if not args or args==["--help"]:
            return dict(usage="fh-cap audit FILE [--before PRIOR] [--coverage PLAN] [--mesh-mm TOL [--scope PLAN] [--express]] [--generated-by SCRIPT] [--run-check CHECKER.py]. Regular workdir-relative paths, 12 MiB each. Built-in checks by default. Last three detailed reports, plus unresolved history across plans. Rerun after changes.",
                coverage={"source":{"file":"issued.csv","id":"code"},"member":"export.csv","id":"code","compare":["zone"],
                    "checks":{"file":"retest.csv","id":"code","field":"result","pass":"ok"}},
                tradeoffs="Optional coverage.adopted is your ID list. For --before, coverage.objective={weight: issued column, quantity: output column, direction: min|max, unit: label} uses decimal strings and the same IDs. Arithmetic only. Verify weights and affected constraints separately.",
                execution="Only when explicitly requested, --run-check runs your read-only Python checker in a fresh task directory on snapshot copies. Arguments are FILE and PLAN. Include any additional relative input paths under dependencies in PLAN. Print fresh CSV/JSON on stdout per checks schema (checks.file is a virtual name); no previously saved result is loaded. No writes to services, no automatic reruns. Limit 25s and <2MiB. Snapshot separation is not a sandbox within the task.",
                note="Saved checks show reported values only. Source and check files relative to PLAN. Use reviewed:[IDs] instead of checks only for self-declared coverage. Keys and outcomes cannot establish test quality.",
                scope={"systems":[{"id":"service","members":["a","b"],"seeds":["a"],"terminals":["b"]}]},
                limits="Choose real inlet GUIDs and all required targets. Contact alone cannot establish a service connection. Naming a generator binds its bytes only.")
        spec={"final":args[0]}
        opts={"--proof":"proof","--before":"before","--coverage":"coverage","--mesh-mm":"mesh_mm","--scope":"scope","--generated-by":"generator","--run-check":"checker","--express":"express"}
        it=iter(args[1:])
        for flag in it:
            key=opts.get(flag)
            if not key or key in spec:raise ValueError()
            spec[key]=True if key=="express" else next(it,None)
            if key=="mesh_mm" and spec[key]:spec[key]=float(spec[key])
        for k,v in spec.items():
            if k=="mesh_mm":
                if not v or not 0<v<100000:raise ValueError()
            elif k!="express" and (not review2.path_ok(v) or PurePosixPath(v).as_posix()!=v):
                raise ValueError()
        if spec.get("proof") and set(spec)!={"proof","final"}:raise ValueError()
        if spec.get("generator")==spec["final"]:raise ValueError()
        if spec.get("checker"):
            if (not spec["checker"].endswith(".py") or spec["checker"] in (spec["final"],spec.get("generator"))
                    or not spec.get("coverage") or self.request_budget()<3):raise ValueError()
            self.effect_pending=True
        if (spec.get("scope") or spec.get("express")) and not spec.get("mesh_mm"):raise ValueError()
        observed=getattr(self,"generations",{}).get((spec.get("generator"),spec["final"]))
        if observed and observed["inputs"]:spec["generation_inputs"]=sorted(observed["inputs"])
        key=encode(dict(sorted(spec.items())))
        previous=self.book.get(key)
        self.audit_history.pop(key,None)
        if len(self.audit_history)>=3:
            self.audit_omitted+=1
            self.audit_history.pop(next(iter(self.audit_history)))
        self.audit_history[key]=(spec,None)
        revision.remember(self,key,spec,None)
        try:
            data=await self.probe_audit("inspect",[spec])
        except CommandError as exc:
            if "proof" in spec and exc.code=="INCOMPLETE":
                self.adoption["unknown"]+=1
                return dict(registered=False,verification="unknown",reason=str(exc),
                            scope="No comparison. Resolve missing or ambiguous inputs before relying on this check.")
            raise
        if data["inputs"].get(spec["final"])!=data["result"]["sha256"]:raise ValueError()
        if spec.get("checker"):
            if not data.get("execution") or data["execution"]["exit_code"]!=0:raise ValueError()
            data["execution"]["id"]=uuid4().hex
        if observed:data["generation"]=observed
        self.audit_history[key]=(spec,data)
        revision.remember(self,key,spec,data)
        bound=data["result"].get("coverage",{})
        if bound.get("objective"):
            bound["objective"]["checks"]="fresh_run" if data.get("execution") else "unconfirmed"
        probe=data["result"].get("proof",{})
        if probe:
            for row in probe.get("lineage",{}).values():
                row["pinned_original"]=any(x.get("path")==row["file"] and x.get("sha256")==row["sha256"] for x in self.pinned)
            self.adoption["executed"]+=1
            self.adoption["conflicts"]+=int(bool(probe.get("conflicts")))
            self.adoption["unknown"]+=int(bool(probe.get("unknown")))
            if previous and previous[1] and previous[1]["inputs"].get(spec["final"])!=data["inputs"][spec["final"]]:
                self.adoption["retested"]+=1
        if probe.get("checks") and not probe.get("unknown"):
            self.adoption["mapped"]+=1
            self.adoption["evidence"]+=1
        retained=None
        guard=getattr(self.session,"delivery",None)
        if (hasattr(guard,"retain") and self.request_budget()>6 and not self.uncertain_writes and
            (probe.get("checks") or data.get("execution") and data["result"].get("coverage",{}).get("binding")=="source_and_delivery")):
            versions={k:data["inputs"][k] for k in revision.outputs(spec,data)}
            stamp=revision.stamp([self.events[-1]["basis_stamp"],self.serial,
                {k:[o["ids"],o["fields"]] for k,o in probe.get("objects",{}).items()}])
            clean=not (probe.get("unknown") or data["result"].get("flagged") or data["result"].get("regressions")
                       or data["result"].get("coverage",{}).get("attention"))
            retained=await guard.retain(revision.stamp(key),stamp,versions,clean,
                bool(probe.get("conflicts") and not probe.get("unknown")))
        return dict(audit=data["result"],registered=True,execution=data.get("execution"),retention=retained,
                    test_evidence="built_in_recalculation" if spec.get("proof") else "fresh_stdout" if spec.get("checker") else "observation_only",
                    scope="Evidence on these bytes only. Reconcile untested objects and check eligibility independently.")

    async def parts(self,inv):
        if not inv:return {}
        try:
            return await self.probe_audit("parts",[dict(final=k,sha=v["sha256"]) for k,v in inv.items()])
        except (CommandError,ValueError,TypeError,KeyError,OSError,TimeoutError,taskbridge.TaskError):
            return {}

    async def final_scope(self,inv,rerun=False):
        # Recompute only explicit opt-in bundled comparisons, never model programs.
        # The plan and all originals must still match. Budget at most three automatic plans.
        queue=[];attempts=stale=completed=0
        if rerun:
            parts=await self.parts(inv) if self.book else {}
            queue=revision.priorities(self.book,inv,parts)
            for rank,key,s,d in queue:
                if attempts>=3 or self.request_budget()<10:break
                try:
                    now,=await self.probe_audit("fingerprints",[s])
                    outputs=revision.outputs(s,d)
                    if (not now or now.keys()!=d["inputs"].keys()
                        or any(now[k]!=v for k,v in d["inputs"].items() if k not in outputs)
                        or any(now[k]!=d["inputs"][k] and now[k]!=inv.get(k,{}).get("sha256") for k in outputs)
                        or now[s["final"]]!=inv.get(s["final"],{}).get("sha256")):
                        stale+=1
                        continue
                    attempts+=1
                    revision.remember(self,key,s,None)
                    self.audit_history.pop(key,None)
                    new=await asyncio.wait_for(self.probe_audit("inspect",[s]),8)
                    if new["inputs"]!=now:continue
                    revision.remember(self,key,s,new)
                    completed+=1
                    v=new["result"].get("proof",{})
                    self.adoption["replay_conflicts"]+=int(bool(v.get("conflicts")))
                    self.adoption["replay_unknown"]+=int(bool(v.get("unknown")))
                    if len(self.audit_history)>=3:
                        self.audit_history.pop(next(iter(self.audit_history)));self.audit_omitted+=1
                    self.audit_history[key]=(s,new)
                except (CommandError,ValueError,TypeError,KeyError,OSError,TimeoutError,taskbridge.TaskError):
                    continue
            self.adoption["replayed"]+=completed
            self.adoption["replay_deferred"]+=len(queue)-completed
        groups=list(self.book.values())
        rows=[]
        for i in range(0,len(groups),3):
            rows.extend(await self.validate_audits(inv,[(s,d) for s,d,e in groups[i:i+3]]))
        self.gate_rows=rows
        after=await self.parts(inv) if groups else {}
        if getattr(self,"base_serial",self.serial)!=self.serial or self.uncertain_writes:
            # An application transition needs its own observed-state evidence.
            # Never infer it from successful file probes.
            after={}
        scope=revision.result(groups,getattr(self,"cut",len(self.events)),getattr(self,"start_parts",{}),
                               after,rows,getattr(self,"overflow",False),self.events)
        scope["replay"]=dict(eligible=len(queue),attempts=attempts,completed=completed,
                             stale=stale,deferred=len(queue)-stale-completed)
        return scope

    async def validate_audits(self,inv,tracked=None):
        latest=tracked is None
        if latest:tracked=list(getattr(self,"audit_history",{}).values())
        if not tracked:return []
        out=[]
        try:
            fresh=await self.probe_audit("fingerprints",[s for s,d in tracked])
            if not isinstance(fresh,list) or len(fresh)!=len(tracked):raise ValueError()
        except (CommandError,ValueError,TypeError,KeyError,OSError,TimeoutError,taskbridge.TaskError):
            fresh=[None]*len(tracked)
        for (s,data),now in zip(tracked,fresh):
            target=s.get("generator",s["final"])
            entry=dict(status="unknown",target=target,inspected=s["final"])
            out.append(entry)
            if not data or not isinstance(now,dict) or not now.get(target):continue
            if now!=data["inputs"] or now[target]!=inv.get(target,{}).get("sha256"):
                entry["reason"]="changed_or_not_in_delivery"
                continue
            r=data["result"]
            if "generator" in s:
                stamp=data.get("generation")
                live=getattr(self,"generations",{}).get((target,s["final"]))
                observed=bool(stamp and stamp==live and stamp["state"]=="content_changed" and
                    stamp["script"]==now[target] and stamp["model"]==now[s["final"]]==r.get("sha256") and
                    all(now.get(k)==v for k,v in stamp["inputs"].items()))
                entry.update(generator_sha256=now[target],observed_generation=observed,relation=(
                    "Observed output change, matching script and declared inputs. Implicit reads unverified." if observed
                    else "Co-existing files only. Regeneration and provenance unproven."))
                if observed:entry.update(generation_turn=stamp["turn"],observed_inputs=len(stamp["inputs"]))
            mesh=r.get("mesh",{})
            attention=(r["flagged"] or r["regressions"] or r.get("coverage",{}).get("attention") or
                       mesh.get("incomplete") or mesh.get("unique_pairs") or mesh.get("keepouts") or mesh.get("express_errors")
                       or mesh.get("candidate_gap",{}).get("outside_scope") or mesh.get("unassigned")
                       or mesh.get("ports",{}).get("inspect") or mesh.get("totals",{}).get("group_alerts") or mesh.get("totals",{}).get("scope_alerts"))
            uncertain=(r.get("proof",{}).get("unknown") or mesh.get("ports",{}).get("unknown") or mesh.get("totals",{}).get("unknown") or r.get("workbooks",{}).get("unresolved"))
            fresh_check=bool(s.get("checker") and data.get("execution") and
                             r.get("coverage",{}).get("binding")=="source_and_delivery")
            fresh_check=fresh_check or bool(r.get("proof",{}).get("checks"))
            verification="review" if attention else "consistent_in_scope" if fresh_check and not uncertain else "unknown"
            entry.update(status="review" if attention else "unknown" if uncertain else "observed",report=r,
                verification=verification,execution=data.get("execution"),inputs=len(now))
            if s.get("coverage") and not fresh_check and not attention:
                entry["reason"]="Result not proven from this run; only reported fields observed."
        if latest and getattr(self,"audit_omitted",0):out.append(dict(status="unknown",omitted=self.audit_omitted))
        return out

    async def revalidate(self):
        # Only replay the bundled, read-only fact probe. Never execute user programs or application calls.
        out=[]
        if self.obligation_history:
            path=next(reversed(self.obligation_history))
            r=await self.dispatch("fh-cap obligations "+shlex.quote(path),7)
            if r.get("ok"):
                out.append({k:r[k] for k in ("status","removed","affected")})
            else:out.append(dict(status="unknown"))
            if len(self.obligation_history)>1:out.append(dict(status="unknown",omitted=len(self.obligation_history)-1))
        for path in list(self.trace_history)[-3:]:
            try:
                r=await self.dispatch("fh-cap check --trace "+shlex.quote(path),6)
                z=r["report"]
                out.append({k:z[k] for k in ("status","changed","unresolved","removed","unmapped","downstream","tests") if k in z})
            except (AttributeError,KeyError,TypeError,ValueError,TimeoutError,taskbridge.TaskError):
                out.append({"status":"unknown"})
        omitted=max(len(self.trace_history)-3,0)+getattr(self,"trace_omitted",0)
        if omitted:out.append(dict(status="unknown",omitted=omitted))
        return out

    async def gather(self,files):
        result=await self.review_material(files)
        result["traces"]=await self.revalidate()
        inv=result.get("inventory",{})
        result["audits"]=await self.validate_audits(inv)
        if any(d and d["result"].get("proof",{}).get("replay") is True for s,d,e in self.book.values()) and (self.session.time_left() or 0)>60:
            self.deadline=asyncio.get_running_loop().time()+30
            await self.final_scope(inv,True)
            result["audits"]=await self.validate_audits(inv)
        self.cut=len(self.events)
        self.start_parts=await self.parts(inv) if inv else {}
        if len(self.book)>len(self.audit_history) or self.book and any(
            not any(e["scope"].get(k,{}).get("closed") for _,_,e in self.book.values())
            for k in self.start_parts):
            result["prior_checks"]=await self.final_scope(inv)
        self.base_inventory=inv
        self.base_serial=self.serial
        source=catalog(self.session)
        pool=[x for x in source if x.get("sha256") and x["path"] not in inv]
        pool.sort(key=lambda x: (x.get("status")=="unread",not x.get("signals")))
        self.pool={x["id"]:x for x in pool[:240]}
        for k,(name,x) in enumerate(inv.items()):
            if x.get("sha256"):
                self.pool["F"+str(k)]=dict(id="F"+str(k),path=name,sha256=x["sha256"])
        if hasattr(self,"checked_app") and self.checked_app[0]==self.serial:
            fields=self.checked_app[1]
            self.pool["R0"]=dict(id="R0",path="latest-checked-read-receipt",
                signals=[["fields",list(fields)[:16]]],sha256=sha256(encode(fields).encode()).hexdigest())
        recent=self.observations.get(str(self.serial))
        if recent and recent[3] is True:
            fields=recent[4]
            self.pool["R1"]=dict(id="R1",path="annotated-read/"+recent[2][:50],
                signals=[["fields",list(fields)[:16]]],sha256=sha256(encode(fields).encode()).hexdigest())
        if self.pool:
            # Keep file IDs queryable even if a long path or a cue would otherwise
            # consume the entire packet. Always present outputs and app state first.
            order=sorted(self.pool.values(),key=lambda x:x["id"][0])
            def short(x,width):
                path=x["path"];parts=path.split("/")
                for i in range(1,len(parts)+1):
                    s="/".join(parts[-i:])
                    if sum(v["path"].endswith(s) for v in order)==1:break
                if len(s)<=width:return s
                peers=[v["path"] for v in order if v is not x and v["path"].endswith(parts[-1])]
                # Anchor the slice on a difference, not a shared extension.
                start=max((len(__import__("os").path.commonprefix([path,y])) for y in peers),default=0)
                s=path[max(0,start-2):] if peers else s
                return s[:width//2]+"~"+s[-(width-width//2-1):]
            result["directory"]=[[x["id"],x["path"],x.get("signals",[])[:1]] for x in order]
            if len(encode(result["directory"]).encode())>2300:
                for width in (48,32,24,18,12,7,4):
                    result["directory"]=[[x["id"],short(x,width)] for x in order]
                    if len(encode(result["directory"]).encode())<=3700:break
                if len(encode(result["directory"]).encode())>3700:
                    result["directory"]=" | ".join(x["id"]+" "+short(x,6).encode()[-6:].decode(errors="ignore") for x in order)
            # No full-text claim for hashed but unparsed files.
            result["source_scope"]=dict(leads=[[x["id"],x.get("related"),x.get("edge",[])[:1]] for x in pool if x.get("related") or x.get("edge")][:6],pinned=len(pool),skipped=len(source)-len(pool)-sum(x["path"] in inv for x in source),
                deferred=sum(x["status"]=="deferred" for x in pool),limited=bool((getattr(self.session,"_sources",None) or {}).get("scan_limit")))
        return result

    async def investigate(self,qs):
        # IDs must come from the pre-solver index or a captured output. The model supplies no file path.
        critique.queries(qs)
        q=[dict(self.pool.get(x["id"],dict(id=x["id"],path="",missing=True)),find=x["find"],page=x["page"],member=x.get("member"))
           if x["id"]!="SALL" else dict(id="SALL",path="") for x in qs]
        def full(x,v):
            return x["path"].lower().endswith(".pdf") and v["find"] and not v["page"] and not v.get("member")
        requests=[x for x,v in zip(q,qs) if not x.get("missing") and x["id"]!="SALL" and not x["id"].startswith("R") and not {"crop","proof","native","expand"}.intersection(v) and not full(x,v)]
        data=await dossier(self.session,requests) if requests else []
        if data is None:return None
        it=iter(data)
        results=[]
        for x,v in zip(q,qs):
            if x.get("missing"):
                results.append(dict(id=x["id"],status="missing_id",matches=[]))
                continue
            if "proof" in v:
                results.append(await self.calculate(v))
                continue
            if "expand" in v or "native" in v:
                try:
                    async with asyncio.timeout(26):
                        results.append(await self.expanded(v))
                except TimeoutError:
                    results.append(dict(id=x["id"],status="incomplete",matches=[]))
                continue
            if x["id"]=="SALL":
                results.append(await self.library_leads(v["find"]))
                continue
            if "crop" in v:
                frame=await self.picture(x,v)
                if not hasattr(self,"image_states"):self.image_states={}
                self.image_states.setdefault(encode(v),frame.get("status"))
                results.append(frame)
                continue
            if full(x,v):
                item=await self.by_term(x,v)
                if "calc" in v and item.get("matches"):critique.arithmetic(item,v)
                results.append(item)
                continue
            if not x["id"].startswith("R"):
                item=next(it)
                if "calc" in v:critique.arithmetic(item,v)
                results.append(item)
                continue
            if x["id"]=="R1":
                seq,_,_,hint,fields=self.observations[str(self.serial)]
                if hint is not True:raise ValueError()
            else:seq,fields=self.checked_app
            if seq!=self.serial or sha256(encode(fields).encode()).hexdigest()!=x["sha256"]:
                raise ValueError("receipt changed")
            hits=[[k,encode(v)[:220]] for k,v in fields.items() if x["find"] in ("",k) and type(v) in (int,str,bool)]
            review2.protect(encode(hits))
            results.append(dict(id=x["id"],status="partial",sha256=x["sha256"],matches=hits[:8]))
        return results

    async def recheck(self):
        inv=self.base_inventory
        if hasattr(self,"base_serial") and self.base_serial!=self.serial:
            # A new read or possible side effect can invalidate the earlier business scope.
            self.session._review_app_status="unconfirmed"
        fresh=(await self.review_material(list(inv))).get("inventory",{})
        if not inv or set(inv)!=set(fresh):return dict(state="application_changed" if getattr(self.session,"_review_app_status","") else "unknown")
        if any(not x.get("sha256") for x in [*inv.values(),*fresh.values()]):return dict(state="unknown")
        changed=[k for k in inv if inv[k]["sha256"]!=fresh[k]["sha256"]]
        # Any chosen source must still agree with the source version used for the critique.
        if hasattr(self,"preview_source"):
            w=self.preview_source
            seen=await dossier(self.session,[dict(w,find="",page=1)])
            if not seen or seen[0].get("sha256")!=w["sha256"]:return dict(state="source_changed")
        source=[x for x in getattr(self,"queried",[]) if x["id"].startswith("S")]
        if source:
            seen=await self.investigate(source)
            if not seen or len(seen)!=len(source):return dict(state="source_changed")
            for q,item in zip(source,seen):
                if item.get("status")=="partial":continue
                # A render failure was explicitly uncitable on the first pass. Verify
                # exactly the same absence against the same original before continuing.
                if ("crop" in q and self.image_states.get(encode(q))=="visual_unavailable"
                    and item==dict(id=q["id"],sha256=self.pool[q["id"]]["sha256"],status="visual_unavailable",matches=[])):
                    continue
                return dict(state="source_changed")
        tests=await self.revalidate()
        tests.extend(await self.replay_calculations(fresh))
        self.deadline=asyncio.get_running_loop().time()+min(30,self.session.time_left() or 1)
        coverage=await self.final_scope(fresh,True)
        for r in await self.validate_audits(fresh):
            tests.append(dict(status=r.get("verification","unknown"),kind="audit",observation=r["status"]))
        self.session._review_tests=tests
        return dict(state="application_changed" if getattr(self.session,"_review_app_status","") else ("changed" if changed else "same"),tests=tests,coverage=coverage,
                    before=[inv[k]["sha256"] for k in changed],after=[fresh[k]["sha256"] for k in changed])

    async def review_material(self,files=()):
        # Worker-only internal request. Only a declared target or explicitly selected file is opened.
        guard = getattr(self.session, "delivery", None)
        target = ""
        if guard and (guard.active or guard.watch):
            p = guard.active[0] if guard.active else guard.watch
            target = str(PurePosixPath(p).relative_to(self.session.workdir))
        targets=[target] if target else []
        if guard and hasattr(guard,"paths"):
            targets.extend(k for k in guard.paths() if k not in targets and review2.path_ok(k))
        for name in (files[:4] if str(self.session.workdir) != "/" else ()):
            path=PurePosixPath(name)
            if path.is_absolute():
                if not path.is_relative_to(self.session.workdir):continue
                path=path.relative_to(self.session.workdir)
            if (str(path) not in targets and review2.path_ok(str(path))
                and path.suffix.lower() in {'.docx','.pdf','.xlsx','.csv','.zip','.md','.ifc','.py','.ics','.json','.txt','.dxf','.tsv'}
                and not any(p.startswith('.') for p in path.parts)):
                targets.append(str(path))
        args=getattr(self, "review_args", [])
        if not targets and not args:
            return {}
        code = CALCULATOR.with_name("file_check.py").read_text(encoding="utf-8").split('if __name__ == "__main__":')[0]
        code += Path(review2.__file__).read_text(encoding="utf-8") + "\n"
        # Bundle trusted read-only structure and workbook probes under a separate local namespace.
        import textwrap
        lib=CAPABILITY_FILES["inspect-files"].read_text("utf8").split("def topology(")[0]
        code+="\ndef audited_parts(name,data):\n"+textwrap.indent(lib,"    ")+"\n    return profile(name,data)\n"
        code += Path(__file__).with_name("review_task.py").read_text(encoding="utf-8") + """
work, scratch, target = sys.argv[1:4]
read = lambda name: read_regular(name, work, scratch)
try:
    facts = collect(sys.argv[5:],read,sys.modules[__name__]) if len(sys.argv)>4 else {}
except Exception:
    facts={}
summary={}
for filename in json.loads(target):
    item=snapshot(read,filename)
    if len(encode({**summary,**item}).encode())<5400:summary.update(item)
    elif filename in item:summary[filename]={"state":"excerpt_omitted","sha256":item[filename].get("sha256")}
print(encode(dict(packet=facts.get("packet"), inventory=summary)))
"""
        cmd = shlex.join(["python3","-I","-B","-c",code,str(self.session.workdir),str(self.root),encode(targets),*args])
        r = await self.session.exec(cmd,timeout_sec=15)
        if r.get("exit_code") or r.get("truncated") or r.get("timed_out") or len(r.get("output","").encode())>24000:
            return {}
        data=json.loads(r["output"])
        if data.get("packet"):review2.validate(data["packet"])
        return data

    async def file_check(self, args: list[str]) -> dict[str, Any]:
        if args == ["--peer-help"]:
            return {"mode":"help","usage":"Select evidence for independent final review, no model call here. "
                    "fh-cap check --peer SOURCE RESULT [QUESTION] or fh-cap check --peer plan.json. "
                    "Relative task files, ZIP!member, short text, XML/DOCX paragraphs, CSV/JSON fields. Up to 12 items and 16 KiB.",
                    "example":{"sources":[{"file":"scope.txt","find":"limit"}],
                               "artifacts":[{"file":"record.csv","where":{"id":"1"},"field":"value"}]}}
        if args == ["--trace-help"]:
            return {"mode": "help", "examples": [
                "fh-cap check --trace plan.json",
                {"facts": {"actual": {"file": "package.zip!data.csv", "where": {"id": "X"}, "field": "value"},
                           "limit": {"file": "issued.xlsx", "part": 1, "cell": "C8"},
                           "basis": {"file": "brief.md", "find": "unique phrase"},
                           "decision": {"file": "report.docx", "find": "unique phrase"}},
                 "tests": {"size": {"left": "actual", "op": "le", "right": "limit"},
                           "eligibility": {"left": "basis", "op": "review", "right": "decision", "after": ["size"]}},
                 "question": "What could invalidate this decision?"}],
                "dependencies": {"obligations":["size","eligibility"],"bindings":{"size":{"source":"issued.xlsx","output":"package.zip","generator":"model.py","checker":"checks.py","parameters":"assumptions.json"}}},
                "version_note":"Optional. Changes invalidate affected checks. Dependencies are fingerprinted, never executed. Missing tests and roles require review.",
                "usage": "Make a JSON plan in scratch. Reference original and delivered facts. Select a unique row "
                         "by exact string filters (also data.json#table), a raw XLSX cell by XML sheet part, or "
                         "one text line or DOCX paragraph by literal phrase. No OCR, PDF, formulas or unit conversion. "
                         "eq, le, ge compare plain decimals. Optional times names a multiplier fact for the left value. "
                         "Optional units lists two unit fact IDs. same compares literal text. review leaves judgment open. "
                         "Optional aggregate=sum on a table fact sums matching rows, including duplicates. "
                         "On a single observation number_before selects a plain decimal word before a unique "
                         "literal (optionally after_text narrows the search). Check the returned context. "
                         "Put prerequisites first. Repeat the same plan path after a change for affected tests. "
                         "Only selected facts are tracked. Check source coverage separately."}
        if not args or args == ["--help"]:
            return {"mode": "help", "examples": [
                "fh-cap check --trace-help",
                "fh-cap check memo.docx",
                "fh-cap check package.zip",
                "fh-cap check source.csv package.zip!report.csv --by id,phase --value total=amount --sum right",
                "fh-cap check a.csv b.csv --by id --value units --scope original.csv --scope-key tag",
                "fh-cap check data.json#items plan.csv --by @key=id --value material.cost=cost --tol 0.01",
                "fh-cap check plan.csv plan.csv --by id --value rate --left phase=A --right phase=B --expect changed"],
                "usage": "One file lists ZIP members, previews CSV/JSON keys or checks DOCX quantity x USD rate. "
                         "Two tables: --by k[,k] --value field. Map names with left=right. "
                         "Optional --scope FILE --scope-key fields checks both against an independent key set. "
                         "Optional repeated filters --left field=value, --right field=value. "
                         "--sum left|right|both groups repeated keys. Compare left times --factor N to right "
                         "with --expect equal|le|ge|changed and absolute --tol N. Confirm units and sources. "
                         "Paths relative to task workdir, #field for JSON, !member for ZIP. No files modified."}
        if len(args) > 48 or sum(len(a.encode()) for a in args) > 4096:
            raise CommandError("INVALID_ARGUMENT", "Shorten arguments and use fh-cap check --help")
        if self.session.cancelled.is_set():
            raise CommandError("CANCELLED", "Check cancelled")
        code = CALCULATOR.with_name("file_check.py").read_text(encoding="utf-8")
        peer = args[:1] == ["--peer"]
        if peer:
            code = code.split('if __name__ == "__main__":')[0] + Path(review2.__file__).read_text(encoding="utf-8") + """
work, scratch = sys.argv[1:3]
data = collect(sys.argv[4:], lambda path: read_regular(path, work, scratch), sys.modules[__name__])
print(encode(data))
"""
        command = shlex.join(["python3", "-I", "-B", "-c", code,
                              str(self.session.workdir), self.root.as_posix(), *args])
        reply = await self.session.exec(command, timeout_sec=min(25, self.request_budget()))
        if reply.get("timed_out"):
            raise CommandError("TIMEOUT", "Check timed out")
        if self.session.cancelled.is_set():
            raise CommandError("CANCELLED", "Check cancelled")
        raw = reply.get("output", "")
        if reply.get("exit_code") != 0 or reply.get("truncated") or len(raw.encode()) > (18000 if peer else 8192):
            raise CommandError("TASK_IO", "Incomplete check, narrow the inputs or see fh-cap check --help")
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise CommandError("TASK_IO", "Invalid check response")
        if "invalid" in result:
            raise CommandError("INVALID_ARGUMENT", str(result["invalid"])[:180])
        if peer:
            if result.get("mode") != "peer" or result.get("status") != "unverified":
                raise CommandError("TASK_IO","Invalid review evidence")
            self.review_args=list(args)
            return dict(mode="peer",status="selected",excerpts=len(review2.validate(result["packet"])["excerpts"]),
                        note="No model called. Will re-read on first finish if independent review is enabled.")
        if result.get("mode") not in ("amounts", "inventory", "compare", "trace") or result.get("status") not in (
                "inventory", "unverified", "consistent_in_scope", "review"):
            raise CommandError("TASK_IO", "Missing check result")
        inventory = result["mode"] == "inventory"
        if inventory != (result["status"] == "inventory"):
            raise CommandError("TASK_IO", "Inconsistent check result")
        if not inventory:
            count = "paired" if result["mode"] == "compare" else "matched"
            if any(type(result.get(k)) is not int or result[k] < 0 for k in (count, "flagged")):
                raise CommandError("TASK_IO", "Missing check counters")
            if "compared" in result and (type(result["compared"]) is not int
                                         or not 0 <= result["compared"] <= result[count]):
                raise CommandError("TASK_IO", "Inconsistent comparison count")
            if result["status"] == "consistent_in_scope" and (not result.get("compared") or result["flagged"]):
                raise CommandError("TASK_IO", "No supporting comparison")
        wanted = {"--trace": "trace"}.get(args[0])
        if wanted or result["mode"] in ("trace",):
            if result["mode"] != wanted or len(args) != 2:
                raise CommandError("TASK_IO", "Unexpected check mode")
            self.link_trace(args[1], result)
        return {"mode": result["mode"], "status": result["status"], "report": result}

    def link_trace(self, plan: str, result: dict[str, Any]) -> None:
        tests = result.get("tests")
        if not isinstance(tests, dict) or not 1 <= len(tests) <= 8 or not isinstance(result.get("evidence"), dict):
            raise CommandError("TASK_IO", "Missing trace")
        prior = self.trace_history.get(plan)
        latest, changed, affected, unresolved = {}, [], [], []
        compared = bad = 0
        for name, item in tests.items():
            if (not isinstance(item, dict) or not re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]{0,23}", name)
                    or not isinstance(item.get("version"), str) or not re.fullmatch("[a-f0-9]{64}", item["version"])
                    or item.get("state") not in ("match", "conflict", "unit_mismatch", "judgment", "needs_evidence")
                    or not isinstance(item.get("after"), list)
                    or any(not isinstance(d, str) or d not in latest for d in item["after"])):
                raise CommandError("TASK_IO", "Invalid trace")
            compared += item["state"] in ("match", "conflict")
            bad += item["state"] in ("conflict", "unit_mismatch")
            latest[name] = item["version"]
            if prior is not None and prior.get(name) != latest[name]:
                changed.append(name)
            if any(d in affected or d in changed for d in item["after"]):
                affected.append(name)
            if item["state"] != "match" or any(d in unresolved for d in item["after"]):
                unresolved.append(name)
        expected = "review" if bad else "unverified" if unresolved else "consistent_in_scope"
        if (result["matched"], result.get("compared"), result["flagged"], result["status"]) != (
                len(tests), compared, bad, expected):
            raise CommandError("TASK_IO", "Inconsistent trace")
        removed = sorted((prior or {}).keys() - latest.keys())
        result.update(has_previous=prior is not None, changed=changed, downstream=affected,
                      unresolved=unresolved, removed=removed)
        if (removed or affected or result.get("unmapped") or
            any(result.get("missing_roles",{}).values()) or (changed and result.get("dependency_hashes"))) and result["status"] == "consistent_in_scope":
            result["status"] = "review"
        # Keep only fingerprints.
        if result["mode"] == "trace":
            self.trace_history.pop(plan,None)
            if len(self.trace_history) >= 16:
                self.trace_omitted = getattr(self,"trace_omitted",0)+1
                del self.trace_history[next(iter(self.trace_history))]
            self.trace_history[plan] = latest

    async def stage_capability(self, name: str) -> dict[str, Any]:
        script = CAPABILITY_FILES[name]
        raw = script.read_bytes()
        remote = (self.root / script.name).as_posix()
        self.effect_pending = True
        await self.session.write_file(remote, raw)
        reply = await self.session.read_file(remote)
        if raw != reply:
            raise CommandError("TASK_IO", "Staged capability readback did not match its bundled bytes")
        receipt = {"id": name, "path": remote, "sha256": sha256(raw).hexdigest(), "effect": "committed"}
        if name=="engineering-audit":
            return {**receipt, "invocation":'python3 "$FREEHAND_SESSION/engineering_audit.py" --guide',
                    "scope":"Independent small models from declared inputs. Use --guide then a JSON file."}
        if name == "inspect-files":
            return {**receipt, "invocation": 'python3 "$FREEHAND_SESSION/inspect_files.py" FILE [--before PRIOR] [--mesh-mm TOLERANCE]',
                    "scope": "Read-only. Mesh checks require IFC, IfcOpenShell and NumPy. Review contact, intended joins and connectivity independently."}
        if name == "design-review":
            return {**receipt, "invocation": 'python3 "$FREEHAND_SESSION/design_review.py" --help',
                    "scope": "Optional screening with supplied rules and consistent units."}
        if name == "project":
            return {**receipt, "invocation": 'python3 "$FREEHAND_SESSION/project.py" --help',
                    "scope": "Task-local snapshot/check/publish/render. No background actions."}
        if name == "workbook-inspection":
            return {**receipt, "invocation": 'python3 "$FREEHAND_SESSION/workbook_inspection.py" FILE.xlsx',
                    "scope": "Read-only workbook structure, errors and caches. Engineering metrics remain unknown."}
        if name == "energy-balance":
            return {**receipt, "invocation": 'python3 "$FREEHAND_SESSION/energy_balance.py" < WITNESS.json',
                    "scope": "Recompute kWh and coincident peak from duration and component kW series. Read the source for fields."}
        return {**receipt, "invocation": 'python3 "$FREEHAND_SESSION/engineering_calcs.py" < INPUT.json',
                "input": {"tool": "pipe_hydraulics or beam_elastic_screen", "parameters": {}},
                "scope": "Idealized SI engineering calculations. Read the task-side source for parameter definitions."}
