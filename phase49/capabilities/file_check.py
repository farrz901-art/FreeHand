"""Read-only table checks. Executed with python -I -B in the task, never on its host."""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import stat
import sys
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal, localcontext
from pathlib import PurePosixPath

MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 20000
SAMPLES = 6


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_regular(name, work, scratch):
    """Resolve file descriptors under the two permitted task-side directories."""
    path = PurePosixPath(work) / name
    require(name and path.anchor == "/" and ".." not in path.parts and
            any(path != PurePosixPath(p) and path.is_relative_to(p) for p in (work, scratch)),
            "Use a regular file under workdir or session scratch")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for i, part in enumerate(path.parts[1:], 2):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if i < len(path.parts):
                flags |= os.O_DIRECTORY
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_size <= MAX_BYTES, "Need a regular file <=8 MiB")
        with os.fdopen(os.dup(fd), "rb") as src:
            data = src.read(MAX_BYTES + 1)
        after = os.fstat(fd)
        require(len(data) == info.st_size == after.st_size and info.st_mtime_ns == after.st_mtime_ns,
                "File changed during read")
        return data
    finally:
        os.close(fd)


def member(raw, key):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        matches = [i for i in z.infolist() if i.filename == key and not i.is_dir()]
        require(len(matches) == 1, "Need one exact archive member, including any folder prefix")
        info = matches[0]
        require(info.file_size <= MAX_BYTES, "Member exceeds 8 MiB")
        with z.open(info) as stream:
            data = stream.read(MAX_BYTES + 1)
        require(len(data) == info.file_size, "Incomplete member")
        return data


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "Duplicate JSON key")
    return result


def rows(name, raw, sub):
    if name.lower().endswith(".csv"):
        require(not sub, "Use #path only for JSON")
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        cols = next(reader, [])
        require(cols and all(cols) and len(cols) == len(set(cols)), "Missing or duplicate CSV header")
        for i, values in enumerate(reader, 2):
            if not values:
                continue
            require(len(values) == len(cols), "Ragged CSV record")
            yield str(i), dict(zip(cols, values))
        return
    require(name.lower().endswith(".json"), "Compare .csv or .json tables")
    obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique, parse_float=Decimal,
                     parse_constant=lambda _: require(False, "Non-finite number"))
    if sub:
        for key in sub.split("."):
            require(isinstance(obj, dict) and key in obj, "Missing JSON table")
            obj = obj[key]
    require(isinstance(obj, (list, dict)), "JSON must contain an array or keyed object")
    for key, row in (obj.items() if isinstance(obj, dict) else enumerate(obj)):
        require(isinstance(row, dict), "Expected JSON object rows, use #path to pick a table")
        if isinstance(obj, dict):
            require("@key" not in row, "Reserved JSON column @key")
            row = {"@key": key, **row}
        yield str(key), row


def cell(row, key):
    if key in row:
        v = row[key]
    else:
        v = row
        for part in key.split("."):
            require(isinstance(v, dict) and part in v, "Field missing: " + key[:60])
            v = v[part]
    require(isinstance(v, (str, int, Decimal)) and type(v) is not bool and str(v).strip(),
            "Missing scalar: " + key[:60])
    return str(v).strip()


def number(x):
    require(re.fullmatch(r"[+-]?(?:[0-9]{1,18}(?:\.[0-9]{0,12})?|\.[0-9]{1,12})", x),
            "Use finite plain decimal values (up to 18+12 digits)")
    return Decimal(x)


def mapping(spec):
    a, sep, b = spec.partition("=")
    require(a and (not sep or b) and "=" not in b, "Use field or left=right")
    return a, b if sep else a


def index(table, keys, metric, filters, aggregate):
    found = {}
    where = []
    for constraint in filters:
        k, sep, v = constraint.partition("=")
        require(k and sep and v, "Filters use field=value")
        where.append((k, v))
    size = kept = 0
    for size, (locator, row) in enumerate(table, 1):
        require(size <= MAX_ROWS, "Table exceeds 20000 rows")
        if not all(cell(row, k) == v for k, v in where):
            continue
        identity = tuple(cell(row, k) for k in keys)
        require(sum(map(len, identity)) <= 128, "Key too long")
        value = number(cell(row, metric))
        require(aggregate or identity not in found, "Duplicate key, use more key fields or explicit --sum")
        if identity in found:
            found[identity][0] += value
        else:
            found[identity] = [value, locator[:80]]
        kept += 1
    require(kept, "No selected records on one side; check filters and table")
    return found, {"rows": size, "selected": kept, "keys": len(found)}


