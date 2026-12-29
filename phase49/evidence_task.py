"""Runs inside the task only. Read a bounded set of project files without executing content."""
import sys, os, stat, re, io, json, zipfile, hashlib
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET

def allowed(name):
    return (0<len(name)<250 and not re.search(r"(?i)(password|credential|api[-_]?key|secret|token[._-]|[\\:\x00-\x1f])",name)
            and all(s and not s.startswith(".") for s in name.split("/")))

def read(root,name,limit=96<<20):
    if not allowed(name) or root=="/" or not root.startswith("/"):raise ValueError()
    fd=os.open("/",os.O_DIRECTORY)
    try:
        for part in (PurePosixPath(root)/name).parts[1:]:
            if part.startswith("."):raise ValueError()
            nxt=os.open(part,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
            os.close(fd)
            fd=nxt
        st=os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size>limit or st.st_nlink!=1:raise ValueError()
        with os.fdopen(fd,"rb",closefd=False) as f:
            raw=bytearray()
            while len(raw)<=st.st_size:
                block=f.read(min(1<<20,st.st_size+1-len(raw)))
                if not block:break
                raw.extend(block)
            raw=bytes(raw)
        if len(raw)!=st.st_size or os.fstat(fd).st_mtime_ns!=st.st_mtime_ns:raise ValueError()
        return raw
    finally:os.close(fd)

# Adapted S2 readers under Apache-2.0. See ORIGINS.md for modifications.

import collections as _rc, email as _email, email.policy as _epol, html as _html, re as _re, zipfile as _zf
import xml.etree.ElementTree as _ET

PLAIN_TEXT_EXTS = {".sec", ".ies", ".ldt", ".sql", ".idf", ".inp", ".ini", ".cfg", ".conf", ".log",
                   ".tex", ".tsv", ".geojson", ".kml", ".svg", ".rtf"}
EXTRA_EXTS = {".eml", ".ics", ".pptx", ".fcstd", ".step", ".stp", ".ifc", ".htm", ".html", ".dxf", ".xls"} | PLAIN_TEXT_EXTS


def _strip_html(s):
    s = _re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", s)
    s = _re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>|</li>", "\n", s)
    s = _re.sub(r"<[^>]+>", " ", s)
    s = _html.unescape(s)
    return "\n".join(" ".join(l.split()) for l in s.splitlines() if l.strip())


def _part_text(part):
    try:
        c = part.get_content()
        if isinstance(c, bytes):
            return c.decode(part.get_content_charset() or "utf-8", "replace")
        return str(c or "")
    except Exception:
        raw = part.get_payload(decode=True) or b""
        return raw.decode(part.get_content_charset() or "utf-8", "replace")


def _extract_email_msg(msg, depth=0):
    out = []
    for h in ("From", "To", "Cc", "Bcc", "Reply-To", "Date", "Subject"):
        if msg.get(h):
            out.append(f"{h}: {msg.get(h)}")
    plain_body, html_body, attach, forwarded = "", "", [], []
    stack = [msg]
    while stack:
        part = stack.pop()
        if part is not msg and part.get_content_type() == "message/rfc822":
            payload = part.get_payload()
            sub_msgs = payload if isinstance(payload, list) else ([payload] if payload else [])
            for sm in sub_msgs[:3]:
                if hasattr(sm, "is_multipart") and depth < 2:
                    forwarded.append(_extract_email_msg(sm, depth + 1))
            continue
        if part.is_multipart():
            children = part.get_payload()
            if isinstance(children, list):
                stack.extend(reversed(children))
            continue
        name = part.get_filename()
        ctype = part.get_content_type()
        if name or part.get_content_disposition() == "attachment":
            size = len(part.get_payload(decode=True) or b"")
            attach.append(f"{name or '(unnamed)'} ({ctype}, {size} bytes)")
            continue
        if ctype == "text/plain" and not plain_body.strip():
            plain_body = _part_text(part)
        elif ctype == "text/html" and not html_body.strip():
            html_body = _strip_html(_part_text(part))
    body = plain_body if plain_body.strip() else html_body
    out.append("")
    out.append(body.strip())
    if attach:
        out.append("")
        out.append("Attachments: " + "; ".join(attach))
    for fwd in forwarded:
        if fwd.strip():
            out.append("")
            out.append("--- Forwarded Message ---")
            out.append(fwd.strip())
    return "\n".join(out)


def _eml_text(path, limit):
    with io.BytesIO(path) as f:
        msg = _email.message_from_binary_file(f, policy=_epol.default)
    return _extract_email_msg(msg)[:limit]


def _ics_text(path, limit):
    with io.TextIOWrapper(io.BytesIO(path),encoding="utf-8-sig",errors="replace") as f:
        raw = f.read(limit)
    lines = []
    for ln in raw.splitlines():  # unfold continuation lines
        if ln[:1] in (" ", "\t") and lines:
            lines[-1] += ln[1:]
        else:
            lines.append(ln)
    out, keep = [], ("SUMMARY", "DTSTART", "DTEND", "DUE", "LOCATION", "ORGANIZER", "ATTENDEE",
                     "DESCRIPTION", "STATUS", "RRULE", "CATEGORIES")
    for ln in lines:
        key = ln.split(":", 1)[0].split(";", 1)[0].upper()
        if ln.upper().startswith("BEGIN:V") and ln.upper() != "BEGIN:VCALENDAR":
            out.append("")
            out.append(f"[{ln.split(':', 1)[1].strip()}]")
        elif key in keep and ":" in ln:
            val = ln.split(":", 1)[1].replace("\\n", "\n").replace("\\,", ",").replace("\\;", ";")
            out.append(f"{key}: {val}")
    return "\n".join(out).strip()[:limit]


def _slide_no(name):
    m = _re.search(r"(\d+)\.xml$", name)
    return int(m.group(1)) if m else 0


def _pptx_text(path, limit):
    A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    out = []
    with _zf.ZipFile(io.BytesIO(path)) as z:
        names = z.namelist()
        slides = sorted((n for n in names if _re.match(r"ppt/slides/slide\d+\.xml$", n)), key=_slide_no)
        for n in slides:
            root = _ET.fromstring(z.read(n))
            paras = ["".join(t.text or "" for t in p.iter(A + "t")) for p in root.iter(A + "p")]
            out.append(f"[Slide {_slide_no(n)}]")
            out += [p for p in paras if p.strip()]
            note = f"ppt/notesSlides/notesSlide{_slide_no(n)}.xml"
            if note in names:
                nroot = _ET.fromstring(z.read(note))
                ntext = ["".join(t.text or "" for t in p.iter(A + "t")) for p in nroot.iter(A + "p")]
                ntext = [t for t in ntext if t.strip() and not t.strip().isdigit()]
                if ntext:
                    out.append("Notes: " + " ".join(ntext))
            if sum(len(x) for x in out) > limit:
                break
    return "\n".join(out)[:limit]


def _fcstd_text(path, limit):
    out = []
    with _zf.ZipFile(io.BytesIO(path)) as z:
        if "Document.xml" not in z.namelist():
            return "[FreeCAD file without Document.xml]"
        root = _ET.fromstring(z.read("Document.xml"))
    types = {o.get("name"): o.get("type") for o in root.iter("Object") if o.get("type")}
    out.append(f"[FreeCAD document: {len(types)} objects; types: "
               + ", ".join(f"{t} x{c}" for t, c in _rc.Counter(types.values()).most_common(15)) + "]")
    data = root.find("ObjectData")
    for obj in (data if data is not None else []):
        name = obj.get("name")
        props = []
        for prop in obj.iter("Property"):
            pname = prop.get("name")
            for child in prop:
                val = child.get("value")
                if val is None and child.tag == "PropertyPlacement":
                    val = f"pos=({child.get('Px')},{child.get('Py')},{child.get('Pz')})"
                if val not in (None, "") and len(str(val)) < 200:
                    props.append(f"{pname}={val}")
                break
        out.append(f"{name} ({types.get(name, '?')}): " + "; ".join(props[:25]))
        if sum(len(x) for x in out) > limit:
            break
    return "\n".join(out)[:limit]


_P21_ENTITY = _re.compile(r"^#\d+\s*=\s*([A-Z0-9_]+)\s*\(", _re.M)
_GUID = _re.compile(r"[0-9A-Za-z_$]{22}")


def _p21_text(path, limit):
    """ISO 10303-21 (STEP, IFC): header, entity counts, then entity lines that carry text."""
    with io.TextIOWrapper(io.BytesIO(path),encoding="utf-8-sig",errors="replace") as f:
        raw = f.read(60_000_000)
    head = raw[:raw.find("ENDSEC;") + 7] if "ENDSEC;" in raw[:20000] else raw[:3000]
    counts = _rc.Counter(_P21_ENTITY.findall(raw))
    out = [head.strip(), "",
           f"[{sum(counts.values())} entities; most common: "
           + ", ".join(f"{k} x{v}" for k, v in counts.most_common(30)) + "]", ""]
    size = sum(len(x) for x in out)
    for ln in raw.splitlines():
        if ln.startswith("#") and "'" in ln:
            # keep lines with real text, not only an IFC GlobalId (22 chars of base-64 alphabet)
            if any(len(x) >= 2 and not _GUID.fullmatch(x) for x in _re.findall(r"'([^']*)'", ln)):
                out.append(ln[:400])
                size += len(out[-1])
                if size > limit:
                    out.append("[... more entities: parse the file itself (e.g. with a STEP/IFC library or regex) ...]")
                    break
    return "\n".join(out)[:limit]


_INSUNITS = {"0": "unitless", "1": "inches", "2": "feet", "3": "miles", "4": "millimeters", "5": "centimeters",
             "6": "meters", "7": "kilometers", "10": "yards", "14": "decimeters"}


def _num(v):
    try:
        return f"{float(v):.6g}"
    except Exception:
        return str(v)


def _mtext_clean(s):
    s = s.replace("\\P", "\n").replace("\\~", " ")
    s = _re.sub(r"\\[ACcFfHhQTWp][^;\\{}]*;?", "", s)
    s = _re.sub(r"\\[LlOoKk]", "", s)
    s = s.replace("{", "").replace("}", "")
    return s.replace("%%c", "Ø").replace("%%C", "Ø").replace("%%d", "°").replace("%%D", "°") \
            .replace("%%p", "±").replace("%%P", "±")


def _dxf_text(path, limit):
    """ASCII DXF: header units and extents, layers, entity counts, text in reading order,
    dimensions, block inserts, then entity geometry until the limit."""
    with io.BytesIO(path) as f:
        head = f.read(22)
    if head.startswith(b"AutoCAD Binary DXF"):
        return "[Binary DXF: not readable as text; convert it or parse it with a DXF library]"
    with io.TextIOWrapper(io.BytesIO(path),encoding="utf-8-sig",errors="replace") as f:
        lines = f.read(80_000_000).lstrip("\ufeff").splitlines()
    pairs = [(lines[i].strip(), lines[i + 1].rstrip()) for i in range(0, len(lines) - 1, 2)]
    header, layers, ents = {}, [], []
    section, var, cur, block = None, None, None, None
    for code, val in pairs:
        if code == "0":
            if cur is not None:
                ents.append(cur)
                cur = None
            v = val.strip()
            if v == "SECTION":
                section = "?"
            elif v == "ENDSEC":
                section = None
            elif v == "BLOCK" and section == "BLOCKS":
                block = ""
            elif v == "ENDBLK":
                block = None
            elif section in ("ENTITIES", "BLOCKS") and v not in ("BLOCK", "ENDBLK"):
                cur = {"type": v, "block": block, "g": []}
            elif section == "TABLES" and v == "LAYER":
                cur = {"type": "_LAYER", "block": None, "g": []}
            continue
        if section == "?" and code == "2":
            section = val.strip()
            continue
        if section == "HEADER":
            if code == "9":
                var = val.strip()
                header[var] = []
            elif var:
                header[var].append(val.strip())
            continue
        if section == "BLOCKS" and block == "" and code == "2":
            block = val.strip()
        if cur is not None:
            cur["g"].append((code, val))
    if cur is not None:
        ents.append(cur)

    def first(e, c, default=None):
        for k, v in e["g"]:
            if k == c:
                return v
        return default

    def pt(e, cx="10", cy="20"):
        x, y = first(e, cx), first(e, cy)
        return f"({_num(x)}, {_num(y)})" if x is not None and y is not None else "(?)"

    layers = [first(e, "2", "?").strip() for e in ents if e["type"] == "_LAYER"]
    ents = [e for e in ents if e["type"] != "_LAYER"]
    model = [e for e in ents if e["block"] is None and first(e, "67", "0").strip() != "1"]
    paper = [e for e in ents if e["block"] is None and first(e, "67", "0").strip() == "1"]
    units = (header.get("$INSUNITS") or ["?"])[0]
    xs, ys = [], []
    for e in model:  # extents from the geometry: the header's are often stale or unset
        allow_secondary = e["type"] not in ("TEXT", "MTEXT")
        for k, v in e["g"]:
            try:
                if k == "10" or (allow_secondary and k == "11"):
                    xs.append(float(v))
                elif k == "20" or (allow_secondary and k == "21"):
                    ys.append(float(v))
            except ValueError:
                pass
    ext = f"; drawn extents ({_num(min(xs))}, {_num(min(ys))}) to ({_num(max(xs))}, {_num(max(ys))})" if xs and ys else ""
    out = [f"[DXF {(header.get('$ACADVER') or ['?'])[0]}; units: {_INSUNITS.get(units, units)} ($INSUNITS={units}){ext}]"]
    out.append(f"[Layers ({len(layers)}): {', '.join(layers[:80])}]")
    for label, group in (("model space", model), ("paper space", paper)):
        if group:
            out.append(f"[Entities in {label}: "
                       + ", ".join(f"{k} x{v}" for k, v in _rc.Counter(e["type"] for e in group).most_common(20))
                       + "; by layer: "
                       + ", ".join(f"{k} x{v}" for k, v in _rc.Counter(first(e, "8", "0").strip() for e in group).most_common(25))
                       + "]")
    blocks = _rc.Counter(e["block"] for e in ents if e["block"] and not e["block"].startswith("*"))
    if blocks:
        out.append("[Blocks defined: " + ", ".join(f"{k} ({v} entities)" for k, v in blocks.most_common(30)) + "]")

    def text_of(e):
        if e["type"] == "MTEXT":
            return _mtext_clean("".join(v for k, v in e["g"] if k == "3") + (first(e, "1", "") or ""))
        return _mtext_clean(first(e, "1", "") or "")

    texts = []
    for e in ents:
        if e["type"] in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF"):
            t = text_of(e).strip()
            if not t:
                continue
            try:
                y, x = float(first(e, "20", 0)), float(first(e, "10", 0))
            except ValueError:
                y = x = 0.0
            where = f"block {e['block']}" if e["block"] is not None else (
                "paper" if first(e, "67", "0").strip() == "1" else "model")
            tag = f"{first(e, '2', '').strip()}=" if e["type"] in ("ATTRIB", "ATTDEF") else ""
            texts.append((where != "model", where, -y, x,
                          f"{first(e, '8', '0').strip()} @ {pt(e)}{'' if where == 'model' else f' [{where}]'}: {tag}{t}"))
    texts.sort(key=lambda r: r[:4])
    out.append("")
    out.append(f"Text ({len(texts)} items, top to bottom; layer @ insertion point):")
    out += [r[4] for r in texts]
    dims = [e for e in ents if e["type"] == "DIMENSION" and e["block"] is None]
    if dims:
        out.append("")
        out.append(f"Dimensions ({len(dims)}; measured value, shown text, between points):")
        for e in dims:
            shown = _mtext_clean(first(e, "1", "") or "").strip()
            out.append(f"{first(e, '8', '0').strip()}: {_num(first(e, '42', '?'))}"
                       + (f" shown as '{shown}'" if shown and shown != "<>" else "")
                       + f" from {pt(e, '13', '23')} to {pt(e, '14', '24')}")
    inserts = [e for e in ents if e["type"] == "INSERT" and e["block"] is None]
    if inserts:
        out.append("")
        out.append(f"Block inserts ({len(inserts)}):")
        for e in inserts[:300]:
            out.append(f"{first(e, '2', '?').strip()} on {first(e, '8', '0').strip()} at {pt(e)}"
                       + (f" rot {_num(first(e, '50'))}" if first(e, "50") else "")
                       + (f" scale {_num(first(e, '41'))}" if first(e, "41") not in (None, "1", "1.0") else ""))
    out.append("")
    out.append("Geometry (model space; layer, coordinates):")
    size = sum(len(x) for x in out)
    for e in model:
        t, lay = e["type"], first(e, "8", "0").strip()
        if t == "LINE":
            line = f"LINE {lay} {pt(e)} to {pt(e, '11', '21')}"
        elif t in ("CIRCLE", "ARC"):
            line = f"{t} {lay} center {pt(e)} r {_num(first(e, '40', '?'))}" + (
                f" from {_num(first(e, '50'))} to {_num(first(e, '51'))} deg" if t == "ARC" else "")
        elif t == "LWPOLYLINE":
            xs = [v for k, v in e["g"] if k == "10"]
            ys = [v for k, v in e["g"] if k == "20"]
            closed = int(float(first(e, "70", "0") or 0)) & 1
            line = f"LWPOLYLINE {lay}{' closed' if closed else ''} " + " ".join(
                f"({_num(x)}, {_num(y)})" for x, y in zip(xs[:60], ys[:60])) + (" ..." if len(xs) > 60 else "")
        elif t in ("POINT", "SOLID", "HATCH", "SPLINE", "ELLIPSE", "POLYLINE"):
            line = f"{t} {lay} at {pt(e)}"
        else:
            continue
        out.append(line)
        size += len(line) + 1
        if size > limit:
            out.append("[... more geometry: parse the DXF itself (group codes 10/20 = x/y) ...]")
            break
    return "\n".join(out)[:limit]


class _Segs:
    """Reads across a BIFF record and its CONTINUE records."""

    def __init__(self, segs, pos=0):
        self.segs, self.i, self.p = segs, 0, pos

    def take(self, n):
        out = b""
        while n > 0:
            while self.i < len(self.segs) and self.p >= len(self.segs[self.i]):
                self.i, self.p = self.i + 1, 0
            if self.i >= len(self.segs):
                raise EOFError("SST ended early")
            b = self.segs[self.i][self.p:self.p + n]
            self.p += len(b)
            n -= len(b)
            out += b
        return out

    def chars(self, cch, high):
        out = []
        while cch > 0:
            if self.p >= len(self.segs[self.i]):
                self.i, self.p = self.i + 1, 0
                if self.i >= len(self.segs):
                    raise EOFError("SST ended early")
                high = self.segs[self.i][0] & 1  # a string continued in a CONTINUE gets a new flags byte
                self.p = 1
            w = 2 if high else 1
            k = min(cch, (len(self.segs[self.i]) - self.p) // w)
            if k == 0:
                self.p = len(self.segs[self.i])
                continue
            b = self.segs[self.i][self.p:self.p + k * w]
            self.p += k * w
            cch -= k
            out.append(b.decode("utf-16-le" if high else "latin-1"))
        return "".join(out)


def _ole_stream(data, wanted=("Workbook", "Book")):
    import struct
    if data[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ValueError("not an OLE2 compound file (maybe HTML or CSV saved as .xls: open it as text)")
    ss = 1 << struct.unpack_from("<H", data, 0x1E)[0]
    mss = 1 << struct.unpack_from("<H", data, 0x20)[0]
    nfat, dir0, _txn, cutoff, minifat0, _nmini, difat0, _ndifat = struct.unpack_from("<8I", data, 0x2C)

    def sector(i):
        return data[(i + 1) * ss:(i + 2) * ss]

    difat = list(struct.unpack_from("<109I", data, 0x4C))
    s, guard = difat0, 0
    while s < 0xFFFFFFFA and guard < 10000:
        vals = struct.unpack(f"<{ss // 4}I", sector(s))
        difat += vals[:-1]
        s, guard = vals[-1], guard + 1
    fat = []
    for f in [x for x in difat if x < 0xFFFFFFFA][:nfat]:
        fat += struct.unpack(f"<{ss // 4}I", sector(f))

    def chain(start, table):
        s, seen = start, 0
        while s < 0xFFFFFFFA and s < len(table) and seen <= len(table):
            yield s
            s, seen = table[s], seen + 1

    dirs = b"".join(sector(s) for s in chain(dir0, fat))
    entries = []
    for off in range(0, len(dirs) - 127, 128):
        e = dirs[off:off + 128]
        nlen = struct.unpack_from("<H", e, 0x40)[0]
        name = e[:max(nlen - 2, 0)].decode("utf-16-le", "replace")
        entries.append((name, e[0x42], struct.unpack_from("<I", e, 0x74)[0], struct.unpack_from("<I", e, 0x78)[0]))
    if any(n == "EncryptedPackage" for n, *_ in entries):
        raise ValueError("encrypted workbook")
    for name, typ, start, size in entries:
        if typ == 2 and name in wanted:
            if size < cutoff:
                minifat = []
                for s in chain(minifat0, fat):
                    minifat += struct.unpack(f"<{ss // 4}I", sector(s))
                ministream = b"".join(sector(s) for s in chain(entries[0][2], fat))
                return b"".join(ministream[s * mss:(s + 1) * mss] for s in chain(start, minifat))[:size]
            return b"".join(sector(s) for s in chain(start, fat))[:size]
    raise ValueError("no Workbook stream (not an Excel 97-2003 file)")


_XL_DATE_IDS = set(range(14, 23)) | {45, 46, 47}


def _xls_text(path, limit):
    """Excel 97-2003 (.xls, BIFF8): every sheet as rows of ' | '-joined cells, like the .xlsx text."""
    import datetime, struct
    with io.BytesIO(path) as f:
        wb = _ole_stream(f.read())
    recs, i = [], 0
    while i + 4 <= len(wb):
        t, n = struct.unpack_from("<HH", wb, i)
        recs.append((i, t, wb[i + 4:i + 4 + n]))
        i += 4 + n
    if not recs or recs[0][1] != 0x809 or struct.unpack_from("<H", recs[0][2], 0)[0] != 0x600:
        raise ValueError("not BIFF8 (Excel 5.0/95 or older): convert the file or use a library")

    def ustr(b, pos, lenbytes=2):
        cch = b[pos] if lenbytes == 1 else struct.unpack_from("<H", b, pos)[0]
        flags = b[pos + lenbytes]
        pos += lenbytes + 1
        if flags & 1:
            return b[pos:pos + 2 * cch].decode("utf-16-le", "replace")
        return b[pos:pos + cch].decode("latin-1")

    sheets, sst, xfs, fmts = {}, [], [], {}
    for k, (off, t, d) in enumerate(recs):
        if t == 0x2F:
            raise ValueError("password-protected workbook")
        if t == 0x85:
            sheets[struct.unpack_from("<I", d, 0)[0]] = ustr(d, 6, 1)
        elif t == 0x41E:
            fmts[struct.unpack_from("<H", d, 0)[0]] = ustr(d, 2)
        elif t == 0xE0:
            xfs.append(struct.unpack_from("<H", d, 2)[0])
        elif t == 0xFC:
            segs = [d]
            for _o, t2, d2 in recs[k + 1:]:
                if t2 != 0x3C:
                    break
                segs.append(d2)
            rd = _Segs(segs, 8)
            for _ in range(struct.unpack_from("<I", d, 4)[0]):
                try:
                    cch = struct.unpack("<H", rd.take(2))[0]
                    flags = rd.take(1)[0]
                    runs = struct.unpack("<H", rd.take(2))[0] if flags & 8 else 0
                    ext = struct.unpack("<I", rd.take(4))[0] if flags & 4 else 0
                    sst.append(rd.chars(cch, flags & 1))
                    rd.take(4 * runs + ext)
                except EOFError:
                    break

    def is_date(xf):
        if xf >= len(xfs):
            return False
        f = xfs[xf]
        if f in _XL_DATE_IDS:
            return True
        code = _re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", fmts.get(f, "")).lower()
        return bool(code) and bool(_re.search(r"[dy]|h+:m|m+:s", code))

    def show(v, xf):
        if isinstance(v, float):
            if is_date(xf) and 0 < v < 2958466:
                dt = datetime.datetime(1899, 12, 30) + datetime.timedelta(days=v)
                return dt.strftime("%Y-%m-%d %H:%M:%S" if v % 1 else "%Y-%m-%d")
            return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)
        return str(v)

    def rk(v):
        if v & 2:
            x = float(struct.unpack("<i", struct.pack("<I", v & 0xFFFFFFFC))[0] >> 2)
        else:
            x = struct.unpack("<d", b"\0\0\0\0" + struct.pack("<I", v & 0xFFFFFFFC))[0]
        return x / 100 if v & 1 else x

    out, cells, name, pending = [], None, None, None
    size = 0

    def flush():
        nonlocal size
        if cells is None:
            return
        out.append(f"--- Sheet: {name} ---")
        rows = {}
        for (r, c), v in cells.items():
            rows.setdefault(r, {})[c] = v
        for r in sorted(rows):
            row = rows[r]
            line = " | ".join(row.get(c, "") for c in range(max(row) + 1))
            if line.strip(" |"):
                out.append(line)
                size += len(line) + 1
            if size > limit:
                out.append("[... rows truncated ...]")
                break

    for off, t, d in recs[1:]:
        if t == 0x809 and off in sheets:
            flush()
            cells, name = {}, sheets[off]
            continue
        if cells is None or len(d) < 6:
            if t == 0x207 and pending and cells is not None:
                cells[pending[0]] = ustr(d, 0)
                pending = None
            continue
        r, c, xf = struct.unpack_from("<HHH", d, 0)
        if t == 0xFD:
            idx = struct.unpack_from("<I", d, 6)[0]
            cells[(r, c)] = sst[idx] if idx < len(sst) else ""
        elif t == 0x203:
            cells[(r, c)] = show(struct.unpack_from("<d", d, 6)[0], xf)
        elif t == 0x27E:
            cells[(r, c)] = show(rk(struct.unpack_from("<I", d, 6)[0]), xf)
        elif t == 0xBD:
            last = struct.unpack_from("<H", d, len(d) - 2)[0]
            for j in range(last - c + 1):
                x, v = struct.unpack_from("<HI", d, 4 + 6 * j)
                cells[(r, c + j)] = show(rk(v), x)
        elif t == 0x204:
            cells[(r, c)] = ustr(d, 6)
        elif t == 0x205:
            val, kind = d[6], d[7]
            cells[(r, c)] = ("TRUE" if val else "FALSE") if kind == 0 else \
                {0: "#NULL!", 7: "#DIV/0!", 15: "#VALUE!", 23: "#REF!", 29: "#NAME?", 36: "#NUM!", 42: "#N/A"}.get(val, "#ERR")
        elif t == 0x06:
            res = d[6:14]
            if res[6:8] == b"\xff\xff":
                kind = res[0]
                if kind == 0:
                    pending = ((r, c),)
                elif kind == 1:
                    cells[(r, c)] = "TRUE" if res[2] else "FALSE"
                elif kind == 2:
                    cells[(r, c)] = "#ERR"
            else:
                cells[(r, c)] = show(struct.unpack("<d", res)[0], xf)
        elif t == 0x207 and pending:
            cells[pending[0]] = ustr(d, 0)
            pending = None
    flush()
    note = "[Excel 97-2003 workbook: cell values as stored; formulas show their last calculated results]"
    return (note + "\n" + "\n".join(out))[:limit]


def extra_text(path, ext, limit=4_000_000):
    """Returns the text of a file in one of EXTRA_EXTS (raises on unreadable input)."""
    if ext == ".eml":
        return _eml_text(path, limit)
    if ext == ".ics":
        return _ics_text(path, limit)
    if ext == ".pptx":
        return _pptx_text(path, limit)
    if ext == ".fcstd":
        return _fcstd_text(path, limit)
    if ext in (".step", ".stp", ".ifc"):
        return _p21_text(path, limit)
    if ext == ".dxf":
        return _dxf_text(path, limit)
    if ext == ".xls":
        return _xls_text(path, limit)
    with io.TextIOWrapper(io.BytesIO(path),encoding="utf-8-sig",errors="replace") as f:
        txt = f.read(limit)
    if ext in (".htm", ".html"):
        return _strip_html(txt)
    if ext == ".rtf":
        txt = _re.sub(r"\\[a-z]+-?\d* ?|[{}]", "", txt)
    return txt

# End adapted code.
PRIMARY={".docx",".xlsx",".pdf",".txt",".md",".csv",".tsv",".dxf",".ifc",".png",".jpg",".json",".zip",".ics",".dwg"}

def lines(name,b,page=0):
    ext=PurePosixPath(name).suffix.lower()
    if ext in EXTRA_EXTS and ext not in {".tsv",".ics"}:
        if ext in (".fcstd",".pptx"):
            with zipfile.ZipFile(io.BytesIO(b)) as z:
                if len(z.infolist())>3000 or sum(a.file_size for a in z.infolist())>64<<20:raise ValueError()
                for a in z.infolist():
                    if a.filename.lower().endswith(".xml") and b"<!ENTITY" in z.read(a).upper():raise ValueError()
        for i,line in enumerate(extra_text(b,ext,2000000).splitlines(),1):
            yield f"extract{i}",line
        if ext not in (".dxf",".ifc",".step",".stp"):return
    if ext in (".txt",".md",".csv",".tsv",".ics",".json",".xml",".dxf",".ifc",".step",".stp",".py",".cc",".hh",".ply",""):
        if b"\0" in b[:4096]:raise ValueError("binary")
        for i,line in enumerate(io.TextIOWrapper(io.BytesIO(b),encoding="utf-8-sig"),1):
            yield f"L{i}",line.rstrip()
        return
    if ext==".pdf":
        try:
            import contextlib,io as _stream
            with contextlib.redirect_stdout(_stream.StringIO()):
                try:import pymupdf as fitz
                except ImportError:import fitz
        except ImportError:
            # Fixed executable, no filename arguments, no shell. Some project images only ship Poppler.
            import subprocess
            start=page or 1
            if os.path.isfile("/usr/bin/pdftotext"):
                proc=subprocess.run(["/usr/bin/pdftotext","-q","-f",str(start),"-l",str(page or 16),
                                     "-enc","UTF-8","-","-"],input=b,stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL,timeout=1.4,env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"})
                if proc.returncode:raise ValueError()
                pages=proc.stdout[:2000000].decode("utf8","replace").split("\f")
            else:
                from pypdf import PdfReader
                doc=PdfReader(io.BytesIO(b))
                pages=[doc.pages[i].extract_text() or "" for i in ([page-1] if page else range(min(len(doc.pages),16)))]
            for i,text in enumerate(pages,start):
                for k,line in enumerate(text.splitlines(),1):
                    if line.strip():yield f"p{i}.{k}",line[:2000]
        else:
            with fitz.open(stream=b,filetype="pdf") as doc:
                for i in ([page-1] if page else range(min(len(doc),16))):
                    for k,line in enumerate(doc[i].get_text().splitlines(),1):
                        if line.strip():yield f"p{i+1}.{k}",line[:2000]
    elif ext in (".docx",".xlsx",".zip"):
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            def part(k):
                limit=(12 if k.startswith("xl/worksheets/") else 6)<<20
                if z.getinfo(k).file_size>limit:raise ValueError()
                data=z.read(k)
                if b"<!" in data or b"\0" in data:raise ValueError()
                return ET.fromstring(data)
            if ext==".zip":
                for i,m in enumerate(z.infolist()):yield f"member{i}",m.filename
            elif ext==".docx":
                for i,p in enumerate(part("word/document.xml").iterfind(".//{*}p"),1):
                    yield f"para{i}","".join(t.text or "" for t in p.iterfind(".//{*}t"))[:2000]
                for partname in sorted(z.namelist()):
                    if re.fullmatch(r"word/(?:header|footer|footnotes|endnotes)\d*\.xml",partname):
                        for i,p in enumerate(part(partname).iterfind(".//{*}p"),1):
                            yield f"{partname}:{i}","".join(t.text or "" for t in p.iterfind(".//{*}t"))[:2000]
            else:
                shared=[]
                if "xl/sharedStrings.xml" in z.namelist():
                    shared=["".join(s.itertext())[:1200] for s in part("xl/sharedStrings.xml")]
                for k in [q for q in z.namelist() if re.fullmatch("xl/worksheets/sheet[0-9]+.xml",q)]:
                    for c in part(k).iterfind(".//{*}c"):
                        v=c.findtext("{*}v","")
                        if c.get("t")=="s":v=shared[int(v)]
                        if c.get("t")=="inlineStr":v="".join(c.itertext())
                        yield k.split("/")[-1]+"!"+c.get("r","?"),(c.findtext("{*}f","")+" "+v).strip()
    else:raise ValueError()

def diversify(names):
    # Round robin across source directories and formats. Within a class, look for
    # likely changes first. A revision-like filename does not establish priority.
    groups={}
    pattern=r"(?i)amend|supersed|addend|revis|issue|errat|bulletin|clarif|(?:^|[ _.-])rev[ _.-]*[0-9a-z]"
    for path in names:
        z=PurePosixPath(path)
        groups.setdefault((z.parent,z.suffix.lower()),[]).append(path)
    queues=[sorted(seq,key=lambda p:not re.search(pattern,PurePosixPath(p).name)) for seq in groups.values()]
    return [q[i] for i in range(max(map(len,queues),default=0)) for q in queues if i<len(q)]

def collect(root,query):
    if root=="/" or not root.startswith("/") or os.path.realpath(root)!=root:raise ValueError()
    if isinstance(query,dict):
        # Explicit solver pagination over all accessible paths, including those outside the pinned review index.
        skip=int(query["offset"]);out=[];total=0
        if skip<0:raise ValueError()
        for folder,dirs,names in os.walk(root,followlinks=False):
            dirs[:]=sorted(d for d in dirs if d!="output" and allowed(d) and not os.path.islink(os.path.join(folder,d)))
            for name in sorted(names):
                path=str(PurePosixPath(folder,name).relative_to(root))
                if not allowed(path) or os.path.islink(os.path.join(folder,name)):continue
                if total>=skip:
                    if len(out)==32:return dict(paths=out,next_cursor=total,scope="live paths only")
                    out.append(path)
                total+=1
        return dict(paths=out,next_cursor=None,scope="live paths only")
    if query:
        result=[]
        for q in query[:5]:
            row={"id":q["id"],"matches":[],"status":"unavailable"}
            result.append(row)
            try:
                b=read(root,q["path"])
                h=hashlib.sha256(b).hexdigest()
                if h!=q["sha256"]:
                    row["status"]="source_changed"
                    continue
                row.update(status="partial",sha256=h)
                needle=q.get("find","").casefold()
                name=q["path"]
                if q.get("member"):
                    if not name.lower().endswith(".zip") or not allowed(q["member"]):raise ValueError()
                    with zipfile.ZipFile(io.BytesIO(b)) as z:
                        part=z.getinfo(q["member"])
                        if part.file_size>10<<20 or z.namelist().count(q["member"])!=1:raise ValueError()
                        name=q["member"]
                        b=z.read(part)
                row["scope"]="selected text, no negative inference from zero matches"
                for loc,line in lines(name,b,q.get("page",0)):
                    if line.strip() and needle in (loc+" "+line).casefold():
                        # Center a long row on the actual match. Keep the original locator.
                        start=max(0,line.casefold().find(needle)-95) if needle else 0
                        row["matches"].append([loc,line[start:start+260]])
                        if len(row["matches"])==5:break
            except Exception:row["status"]="unsupported"
        return result
    files=[]
    possible=[]
    count=0
    overflow=False
    templates=[]
    extras=[]
    for folder,dirs,names in os.walk(root,followlinks=False):
        count+=1
        if "output" in dirs and not os.path.islink(os.path.join(folder,"output")):
            for n in sorted(os.listdir(os.path.join(folder,"output")))[:20]:
                name=str(PurePosixPath(folder,"output",n).relative_to(root))
                if allowed(name) and len(templates)<20:
                    try:templates.append(dict(path=name,sha256=hashlib.sha256(read(root,name)).hexdigest(),role="delivery_seed"))
                    except Exception:pass
        dirs[:]=sorted(d for d in dirs if d!="output" and allowed(d) and not os.path.islink(os.path.join(folder,d)))[:60]
        for name in sorted(names):
            path=str(PurePosixPath(folder,name).relative_to(root))
            if allowed(path):
                group=possible if PurePosixPath(path).suffix.lower() in PRIMARY else extras
                if len(group)<240:group.append(path)
                else:overflow=True
        if count>=120:break
    import time
    until=time.monotonic()+4.3
    stale=r"(?i)\b(?:obsolete|old|void|superseded|withdrawn|archive)\b"
    def rank(name):return bool(re.search(stale,name.replace("_"," ")))
    order=sorted(diversify(possible),key=rank)
    ordered=(order[:64]+sorted(diversify(extras),key=rank)+order[64:])[:240]
    if len(order)+len(extras)>240:
        # New formats must never evict an existing pinned source.
        ordered=order+sorted(diversify(extras),key=rank)[:240-len(order)]
        overflow=True
    deferred=[]
    cache={}
    for j,name in enumerate(ordered):
        item={"id":"S"+str(j),"path":name,"status":"deferred","reason":"on_demand"}
        (files if j<64 else deferred).append(item)
        if rank(name):item["version_hint"]="possibly_superseded"
        if time.monotonic()>until:
            item.update(status="unread",reason="deadline");continue
        try:
            b=read(root,name)
            h=hashlib.sha256(b).hexdigest()
            item.update(sha256=h,size=len(b))
            key=(h,PurePosixPath(name).suffix.lower())
            if key in cache:item["same_content"]=cache[key]
            else:cache[key]=item["id"]
        except Exception:item.update(status="unread",reason="unavailable_or_limit")
    budget=48<<20
    for obj in files:
        name=obj["path"]
        if "sha256" not in obj:continue
        obj.update(status="unread",reason="deadline")
        if time.monotonic()>until:continue
        try:
            if obj.get("same_content"):
                original=files[int(obj["same_content"][1:])]
                obj.update({k:v for k,v in original.items() if k in ("status","reason","signals","signals_seen")})
                if "reason" not in original:obj.pop("reason",None)
                continue
            b=read(root,name)
            if hashlib.sha256(b).hexdigest()!=obj["sha256"]:
                obj["reason"]="source_changed";continue
            if name.lower().endswith((".png",".jpg",".jpeg",".dwg")):
                obj["reason"]="visual_or_binary";continue
            if len(b)>budget:
                obj.update(status="deferred",reason="scan_bytes")
                continue
            budget-=len(b)
            cues=[]
            hits=0
            text_seen=False
            tail={}
            for loc,line in lines(name,b):
                if name.lower().endswith(".xlsx") and "!" in loc:
                    label=loc.split("!")[0]
                    if label in tail or len(tail)<4:tail[label]=[loc,line[:64]]
                elif name.lower().endswith(".eml") and re.match("(?i)^(?:from|date|subject):",line):
                    if len(tail)<3:tail[loc]=[loc,line[:64]]
                if line.strip():text_seen=True
                if re.search(r"(?i)\b(?:shall|must|except|limit|revis\w*|supersed\w*|amend\w*|minimum|maximum|prohibited|unless|effective|applicable|until|at least|not exceed|no more than|permission|authorized|signed|clearance)\b|[≤≥]",line):
                    hits+=1
                    if len(cues)<4:cues.append([loc,line.strip()[:192]])
                if hits>=200 or time.monotonic()>until:break
            if tail:obj["edge"]=list(tail.values())[:2]
            if text_seen:obj.pop("reason",None);obj.update(status="partial",signals=cues,signals_seen=hits)
            else:obj["reason"]="no_extractable_text"
        except Exception as err:obj["reason"]="unavailable_or_limit_"+type(err).__name__
    # A version name is a lead only. Retain collisions with other paths.
    stems={}
    for r in files+deferred:
        stem=re.sub(r"(?i)(?:[ ._-]+(?:rev(?:ision)?|ver(?:sion)?|issue|v)[ ._-]*[0-9a-z]+)+$","",PurePosixPath(r["path"]).stem)
        stems.setdefault(stem.casefold(),[]).append(r)
    for items in stems.values():
        if len(items)>1:
            for r in items:r["related"]=[a["id"] for a in items if a!=r][:4]
    return {"templates":templates,"deferred":deferred,"seen":len(ordered),"files":files,"bounded":True,
            "unindexed_examples":ordered[64:72],
            "omitted":len(ordered)-len(files),"scan_limit":count>=120 or overflow or len(ordered)>=240}

if __name__=="__main__":
    result=collect(*json.loads(sys.argv[1]))
    out=json.dumps(result,ensure_ascii=False,separators=(",",":"))
    if len(out.encode())>39000 and isinstance(result,dict) and "files" in result:
        import base64,zlib
        out=json.dumps({"packed":base64.b64encode(zlib.compress(out.encode(),3)).decode()})
    print(out)
