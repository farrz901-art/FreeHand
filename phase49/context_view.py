"""Inspect and edit the saved Freehand context on the submission side."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4


MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024
ITEMS_PER_PAGE = 6
TEXT_PER_PAGE = 900
IMAGE_PARTS = {"image_url", "input_image", "image"}
MAX_PATCH_OPERATIONS = 128

PATCH_FIELDS = {
    "remove": {"op", "item_id"},
    "replace_text": {"op", "item_id", "text"},
    "move_before": {"op", "item_id", "before"},
    "insert_before": {"op", "before", "item"},
}
ITEM_ID = re.compile(r"i[0-9]{1,9}")


class ContextError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def fingerprint(items: list[dict]) -> str:
    data = json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def item_text(item: dict) -> str:
    if item.get("type") == "function_call_output":
        return item["output"] if isinstance(item.get("output"), str) else ""
    if item.get("role") not in ("user", "assistant", "tool"):
        return ""
    content = item.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part["text"] for part in content if isinstance(part, dict)
                         and part.get("type") in {"text", "input_text", "output_text"}
                         and isinstance(part.get("text"), str))
    return ""


def editable_message(item: dict) -> bool:
    return item.get("role") in ("user", "assistant") and item.keys() == {"role", "content"}


def responses_message(item: dict) -> bool:
    return (item.get("type") == "message" and item.get("role") in ("user", "assistant")
            and item.keys() <= {"type", "role", "content", "id", "status"}
            and isinstance(item.get("content"), list))


def responses_groups(items: list[dict]) -> dict[str, list[dict]]:
    """Keep native call/output runs intact, including encrypted reasoning belonging to a run."""
    groups = {}
    pending = set()
    used = set()
    start = 0
    for index, item in enumerate(items):
        kind = item.get("type")
        if kind in ("function_call", "function_call_output"):
            call_id = item.get("call_id")
            if not isinstance(call_id, str) or not call_id:
                raise ContextError("INVALID_CONTEXT", "Missing Responses call ID")
            if kind == "function_call":
                if call_id in used:
                    raise ContextError("INVALID_CONTEXT", "Duplicate Responses call ID")
                pending.add(call_id)
                used.add(call_id)
            elif call_id in pending:
                pending.remove(call_id)
            else:
                raise ContextError("INVALID_CONTEXT", "Orphaned Responses tool output")
        next_kind = items[index + 1].get("type") if index + 1 < len(items) else None
        if not pending and not (kind == "reasoning" and next_kind in ("reasoning", "function_call")):
            groups[f"i{start}"] = items[start:index + 1]
            start = index + 1
    if pending:
        raise ContextError("INVALID_CONTEXT", "Responses call lacks a paired output")
    return groups


def message_groups(items: list[dict]) -> dict[str, list[dict]]:
    """Use complete Chat tool-call/result runs as indivisible groups."""
    groups = {}
    index = 0
    while index < len(items):
        item = items[index]
        if item.get("role") == "tool":
            raise ContextError("INVALID_CONTEXT", "The saved prefix contains an orphaned tool result")
        calls = item.get("tool_calls")
        count = 1
        if calls:
            if item.get("role") != "assistant" or not isinstance(calls, list):
                raise ContextError("INVALID_CONTEXT", "Invalid native tool-call group")
            ids = [call.get("id") if isinstance(call, dict) else None for call in calls]
            results = items[index + 1:index + 1 + len(ids)]
            if (not all(isinstance(call, str) and call for call in ids) or len(set(ids)) != len(ids)
                    or any(result.get("role") != "tool" for result in results)
                    or sorted(ids) != sorted(str(result.get("tool_call_id")) for result in results)):
                raise ContextError("INVALID_CONTEXT", "Tool calls and their native results must form a complete group")
            count += len(ids)
        groups[f"i{index}"] = items[index:index + count]
        index += count
    return groups


def apply_operations(groups: dict[str, list[dict]], operations: list, *, responses: bool = False) -> list[dict]:
    order = list(groups)
    protected = {key for key, batch in groups.items() if responses and any(
        not responses_message(item) and item.get("type") not in ("function_call", "function_call_output")
        for item in batch)}
    for index, operation in enumerate(operations):
        if not isinstance(operation, dict) or not isinstance(op := operation.get("op"), str):
            raise ContextError("INVALID_PATCH", "Each operation must name a supported edit")
        if operation.keys() != PATCH_FIELDS.get(op):
            raise ContextError("INVALID_PATCH", f"Unexpected fields for operation {index + 1}")
        key = operation.get("item_id")
        before = operation.get("before")
        if op != "insert_before" and (not isinstance(key, str) or not ITEM_ID.fullmatch(key) or key not in order):
            raise ContextError("INVALID_PATCH", "Item ID must address the start of an available group")
        if op in {"move_before", "insert_before"} and (not isinstance(before, str) or not ITEM_ID.fullmatch(before)
                                                      or before not in order or before == key):
            raise ContextError("INVALID_PATCH", "Invalid destination item ID")
        if key in protected:
            raise ContextError("INVALID_PATCH", "Reasoning and opaque provider items are protected")
        if not responses and op != "insert_before" and len(groups[key]) == 1 and not editable_message(groups[key][0]):
            raise ContextError("INVALID_PATCH", "This provider item cannot be changed")
        if responses and op == "move_before":
            left, right = sorted((order.index(key), order.index(before)))
            if protected.intersection(order[left:right]):
                raise ContextError("INVALID_PATCH", "Cannot move items across protected provider history")
        if op == "replace_text":
            item = groups[key][0]
            content = item.get("content")
            if len(groups[key]) != 1 or not isinstance(operation["text"], str):
                raise ContextError("INVALID_PATCH", "Text replacement requires a plain-text message")
            if responses and responses_message(item) and len(content) == 1 and isinstance(content[0], dict) and (
                content[0].get("type") == ("input_text" if item["role"] == "user" else "output_text")
                and isinstance(content[0].get("text"), str)
                and not (content[0].get("annotations") or content[0].get("logprobs"))
            ):
                groups[key] = [{**item, "content": [{**content[0], "text": operation["text"]}]}]
            elif not responses and isinstance(content, str):
                groups[key] = [{**item, "content": operation["text"]}]
            else:
                raise ContextError("INVALID_PATCH", "Text replacement requires a plain-text message")
        elif op == "insert_before":
            item = operation["item"]
            if (not isinstance(item, dict) or item.keys() != {"role", "text"}
                    or item["role"] != "user" or not isinstance(item["text"], str)):
                raise ContextError("INVALID_PATCH", "New items must contain user text only")
            key = f"inserted-{index}"
            groups[key] = ([{"type": "message", "role": "user", "content": [{"type": "input_text", "text": item["text"]}]}]
                           if responses else [{"role": "user", "content": item["text"]}])
            order.insert(order.index(before), key)
        else:
            order.remove(key)
            if op == "move_before":
                order.insert(order.index(before), key)
    return [item for key in order for item in groups[key]]


@dataclass(frozen=True)
class ViewRevision:
    token: str
    revision: str
    size: int
    prefix_digest: str


class ContextView:
    def __init__(self, transcript: Path, brief: str, *, responses: bool = False):
        self.transcript = transcript
        self.responses = responses
        self.brief = brief
        self.brief_digest = sha256(brief.encode()).hexdigest()
        self.brief_token = uuid4().hex
        self.view: ViewRevision | None = None

    def read_snapshot(self) -> tuple[bytes, dict | list, list[dict]]:
        try:
            with self.transcript.open("rb") as file:
                raw = file.read(MAX_SNAPSHOT_BYTES + 1)
        except FileNotFoundError as exc:
            raise ContextError("NOT_FOUND", "Freehand has not saved a transcript yet") from exc
        if len(raw) > MAX_SNAPSHOT_BYTES:
            raise ContextError("PAYLOAD_TOO_LARGE", "The local transcript exceeds the 32 MiB inspection limit")
        try:
            snapshot = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise ContextError("INVALID_CONTEXT", "Freehand has not saved a valid native transcript") from exc
        items = snapshot.get("items") if isinstance(snapshot, dict) else snapshot
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise ContextError("INVALID_CONTEXT", "Expected the native Freehand items list")
        return raw, snapshot, items

    @staticmethod
    def unpack_cursor(cursor: str | None, token: str, selector: str, stale: str) -> int:
        if cursor is None:
            return 0
        match = re.fullmatch(r"([a-f0-9]{32})\.([a-z0-9-]+)\.([0-9]{1,9})", cursor)
        if not match:
            raise ContextError("INVALID_ARGUMENT", "Use the returned context cursor")
        owner, field, offset = match.groups()
        if owner != token or field != selector:
            raise ContextError(stale, "The cursor belongs to another context view")
        return int(offset)

    @staticmethod
    def page(fields: dict, text: str, offset: int, cursor_prefix: str) -> dict:
        if offset > len(text):
            raise ContextError("INVALID_ARGUMENT", "Cursor is outside the requested text")
        end = min(len(text), offset + TEXT_PER_PAGE)
        return {**fields, "offset": offset, "text": text[offset:end],
                "next_cursor": f"{cursor_prefix}.{end}" if end < len(text) else None}

    def inspect(self, selector: str | None, cursor: str | None) -> dict:
        if selector == "task-brief":
            offset = self.unpack_cursor(cursor, self.brief_token, selector, "RESULT_EXPIRED")
            return self.page({"source": selector, "sha256": self.brief_digest}, self.brief, offset,
                             f"{self.brief_token}.{selector}")

        raw, _, items = self.read_snapshot()
        view = self.view
        if cursor is None and (selector is None or view is None):
            view = ViewRevision(uuid4().hex, sha256(raw).hexdigest(), len(items), fingerprint(items))
            self.view = view
        elif view is None or len(items) < view.size or fingerprint(items[:view.size]) != view.prefix_digest:
            raise ContextError("STALE_REVISION", "The viewed context changed; start a new inspection")
        field = selector or "items"
        offset = self.unpack_cursor(cursor, view.token, field, "STALE_REVISION")
        prefix = f"{view.token}.{field}"
        if selector is not None:
            index = int(selector[1:])
            if index >= view.size:
                raise ContextError("NOT_FOUND", "Item does not exist in this saved view")
            item = items[index]
            return self.page({"revision": view.revision, "item": self.describe(item, index)},
                             item_text(item), offset, prefix)

        if offset > view.size:
            raise ContextError("INVALID_ARGUMENT", "Cursor is outside the viewed context")
        end = min(view.size, offset + ITEMS_PER_PAGE)
        return {"revision": view.revision, "item_count": view.size,
                "items": [self.describe(items[index], index) for index in range(offset, end)],
                "next_cursor": f"{prefix}.{end}" if end < view.size else None}

    def patch(self, document: dict, cancelled: Callable[[], bool]) -> dict:
        if (not isinstance(document, dict) or document.keys() != {"schema", "base_revision", "operations"}
                or type(document["schema"]) is not int or document["schema"] != 1):
            raise ContextError("INVALID_PATCH", "Expected a schema-1 context editing document")
        base = document["base_revision"]
        operations = document["operations"]
        if (not isinstance(base, str) or not re.fullmatch(r"[a-f0-9]{64}", base)
                or not isinstance(operations, list) or not 1 <= len(operations) <= MAX_PATCH_OPERATIONS):
            raise ContextError("INVALID_PATCH", "Expected a base SHA-256 and 1 to 128 operations")
        raw, snapshot, items = self.read_snapshot()
        current = sha256(raw).hexdigest()
        if base == current:
            size = len(items)
        elif self.view and self.view.revision == base and len(items) >= self.view.size:
            size = self.view.size
            if fingerprint(items[:size]) != self.view.prefix_digest:
                raise ContextError("STALE_REVISION", "The inspected history has changed")
        else:
            raise ContextError("STALE_REVISION", "The edit does not address the current or inspected revision")
        grouped = (responses_groups if self.responses else message_groups)(items[:size])
        updated = apply_operations(grouped, operations, responses=self.responses) + items[size:]
        if self.responses:
            responses_groups(updated)
        edited = {**snapshot, "items": updated} if isinstance(snapshot, dict) else updated
        try:
            encoded = (json.dumps(edited, indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode()
        except (ValueError, UnicodeError) as exc:
            raise ContextError("INVALID_PATCH", "The edit would create unencodable context") from exc
        if len(encoded) > MAX_SNAPSHOT_BYTES:
            raise ContextError("PAYLOAD_TOO_LARGE", "An edit cannot grow the saved context past 32 MiB")
        temporary = self.transcript.with_name(f".edit-{uuid4().hex}")
        try:
            temporary.write_bytes(encoded)
            with self.transcript.open("rb") as latest:
                if latest.read(len(raw) + 1) != raw:
                    raise ContextError("STALE_REVISION", "The context changed before commit")
            if cancelled():
                raise ContextError("CANCELLED", "The evaluator cancelled before the context commit")
            temporary.replace(self.transcript)
        finally:
            temporary.unlink(missing_ok=True)
        self.view = None
        return {"base_revision": base, "previous_revision": current, "revision": sha256(encoded).hexdigest(),
                "before_bytes": len(raw), "after_bytes": len(encoded),
                "before_items": len(items), "after_items": len(updated),
                "applied": len(operations), "appended_items_preserved": len(items) - size,
                "effect": "committed"}

    @staticmethod
    def describe(item: dict, index: int) -> dict:
        role = item.get("role")
        label = role if role in ("user", "assistant", "tool", "system", "developer") else "opaque"
        media = []
        content = item.get("content")
        if label != "opaque" and isinstance(content, list):
            media = [f"i{index}:media-{part_index}" for part_index, part in enumerate(content)
                     if isinstance(part, dict) and part.get("type") in IMAGE_PARTS]
        text = item_text(item)
        return {"id": f"i{index}", "role": label, "type": item.get("type", "message"),
                "text_chars": len(text), "preview": text[:120],
                "media_count": len(media), "media_refs": media[:8]}