def object_keys(table, spec):
    keys = spec.split(",")
    universe = set()
    for size, (_, row) in enumerate(table, 1):
        require(size <= MAX_ROWS, "Reference exceeds 20000 rows")
        identity = tuple(cell(row, k) for k in keys)
        require(sum(map(len, identity)) <= 128 and identity not in universe,
                "Ambiguous reference: use a unique, short composite key")
        universe.add(identity)
    require(universe, "Empty reference")
    return universe


def compare(left, right, args, reference=None):
    require(args.by and args.value, "Use --by key[,key] --value a=b")
    pairs = [mapping(s) for s in args.by.split(",")]
    if reference is not None:
        require(len(args.scope_key.split(",")) == len(pairs), "Reference key width differs")
    tol, factor = number(args.tol), number(args.factor)
    require(tol >= 0 and factor != 0, "Need nonnegative tolerance and nonzero factor")
    with localcontext() as ctx:
        ctx.prec = 96
        a, ls = index(left, [k[0] for k in pairs], mapping(args.value)[0], args.left, args.sum in ("both", "left"))
        b, rs = index(right, [k[1] for k in pairs], mapping(args.value)[1], args.right, args.sum in ("both", "right"))
        counts, samples = {}, []
        compared = 0
        for key in sorted(set(a) | set(b) | (reference or set())):
            detail = {}
            if reference is not None and key not in reference:
                kind = "outside_reference"
            elif key not in a and key not in b:
                kind = "missing_both"
            elif key not in a:
                kind = "zero_only_right" if not b[key][0] else "missing_left"
                detail = {"right": str(b[key][0])}
            elif key not in b:
                kind = "zero_only_left" if not a[key][0] else "missing_right"
                detail = {"left_scaled": str(a[key][0] * factor)}
            else:
                compared += 1
                x, y = a[key][0] * factor, b[key][0]
                diff = y - x
                if {"equal": abs(diff) <= tol, "changed": abs(diff) > tol,
                    "le": x <= y + tol, "ge": x + tol >= y}[args.expect]:
                    continue
                kind = "unchanged" if args.expect == "changed" else "difference"
                detail = {"left_scaled": str(x), "right": str(y), "right_minus_left": str(diff)}
            counts[kind] = counts.get(kind, 0) + 1
            if len(samples) < SAMPLES:
                samples.append(dict(key=key, issue=kind, left_at=a[key][1] if key in a else None,
                                    right_at=b[key][1] if key in b else None, **detail))
        return dict(mode="compare", left=ls, right=rs, compared=compared, paired=len(a.keys() & b.keys()),
                    reference_keys=len(reference) if reference is not None else None,
                    expect=args.expect, factor=str(factor), tolerance=str(tol), counts=counts,
                    flagged=sum(counts.values()), samples=samples,
                    scope="Selected fields only. Check units, applicability, missing sources and shared assumptions.")


# Narrowly recognize QTY [unit] x $RATE in a single Word table cell.
DIGITS = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,18})(?:\.[0-9]{1,12})?"
PRODUCT = re.compile(r"^\s*(" + DIGITS + r")\s*(?:[A-Za-z(][A-Za-z0-9./²³_ ()″-]{0,24})?[×x*]\s*\$\s*(" + DIGITS + r")\s*$")
USD = re.compile(r"\s*(?:(?:exact|carried|rounded)\s*:?\s*)?\$\s*(" + DIGITS + r")\s*", re.I)
WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def lines(cell):
    # Preserve Word line/paragraph boundaries while joining style-split text runs.
    value = "".join((n.text or "") if n.tag == WORD+"t" else "\n" if
                    n.tag in (WORD+"p", WORD+"br", WORD+"cr", WORD+"tab") else ""
                    for n in cell.iter())
    return [s.strip() for s in value.splitlines() if s.strip()]


