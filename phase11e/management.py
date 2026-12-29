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

import taskbridge
from context_view import ContextError, ContextView, ITEM_ID
from upstream.runtime.agent import IMAGE_TYPES, image_part, image_payload, image_size, write_json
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
CAPABILITY_FILES = {"engineering-calcs": CALCULATOR, "workbook-inspection": WORKBOOK_INSPECTOR,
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


class Management:
    def __init__(self, session: taskbridge.Session, root: Path, *, vision: bool = False, provider: str = CHAT,
                 discovery: str = "both"):
        self.session = session
        self.root = root
        self.vision = vision
        self.provider = get_provider(provider)
        self.discovery = discovery
        self.context = ContextView(root / "transcript.json", session.instruction, responses=provider == RESPONSES)
        self.servers = {spec["name"]: spec for spec in session.mcp_servers
                        if isinstance(spec.get("name"), str) and spec["name"]}
        self.catalogs: dict[str, tuple[taskbridge.MCPClient, dict[str, dict[str, Any]]]] = {}
        self.receipts: dict[str, str] = {}
        self.receipt_count = 0
        self.observations = {}
        self.serial = 0
        self.effect_pending = False

    def request_budget(self) -> int:
        left = self.deadline - asyncio.get_running_loop().time()
        if left <= 0:
            raise TimeoutError
        return ceil(left)

    async def dispatch(self, command: str, timeout: int) -> dict[str, Any] | None:
        if not RESERVED.match(command):
            return None
        self.effect_pending = False
        try:
            if "\n" in command or "\r" in command or len(command.encode()) > 96_000:
                raise CommandError("INVALID_ARGUMENT", "Use one standalone management command")
            lexer = shlex.shlex(command, posix=True, punctuation_chars="();<>|&")
            lexer.whitespace_split = True
            lexer.commenters = ""
            tokens = list(lexer)
            if any(re.fullmatch(r"[();<>|&]+", token) for token in tokens):
                raise CommandError("INVALID_ARGUMENT", "Shell operators are unavailable in management commands")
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
        if tokens[:2] == ["fh-cap", "checkpoint"]:
            guard = self.session.delivery
            if tokens[2:] == ["--status"] and guard.mode == "feedback":
                return dict(delivery=guard.checkpoint_status())
            if tokens[2:] == ["--clear"]:
                return dict(delivery=await guard.finish(False))
            if len(tokens) != 6 or tokens[2] != "--file" or tokens[4] != "--members-json":
                raise ValueError()
            return await guard.save(self.task_path(tokens[3]), json.loads(tokens[5]))
        if tokens == ["fh-cap", "list"]:
            context = {"inspect": "fh-context inspect", "task_brief": "fh-context inspect --source task-brief"}
            if self.provider.name in (CHAT, RESPONSES):
                context["patch"] = "fh-context patch --file PATH"
            if self.vision:
                context["image"] = "fh-context attach-image --file PATH"
            discovery = {"pages": "fh-mcp tools SERVICE [--cursor N]",
                         "search": "fh-mcp search SERVICE --query WORDS [--cursor N]"}
            mcp = ({"servers": "fh-mcp servers", "describe": "fh-mcp describe SERVICE TOOL [--cursor N]",
                    "call": "fh-mcp call SERVICE TOOL --args-file PATH", "result": "fh-mcp result REF --cursor N",
                    "compare": "fh-mcp compare WRITE_ID READ_ID --args-json '{\"id\":1,\"object_type\":\"record\",\"status\":\"sent\"}' (flat structured fields, same scope and id, annotated read only)",
                    **{key: value for key, value in discovery.items() if self.discovery in ("both", key)}}
                   if self.servers else {})
            delivery = getattr(self.session, "delivery", None)
            auto = getattr(delivery, "watch", None)
            return {"context": context, "mcp": mcp,
                    **({"delivery_status": "fh-cap checkpoint --status reports the saved revision, not live file state. "
                         "For optional atomic replacement, use fh-cap stage project then project.py publish SOURCE DEST "
                         "--base SHA. Verify content before publishing. Use checkpoint --clear before intentionally "
                         "removing members."} if getattr(delivery, "mode", None) == "feedback" else {}),
                    **({"automatic_checkpoint": "The declared ZIP is observed after Bash. Before intentional removal, "
                         "use fh-cap checkpoint --clear. An explicit checkpoint takes priority."}
                       if auto or getattr(delivery, "active", None) and delivery.automatic else {}),
                    "checkpoint": "Optional fh-cap checkpoint --file PATH.zip --members-json '[\"required.txt\"]' "
                    "for one complete ZIP in workdir (8 MiB). Repeat to update. On abnormal worker exit only, "
                    "restore if absent, corrupt or missing required members. fh-cap checkpoint --clear to disarm.",
                    "capabilities": [{"id": "engineering-calcs", "availability": "stageable",
                    "tools": ["pipe_hydraulics", "beam_elastic_screen"],
                    "invocation": "fh-cap stage engineering-calcs"},
                    {"id": "workbook-inspection", "availability": "stageable", "scope": "workbook-structure",
                     "invocation": "fh-cap stage workbook-inspection"},
                    {"id": "energy-balance", "availability": "stageable", "scope": "power-duration-consistency",
                     "invocation": "fh-cap stage energy-balance"},
                    {"id": "project", "availability": "stageable", "scope": "document checkpoints, stale sources, atomic delivery, image and PDF regions",
                     "invocation": "fh-cap stage project"}]}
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
        if len(tokens) == 4 and tokens[:3] == ["fh-context", "patch", "--file"]:
            return await self.patch_context(tokens[3])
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
        self.serial += 1
        serial = self.serial
        result = await client.call_tool(name, arguments)
        if not any(key in result for key in ("content", "structuredContent", "isError")):
            raise CommandError("MCP_ERROR", "Invalid application response after dispatch")
        observation = str(serial)
        fields = result.get("structuredContent")
        annotations = tools[name].get("annotations") or {}
        read_only = annotations.get("readOnlyHint") if isinstance(annotations, dict) else None
        if result.get("isError", False) is False and isinstance(fields, dict) and len(encode(fields).encode()) <= ARG_BYTES:
            if len(self.observations) >= 32:
                self.observations.pop(next(iter(self.observations)))
            self.observations[observation] = (serial, service, name, read_only, fields)
        return {"service": service, "tool": name, "observation_id": observation,
                "application_status": "error" if result.get("isError") else "ok",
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

    async def attach_image(self, value: str, revision: str | None = None) -> dict[str, Any]:
        if not self.vision:
            raise CommandError("VISION_UNSUPPORTED", "This session was not declared image-capable")
        source = self.task_path(value)
        transcript = self.root / "transcript.json"
        original = transcript.read_bytes()
        original_revision = sha256(original).hexdigest()
        if revision is not None and revision != original_revision:
            raise CommandError("STALE_REVISION", "The requested context revision has changed")
        context = json.loads(original)
        items = context.get("items") if isinstance(context, dict) else None
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise CommandError("INVALID_CONTEXT", "Expected the native Freehand transcript format")
        raw, digest = await self.read_task_snapshot(source, IMAGE_BYTES)
        part = image_part(raw)
        if (not part or not (raw.startswith(b"\x89PNG\r\n\x1a\n") and raw.endswith(b"IEND\xaeB`\x82")
                            or raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9"))):
            raise CommandError("INVALID_IMAGE", "Expected a complete PNG or JPEG image")
        dimensions = image_size(image_payload(part))
        width, height = dimensions.get("w", 0), dimensions.get("h", 0)
        if not (1 <= width <= 4096 and 1 <= height <= 4096):
            raise CommandError("INVALID_IMAGE", "Image dimensions are unavailable or exceed 4096 pixels per side")
        existing = sum(len(image_payload(block)) for item in items if isinstance(item.get("content"), list)
                       for block in item["content"] if isinstance(block, dict) and block.get("type") in IMAGE_TYPES)
        if existing + len(image_payload(part)) > IMAGE_CONTEXT_BYTES:
            raise CommandError("PAYLOAD_TOO_LARGE", "Total encoded images in context exceed 12 MiB")
        if transcript.read_bytes() != original:
            raise CommandError("STALE_REVISION", "The transcript changed during attachment")
        if self.session.cancelled.is_set():
            raise CommandError("CANCELLED", "The evaluator cancelled before attaching the image")
        items.append(self.provider.user([{"type": "input_text", "text": f"Task image {source.name} (sha256 {digest})"}, part]))
        updated = write_json(transcript, context)
        return {"status": "attached", "name": source.name, "sha256": digest, "bytes": len(raw),
                "width": width, "height": height, "revision": sha256(updated).hexdigest()}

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
