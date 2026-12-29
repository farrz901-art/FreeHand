"""Task-local, lossless working set for explicitly attached images."""
from hashlib import sha256
import re

from upstream.runtime.agent import IMAGE_TYPES, image_payload, image_part

TARGET = 8 * 1024 * 1024  # soft encoded-byte target; one large new image is never downsampled
VAULT = 24 * 1024 * 1024


def encoded(items):
    return sum(len(image_payload(p)) for i in items if isinstance(i.get("content"), list)
               for p in i["content"] if isinstance(p, dict) and p.get("type") in IMAGE_TYPES)


class Window:
    """Only images registered by this session can be replaced or recalled."""
    def __init__(self):
        self.assets = {}

    def retrieve(self, digest):
        if re.fullmatch("[0-9a-f]{64}", digest) and digest in self.assets:
            name, raw = self.assets[digest]
            if sha256(raw).hexdigest() == digest:
                return name, raw
        return None

    def prepare(self, items, provider, name, raw, digest, pair):
        if sha256(raw).hexdigest() != digest:
            raise ValueError("image hash")
        if digest not in self.assets and len(raw) + sum(len(x[1]) for x in self.assets.values()) > VAULT:
            return None
        tag = f"Task image {name} (sha256 {digest})"
        item = provider.user([{"type": "input_text", "text": tag}, image_part(raw)])
        before = encoded(items)
        items.append(item)
        live = before + encoded([item])
        removed = []
        # Work on a decoded copy; never mutate the committed transcript here.
        # Protect the latest attachment and any image still awaiting a model turn.
        seen_answer = False
        paired_visible = False
        for index in range(len(items)-2, -1, -1):
            row = items[index]
            if row.get("type") == "function_call" or row.get("role") == "assistant":
                seen_answer = True
            if row.get("role") != "user":
                continue
            parts = row.get("content")
            if not isinstance(parts, list) or len(parts) != 2 or not isinstance(parts[0], dict):
                continue
            label = parts[0].get("text")
            match = re.fullmatch(r"Task image (.+) \(sha256 ([a-f0-9]{64})\)", label or "")
            if not match:
                continue
            old = match[2]
            asset = self.retrieve(old)
            if asset is None or row != provider.user([{"type":"input_text","text":label}, image_part(asset[1])]):
                continue
            if not seen_answer:
                paired_visible |= pair and old != digest
                continue
            removed.append((index, old, label, encoded([row])))
        # Explicit paired recall keeps the previous distinct image for comparison.
        keep = next((i for i, h, _, _ in removed if h != digest), None) if pair and not paired_visible else None
        retired = []
        for i, h, label, size in reversed(removed):
            if i == keep or (live <= TARGET and h != digest):
                continue
            note = f"{label} [offloaded locally. Restore with fh-context recall-image {h}]"
            items[i] = provider.user([{"type":"input_text","text":note}])
            live -= size
            retired.append(h)
        return dict(previous_image_bytes=before, active_image_bytes=live, offloaded=retired,
                    paired=paired_visible or keep is not None, target_exceeded=live > TARGET)