def money(raw):
    xml = member(raw, "word/document.xml")
    require(b"<!DOCTYPE" not in xml.upper() and b"<!ENTITY" not in xml.upper(), "Unsupported XML declaration")
    root = ET.fromstring(xml)
    records, flags, seen, skipped, compared = [], {}, 0, 0, 0
    for tab, table in enumerate(root.findall(".//{*}tbl"), 1):
        for rn, row in enumerate(table.findall("{*}tr"), 1):
            fields = [(col, s) for col, c in enumerate(row.findall("{*}tc"), 1)
                      if c.find(".//{*}tbl") is None for s in lines(c)]
            for i, (col, text) in enumerate(fields):
                match = PRODUCT.fullmatch(text)
                if not match:
                    if re.search(r"[×x*]\s*\$", text):
                        skipped += 1
                    continue
                seen += 1
                qty, rate = [number(v.replace(",", "")) for v in match.groups()]
                with localcontext() as ctx:
                    ctx.prec = 96
                    exact = qty * rate
                    values = []
                    for j, v in fields[i+1:i+4]:
                        x = USD.fullmatch(v)
                        if j > col + 1 or not x or (values and j != col and v.startswith("$")):
                            break
                        values.append(number(x.group(1).replace(",", "")))
                    if values:
                        compared += 1
                    # A correct intermediate must not mask an inconsistent carried amount.
                    def plausible(v):
                        return v == exact or (v == v.to_integral_value() and abs(v-exact) <= Decimal("0.5"))
                    bad = next((v for v in values if not plausible(v)), None)
                    if bad is not None:
                        kind, display = "difference", bad
                    elif exact in values:
                        continue
                    elif values:
                        kind, display = "rounding", values[0]
                    else:
                        kind, display = "no_amount", None
                    delta = display - exact if display is not None else None
                    flags[kind] = flags.get(kind, 0) + 1
                    if len(records) < SAMPLES:
                        records.append(dict(table=tab, row=rn, column=col, exact=str(exact),
                                            displayed=str(display) if display is not None else None,
                                            delta=str(delta) if delta is not None else None, issue=kind))
    return dict(mode="amounts", compared=compared, matched=seen, skipped_candidates=skipped, flagged=sum(flags.values()), counts=flags, samples=records,
                scope="USD quantity x rate and subsequent dollar cells only. Rounding may be intentional.")


