"""Executed only inside a task container. Never extracts archive members."""
import io
import json
import os
import re
import secrets
import stat
import sys
import zipfile
from hashlib import sha256
from pathlib import PurePosixPath

LIMIT = 8 << 20


def safe(name):
    return (isinstance(name, str) and 0 < len(name) <= 512 and not name.startswith("/")
            and not any(c in name for c in ("\\", "\x00", ":"))
            and all(s not in ("", ".", "..") for s in name.split("/")))


def check(data, required):
    if not data:
        return "missing"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            seen, files = set(), set()
            if len(z.filelist) > 128 or sum(f.file_size for f in z.filelist) > 64 << 20:
                return "unsupported"
            for f in z.filelist:
                key = f.filename.removesuffix("/")
                ty = stat.S_IFMT(f.external_attr >> 16)
                if (not safe(key) or key.casefold() in seen or f.orig_filename != f.filename
                        or ty not in (0, stat.S_IFDIR if f.is_dir() else stat.S_IFREG)
                        or f.flag_bits & 1 or f.compress_type not in (0, 8)):
                    return "unsupported"
                seen.add(key.casefold())
                if not f.is_dir() and f.file_size:
                    files.add(key)
            if z.testzip() is not None:
                return "damaged"
            return "valid" if files and set(required) <= files else "incomplete"
    except zipfile.BadZipFile:
        return "damaged"
    except Exception:
        return "unsupported"


def directory(path):
    fd = os.open("/", os.O_DIRECTORY)
    for part in path.parent.parts[1:]:
        nxt = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        os.close(fd)
        fd = nxt
    return fd


def load(fd, name):
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(handle, "rb") as stream:
        st = os.fstat(handle)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > LIMIT:
            raise ValueError()
        data = stream.read(LIMIT + 1)
        if len(data) != st.st_size or os.fstat(handle).st_mtime_ns != st.st_mtime_ns:
            raise ValueError()
        return data


def store(fd, name, data):
    with os.fdopen(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                           0o600, dir_fd=fd), "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def nonempty(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {f.filename for f in z.filelist if not f.is_dir() and f.file_size}


def ifc_state(data, initial):
    """Conservative STEP framing only. Unknown schema/encoding is never overwritten."""
    if not data:
        return "missing"
    if sha256(data).hexdigest() == initial:
        return "unchanged"
    s = data.removeprefix(b"\xef\xbb\xbf").strip()
    if not s.startswith(b"ISO-10303-21;"):
        return "unsupported"
    if not s.endswith(b"END-ISO-10303-21;"):
        return "incomplete"
    cleaned = re.sub(rb"/\*.*?\*/", b" ", s, flags=re.S)
    if not re.search(rb"FILE_SCHEMA\s*\(\s*\(\s*'IFC[^']*'", cleaned, re.I):
        return "unsupported"
    sections = re.split(rb"(?i)\bENDSEC\s*;", cleaned)
    if len(sections) < 3 or not re.search(rb"(?i)\bHEADER\s*;", sections[0]):
        return "incomplete"
    return "valid" if any(re.search(rb"(?i)\bDATA\s*;.*?#\d+\s*=\s*IFC\w+\s*\(", part, re.S)
                          for part in sections[1:-1]) else "incomplete"


def python_state(data, initial):
    """Compile only in the task-side interpreter. Never import or run the script."""
    if not data:
        return "missing"
    if sha256(data).hexdigest() == initial:
        return "unchanged"
    if len(data) > 2 << 20 or b"\0" in data:
        return "unsupported"
    try:
        source = data.decode("utf-8-sig")
        if not any(line.strip() and not line.lstrip().startswith("#") for line in source.splitlines()):
            return "incomplete"
        compile(source, "<delivery>", "exec", dont_inherit=True)
        return "valid"
    except SyntaxError:
        return "incomplete"
    except (UnicodeError, ValueError, OverflowError, RecursionError):
        return "unsupported"


def run(action, target, members, backup, digest, prior=None, initial=None):
    path = PurePosixPath(target)
    if not path.is_absolute() or not safe(target[1:]) or not safe(backup) or "/" in backup:
        raise ValueError()
    tmp = os.open("/tmp", os.O_DIRECTORY | os.O_NOFOLLOW)
    if action == "discard":
        os.unlink(backup, dir_fd=tmp)
        return dict(state="discarded")
    try:
        fd = directory(path)
    except FileNotFoundError:
        if action in ("baseline", "observe"):
            return dict(state="absent")
        raise
    current = load(fd, path.name)
    single = path.suffix.lower() in (".ifc", ".py")
    validate = python_state if path.suffix.lower() == ".py" else ifc_state
    if single and (members or action == "save"):
        raise ValueError()
    if action == "baseline":
        if single and current is not None:
            return dict(state="preexisting", current_sha256=sha256(current).hexdigest())
        return dict(state="absent" if current is None else "preexisting")
    if action == "observe":
        if current is None:
            return dict(state="absent")
        if sha256(current).hexdigest() == digest:
            return dict(state="unchanged")
    state = validate(current, initial) if single else check(current, members)
    if action in ("save", "observe"):
        if state != "valid":
            return dict(state=state)
        if action == "observe" and prior:
            if not safe(prior) or "/" in prior:
                raise ValueError()
            old = load(tmp, prior)
            if not old or sha256(old).hexdigest() != digest:
                return dict(state="backup_invalid")
            if not single and not nonempty(old) <= nonempty(current):
                return dict(state="member_loss")
        store(tmp, backup, current)
        if load(tmp, backup) != current:
            raise ValueError()
        return dict(state="saved", sha256=sha256(current).hexdigest(), size=len(current))
    if action not in ("restore", "restore_complete"):
        raise ValueError()
    if state == "valid":
        current_hash = sha256(current).hexdigest()
        if single or action == "restore" or current_hash == digest:
            return dict(state="kept_valid", current_sha256=current_hash)
        # Only the opt-in automatic mode treats a strict loss of nonempty
        # members as a regression. Never infer that a rename is a deletion.
        old = load(tmp, backup)
        if not old or sha256(old).hexdigest() != digest or check(old, members) != "valid":
            return dict(state="backup_invalid")
        if not nonempty(current) < nonempty(old):
            return dict(state="kept_valid", current_sha256=current_hash)
        state = "member_loss"
    if state == "unsupported":
        return dict(state="kept_" + state)
    data = load(tmp, backup)
    if (not data or sha256(data).hexdigest() != digest
            or (validate(data, initial) if single else check(data, members)) != "valid"):
        return dict(state="backup_invalid")
    name = ".part-" + secrets.token_hex(16)
    store(fd, name, data)
    try:
        if load(fd, path.name) != current:
            return dict(state="changed")
        os.replace(name, path.name, src_dir_fd=fd, dst_dir_fd=fd)
    finally:
        try:
            os.unlink(name, dir_fd=fd)
        except FileNotFoundError:
            pass
    if load(fd, path.name) != data:
        return dict(state="unconfirmed")
    return dict(state="restored", previous=state, sha256=digest)


if __name__ == "__main__":
    try:
        print(json.dumps(run(*json.loads(sys.argv[1]))))
    except Exception:
        print('{"state":"unconfirmed"}')
