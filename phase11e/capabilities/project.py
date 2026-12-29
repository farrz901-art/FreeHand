"""Optional task-local tooling. Store snapshots in scratch, never in deliverables."""
import argparse
import hashlib
import io
import json
import math
import os
from pathlib import Path
import tempfile
import zipfile


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load(path, cap=64 << 20):
    need(path.is_file() and not path.is_symlink() and path.stat().st_size <= cap, "unsafe or oversized file")
    with path.open("rb") as stream:
        data = stream.read(cap + 1)
    need(0 < len(data) <= cap, "empty or oversized")
    return data


def version(path):
    need(not path.is_symlink(), "symlink")
    return sha(load(path)) if path.exists() else "new"


def replace(path, data, base):
    # Serialize cooperating writers. A failed precondition never replaces a delivery.
    fd, name = tempfile.mkstemp(dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        need(load(tmp) == data, "readback")
        import fcntl
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX)
            need(version(path) == base, "revision changed")
            os.replace(tmp, path)
        finally:
            os.close(directory)
    finally:
        tmp.unlink(missing_ok=True)
    return {"revision": sha(data), "bytes": len(data), "previous": base}


def snapshot(path, files, note, base):
    need(0 < len(files) <= 48 and len(note.encode()) <= 4096, "snapshot limits")
    entries = {}
    for p in files:
        key = str(p.absolute())
        need(p.resolve() != path.resolve() and key not in entries, "self or duplicate")
        entries[key] = sha(load(p))
    payload = {"schema": 1, "previous": base, "sources": entries, "note": note}
    return replace(path, json.dumps(payload, sort_keys=True).encode(), base)


def check(path):
    raw = load(path, 512 << 10)
    obj = json.loads(raw)
    need(obj["schema"] == 1 and 0 < len(obj["sources"]) <= 48, "invalid snapshot")
    stale = []
    for key, h in obj["sources"].items():
        try:
            need(sha(load(Path(key))) == h, "stale")
        except (ValueError, OSError):
            stale.append(key)
    return {"revision": sha(raw), "previous": obj["previous"], "stale": stale,
            "note": None if stale else obj["note"], "current": not stale}


def publish(src, dst, base):
    raw = load(src)
    if dst.suffix.lower() in (".zip", ".docx", ".xlsx", ".pptx"):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            files = z.infolist()
            need(any(not f.is_dir() for f in files) and len(files) <= 4096 and
                 len(set(z.namelist())) == len(files) and sum(f.file_size for f in files) <= 256 << 20,
                 "invalid archive")
            need(z.testzip() is None, "CRC")
    return replace(dst, raw, base)


def render(src, dst, page, box, scale):
    need(page >= 1 and math.isfinite(scale) and 0 < scale <= 6 and dst.suffix.lower() == ".png", "render arguments")
    raw = load(src)
    buffer = io.BytesIO()

    def region(w, h):
        x, y, u, v = box or (0, 0, w, h)
        need(0 <= x < u <= w and 0 <= y < v <= h, "crop outside page")
        need(max(u-x, v-y)*scale <= 4096 and (u-x)*(v-y)*scale**2 <= 8000000, "select smaller crop")
        return x, y, u, v

    if raw.startswith(b"%PDF"):
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        with fitz.open(stream=raw, filetype="pdf") as pdf:
            p = pdf[page-1]
            rect = region(p.rect.width, p.rect.height)
            pix = p.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=fitz.Rect(*rect), alpha=False)
            data = pix.tobytes("png")
    else:
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as img:
            need(page == 1 and img.width*img.height <= 40000000, "raster limits")
            rect = region(*img.size)
            crop = img.crop(rect).convert("RGB")
            crop.resize(tuple(max(1, round(n*scale)) for n in crop.size)).save(buffer, "PNG")
            data = buffer.getvalue()
    need(len(data) <= 4_000_000, "image too large")
    return dict(replace(dst, data, "new"), source=sha(raw), page=page, box=rect, scale=scale)


def main():
    parser = argparse.ArgumentParser(description=__doc__, epilog="Use snapshot STATE FILE... --note TEXT, check STATE, publish SOURCE DEST, or render SOURCE DEST.png --page 1 --box X Y RIGHT BOTTOM --scale 1. PDF points or raster pixels. Use --base SHA for replacement.")
    parser.add_argument("action", choices=["snapshot", "check", "publish", "render"])
    parser.add_argument("path", type=Path)
    parser.add_argument("files", type=Path, nargs="*")
    parser.add_argument("--base", default="new")
    parser.add_argument("--note", default="")
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--scale", type=float, default=1)
    parser.add_argument("--box", type=int, nargs=4)
    a = parser.parse_args()
    if a.action == "snapshot":
        return snapshot(a.path, a.files, a.note, a.base)
    if a.action == "check":
        return check(a.path)
    dest, = a.files
    if a.action == "publish":
        return publish(a.path, dest, a.base)
    return render(a.path, dest, a.page, a.box, a.scale)


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__, "detail": str(exc)[:200]}))
        raise SystemExit(1)