def excerpt(name, raw, query):
    """Select one object, never infer absence from a failed search."""
    lower = name.lower()
    if lower.endswith((".txt", ".md", ".docx")):
        term = query.get("find")
        require(set(query) == {"file", "find"} and isinstance(term, str) and term.strip(),
                "Text needs one unique find phrase")
        if lower.endswith(".docx"):
            xml = ET.fromstring(member(raw, "word/document.xml"))
            texts = ("".join(t.text or "" for t in para.findall(".//{*}t")) for para in xml.iterfind(".//{*}p"))
            label = "paragraph"
        else:
            texts = raw.decode("utf-8-sig").splitlines()
            label = "line"
        hits = ((f"{label} {i}", t.strip()) for i, t in enumerate(texts, 1) if term in t)
    elif lower.endswith(".xlsx"):
        # Only explicit XML part numbers. Never treat a cached formula as verified.
        part, addr = query.get("part"), query.get("cell")
        require(set(query) == {"file", "part", "cell"} and type(part) is int and 1 <= part <= 9999
                and isinstance(addr, str) and re.fullmatch("[A-Z]{1,3}[1-9][0-9]{0,6}", addr),
                "Use a worksheet XML part number and a cell address")
        sheet = ET.fromstring(member(raw, f"xl/worksheets/sheet{part}.xml"))
        cells = [e for e in sheet.iterfind(".//{*}c") if e.get("r") == addr]
        if len(cells) != 1:
            return {"state": "ambiguous" if cells else "missing"}
        obj = cells[0]
        if obj.find("{*}f") is not None or obj.get("t", "n") not in ("s", "inlineStr", "str", "n"):
            return {"state": "unsupported_cell"}
        value = obj.findtext("{*}v") or ""
        if obj.get("t") == "s":
            strings = ET.fromstring(member(raw, "xl/sharedStrings.xml")).findall("{*}si")
            require(value.isascii() and value.isdigit() and int(value) < len(strings), "Bad string index")
            obj = strings[int(value)]
        if obj.get("t") in ("s", "inlineStr") or obj.tag.split("}")[-1] == "si":
            value = "".join(t.text or "" for t in obj.findall(".//{*}t"))
        hits = iter([(f"sheet{part}!{addr}", value)])
    else:
        where, field = query.get("where"), query.get("field")
        require(set(query) <= {"file", "where", "field", "aggregate"} and query.get("aggregate", "unique") in ("unique", "sum")
                and isinstance(field, str) and field and isinstance(where, dict) and where
                and all(isinstance(v, str) and v.strip() for v in where.values()),
                "Select a CSV or JSON row with exact string filters and a field")
        _, _, sub = query["file"].partition("#")
        def select():
            for i, (pos, row) in enumerate(rows(name, raw, sub)):
                require(i < MAX_ROWS, "Too many rows")
                if all(cell(row, k) == v for k, v in where.items()):
                    record_id = hashlib.sha256(json.dumps(row, default=str, sort_keys=True).encode()).hexdigest()
                    yield pos, cell(row, field), record_id
        hits = select()
        if query.get("aggregate") == "sum":
            with localcontext() as ctx:
                ctx.prec = 96
                matched, total = [], Decimal(0)
                for pos, raw_value, record_id in hits:
                    matched.append((pos, raw_value, record_id))
                    total += number(raw_value)
                if not matched:
                    return {"state":"missing"}
                if len(matched) == 1:
                    # Track a replacement even at the same row and quantity. Keep
                    # the row address for alias checks against a direct selector.
                    return {"state":"found", "at":matched[0][0], "value":format(total,"f"),
                            "member_digest":matched[0][2]}
                signature = hashlib.sha256(json.dumps(matched).encode()).hexdigest()
                return {"state":"found", "at":f"sum of {len(matched)} rows", "value":format(total,"f"),
                        "members":signature}
    hit = next(hits, None)
    if not hit or not hit[1].strip():
        return {"state": "missing"}
    if next(hits, None) is not None:
        return {"state": "ambiguous"}
    require(len(hit[1].encode()) <= 1200 and len(hit[0].encode()) <= 80, "Narrow the selected evidence")
    return {"state": "found", "at": hit[0], "value": hit[1]}


def trace(plan, load):
    """Resolve source and delivered values again on every call, including repeat checks."""
    data = load(plan)
    require(len(data) <= 16384, "Shorten evidence plan")
    cfg = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
    require(isinstance(cfg, dict) and set(cfg) <= {"facts", "tests", "question", "bindings", "obligations"}, "Use facts, tests and optional question")
    facts, tests, question = cfg.get("facts"), cfg.get("tests"), cfg.get("question", "")
    require(isinstance(facts, dict) and 2 <= len(facts) <= 12 and isinstance(tests, dict) and 1 <= len(tests) <= 8,
            "Use 2 to 12 facts and 1 to 8 tests")
    require(all(re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]{0,23}", k) for k in [*facts, *tests]), "Short IDs only")
    require(isinstance(question, str) and len(question.encode()) <= 480,
            "Use a short optional question")
    used, cache, observations, outcomes = set(), {}, {}, {}
    remaining = 24 << 20
    bound=cfg.get("bindings",{})
    require(isinstance(bound,dict) and set(bound)<=set(tests),"Unknown binding")
    obligations=cfg.get("obligations",list(tests))
    require(type(obligations)==list and len(obligations)<=64 and all(
        isinstance(k,str) and 0<len(k)<=50 for k in obligations),"Invalid obligation IDs")
    missing=sorted(set(obligations)-tests.keys())
    validation={}
    for test,items in bound.items():
        require(isinstance(items,dict) and set(items)<={"source","checker","generator","output","readback","parameters"}
                and items and all(type(n)==str and len(n)<=300 for n in items.values()),"Invalid file dependencies")
        validation[test]={}
        for role,name in items.items():
            if name not in cache:
                cache[name]=load(name)
                remaining-=len(cache[name])
                require(remaining>=0,"Too much evidence")
            validation[test][role]=hashlib.sha256(cache[name]).hexdigest()
    for key, query in facts.items():
        require(isinstance(query, dict), "Fact needs an object")
        spec = query.get("file")
        require(isinstance(spec, str) and spec.strip() and len(spec.encode()) <= 300, "Invalid source")
        src, sep, path = spec.partition("#")
        file, mark, part = src.partition("!")
        require(file and (not mark or part) and (not sep or path and src.lower().endswith(".json")), "Invalid member or path")
        if file not in cache:
            cache[file] = load(file)
            remaining -= len(cache[file])
        if mark and src not in cache:
            cache[src] = member(cache[file], part)
            remaining -= len(cache[src])
        require(remaining >= 0, "Narrow total source size")
        selector = {k:v for k,v in query.items() if k not in ("number_before", "after_text")}
        require("after_text" not in query or "number_before" in query, "after_text needs number_before")
        obs = excerpt(part if mark else file, cache[src], selector)
        if "where" in selector:
            obs["where"] = selector["where"]
        if "number_before" in query:
            end, start = query["number_before"], query.get("after_text", "")
            require(isinstance(end,str) and end.strip() and isinstance(start,str)
                    and "aggregate" not in selector, "Use literal number anchors on a single observation")
            if obs["state"] == "found":
                text = obs["value"]
                region = text.partition(start)[2] if start else text
                if start and text.count(start) > 1 or region.count(end) > 1:
                    obs["state"] = "ambiguous"
                elif end not in region:
                    obs["state"] = "missing"
                else:
                    tokens = region.partition(end)[0].split()
                    require(tokens and not (len(tokens)>1 and re.search(r"\d$", tokens[-2])),
                            "Missing or ambiguous number before anchor")
                    number(tokens[-1])
                    obs.update(value=tokens[-1], context=text, number_before=end, after_text=start)
        obs["file"] = spec
        obs["field"] = query.get("field", query.get("cell", "text"))
        observations[key] = obs
    def fingerprint(obj):
        return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    for key, rule in tests.items():
        require(isinstance(rule, dict) and set(rule) <= {"left", "right", "op", "units", "times", "after"}, "Invalid test")
        a, b, op = rule.get("left"), rule.get("right"), rule.get("op")
        unit, factor, after = rule.get("units", []), rule.get("times"), rule.get("after", [])
        require(isinstance(after, list) and all(isinstance(v, str) and v in outcomes for v in after),
                "Put prerequisites first")
        require(isinstance(unit, list) and len(unit) in (0, 2) and op in ("same", "eq", "le", "ge", "review"),
                "Check operator and unit references")
        require(("times" not in rule or isinstance(factor, str) and factor and op in ("eq","le","ge"))
                and (not unit or op in ("eq","le","ge")), "Only numeric tests use times or units")
        refs = [a, b] + unit + ([factor] if factor else [])
        require(all(isinstance(v, str) and v in facts for v in refs) and len(set(refs)) == len(refs),
                "Use distinct fact references")
        require(facts[a] != facts[b], "Identical selectors cannot cross-check each other")
        used.update(refs)
        status = "needs_evidence"
        if all(observations[v]["state"] == "found" for v in refs):
            def location(n):
                obs = observations[n]
                src, _, sub = obs["file"].partition("#")
                return (hashlib.sha256(cache[src]).digest(), sub, obs.get("members",obs["at"]), obs["field"])
            require(len({location(v) for v in refs}) == len(refs),
                    "Repeated location in identical content cannot corroborate itself")
            def val(n):
                return observations[n]["value"]
            if op == "review":
                status = "judgment"
            elif unit and val(unit[0]) != val(unit[1]):
                status = "unit_mismatch"
            else:
                if op == "same":
                    ok = val(a) == val(b)
                else:
                    with localcontext() as ctx:
                        ctx.prec = 96
                        x = number(val(a)) * (number(val(factor)) if factor else 1)
                        y = number(val(b))
                        ok = {"eq": x == y, "le": x <= y, "ge": x >= y}[op]
                status = "match" if ok else "conflict"
        outcomes[key] = dict(state=status, after=after,
            version=fingerprint([rule,bound.get(key),validation.get(key),
                [(facts[k],observations[k],hashlib.sha256(cache[facts[k]["file"].split("#")[0]]).hexdigest()) for k in refs]]))
    require(used == facts.keys(), "Unused evidence in plan")
    compared = sum(v["state"] in ("match", "conflict") for v in outcomes.values())
    flagged = sum(v["state"] in ("conflict", "unit_mismatch") for v in outcomes.values())
    report = dict(mode="trace", evidence=observations, tests=outcomes, question=question,
                  status="review" if flagged else "unverified" if compared < len(tests) else "consistent_in_scope",
                  matched=len(tests), compared=compared, flagged=flagged,
                  scope="Selected fields only. Missing or ambiguous evidence cannot establish a violation.")
    if bound or "obligations" in cfg:
        report.update(dependency_hashes=validation,unmapped=missing,
                      missing_roles={k:sorted({"source","output"}-set(validation.get(k,{}))) for k in tests},
                      checker_execution="unknown",plan_sha256=hashlib.sha256(data).hexdigest())
    require(len(json.dumps(report, ensure_ascii=False).encode()) <= 7300, "Shorten evidence or split the checks")
    return report


def check(argv, load):
    if argv and argv[0] == "--trace":
        require(len(argv) == 2, "Supply one plan file")
        return trace(argv[1], load)
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("source")
    parser.add_argument("target", nargs="?")
    parser.add_argument("--scope")
    parser.add_argument("--scope-key")
    parser.add_argument("--by")
    parser.add_argument("--value")
    parser.add_argument("--left", action="append", default=[])
    parser.add_argument("--right", action="append", default=[])
    parser.add_argument("--sum", choices=["left", "right", "both"])
    parser.add_argument("--expect", choices=["equal", "changed", "le", "ge"], default="equal")
    parser.add_argument("--tol", default="0")
    parser.add_argument("--factor", default="1")
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        raise ValueError("Invalid syntax. See fh-cap check --help") from None
    require(bool(args.scope) == bool(args.scope_key), "Pair --scope with --scope-key")
    files, hashes = {}, []

    def source(spec):
        path, _, sub = spec.partition("#")
        file, mark, part = path.partition("!")
        if file not in files:
            files[file] = load(file)
        raw = member(files[file], part) if mark else files[file]
        hashes.append(hashlib.sha256(raw).hexdigest())
        return (part if mark else file), raw, sub

    name, raw, sub = source(args.source)
    if args.target:
        target = rows(*source(args.target))
        reference = object_keys(rows(*source(args.scope)), args.scope_key) if args.scope else None
        result = compare(rows(name, raw, sub), target, args, reference)
    elif len(argv) != 1:
        raise ValueError("Comparison needs two files")
    elif name.lower().endswith(".docx") and not sub:
        result = money(raw)
    elif name.lower().endswith(".zip") and not sub:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = [m.filename for m in z.infolist() if not m.is_dir()]
        result = dict(mode="inventory", members=len(names), first=[n[:96] for n in names[:15]],
                      scope="Inventory only. Use archive.zip!path to select a member.")
    else:
        first = next(rows(name, raw, sub), None)
        require(first, "No rows")
        result = dict(mode="inventory", first_fields=[k[:80] for k in list(first[1])[:30]],
                      scope="First row field names only. Use two sources to compare.")
    result["sha256"] = hashes
    result["status"] = ("inventory" if result["mode"] == "inventory" else "review" if result["flagged"] else
                        "unverified" if result.get("matched") == 0 or result.get("skipped_candidates") else "consistent_in_scope")
    return result


if __name__ == "__main__":
    try:
        work, scratch = sys.argv[1:3]
        result = check(sys.argv[3:], lambda name: read_regular(name, work, scratch))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    except (OSError, ValueError, RuntimeError, ET.ParseError, csv.Error, zipfile.BadZipFile, TypeError,
            argparse.ArgumentError, RecursionError, OverflowError) as exc:
        print(json.dumps({"invalid": str(exc)[:180]}))
