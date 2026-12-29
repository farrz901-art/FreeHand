"""Optional, read-only file checks. Indicators require interpretation.
Usage: python3 inspect_files.py FINAL [--before PRIOR] [--mesh-mm TOLERANCE]
"""
import argparse, ast, csv, hashlib, io, json, math, re, zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

LIMIT = 64 << 20
def need(ok):
    if not ok:
        raise ValueError("unsupported structure or limit")

def read_file(path):
    need(path.is_file() and path.stat().st_size <= LIMIT)
    with path.open("rb") as f:
        data = f.read(LIMIT+1)
    need(len(data) <= LIMIT)
    return data

def unpack(raw, budget):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        need(len(z.filelist) <= 2048)
        result = {}
        for member in z.filelist:
            if member.is_dir():
                continue
            name = member.filename
            need(name not in result and 0 < len(name) <= 512 and "\\" not in name
                 and not name.startswith("/") and ".." not in name.split("/"))
            budget[0] -= member.file_size
            need(budget[0] >= 0)
            result[name] = z.read(member)
        need(result)
        return result

def xml(data):
    need(len(data) <= 12 << 20 and b"\0" not in data)
    need(not re.search(br"<!DOCTYPE|<!ENTITY", data, flags=re.I))
    return ET.fromstring(data)

def signature(values):
    # Compare structure without returning project text.
    return hashlib.sha256(json.dumps(sorted(set(values))).encode()).hexdigest()

def pairs(items):
    obj = dict(items)
    need(len(items) == len(obj))
    return obj


def workbook(parts):
    """Recalculate a bounded arithmetic subset from literal inputs. Never evaluate workbook code."""
    cells,formulas,values,errors,edges={}, {},{},[],{}
    unresolved=Counter()
    for k in sorted(parts):
        if not re.fullmatch(r"xl/worksheets/[^/]+\.xml",k):continue
        for c in xml(parts[k]).iterfind(".//{*}c"):
            key=(k,c.get("r","").upper())
            need(key not in cells)
            cells[key]=c
            f=c.find("{*}f")
            if f is not None:formulas[key]=(f.text or "").strip()
    active=set()
    sheet_map={}
    if "xl/_rels/workbook.xml.rels" in parts:
        rels={r.get("Id"):r.get("Target","") for r in xml(parts["xl/_rels/workbook.xml.rels"])}
        for r in xml(parts["xl/workbook.xml"]).iterfind(".//{*}sheet"):
            rid=next((v for k,v in r.attrib.items() if k.endswith("}id")),None)
            target=rels.get(rid,"").lstrip("/")
            sheet_map[r.get("name","").upper()]=target if target.startswith("xl/") else "xl/"+target
    def column(s):
        i=0
        for c in s:i=i*26+ord(c)-64
        return i
    def letters(i):
        name=""
        while i:
            i,j=divmod(i-1,26)
            name=chr(j+65)+name
        return name
    cost=[250000]
    def num(key):
        if key in values:return values[key]
        if key in active:raise ValueError("cycle")
        if len(active)>64:raise ValueError("depth")
        if key not in cells:raise ValueError("absent_ref")
        c=cells[key]
        if c.get("t","n")!="n":raise ValueError("nonnumeric")
        if key not in formulas:
            try:v=float(c.findtext("{*}v",""))
            except ValueError:raise ValueError("nonnumeric")
        else:
            text=formulas[key].upper().replace("$","")
            if "#REF!" in text:raise ValueError("broken_ref")
            if not text or len(text)>1024 or any(ch in text for ch in ("%","_REF_","**","//")):raise ValueError("unsupported")
            text=text.removeprefix("=")
            active.add(key)
            edges.setdefault(key,set())
            refs={}
            def token(m):
                target=key[0]
                if m[1]:
                    target=sheet_map.get(m[1].strip("'"))
                    if not target:raise ValueError("broken_ref")
                a,b=column(m[2]),int(m[3])
                c,d=(column(m[4]),int(m[5])) if m[4] else (a,b)
                require_count=(c-a+1)*(d-b+1)
                need(0<a<=c<=16384 and 0<b<=d<=1048576 and require_count<=4096)
                cost[0]-=require_count
                need(cost[0]>=0)
                items=[]
                for y in range(b,d+1):
                    for x in range(a,c+1):
                        dest=(target,letters(x)+str(y))
                        edges[key].add(dest)
                        items.append(num(dest))
                label="_REF_"+str(len(refs))
                refs[label]=items if m[4] else items[0]
                return label
            def expression(n):
                if isinstance(n,ast.Constant) and type(n.value) in (int,float):return float(n.value)
                if isinstance(n,ast.Name) and n.id in refs and not isinstance(refs[n.id],list):return refs[n.id]
                if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.args and not n.keywords:
                    args=[]
                    for arg in n.args:
                        if isinstance(arg,ast.Name) and isinstance(refs.get(arg.id),list):args.extend(refs[arg.id])
                        else:args.append(expression(arg))
                    if n.func.id=="SUM":return math.fsum(args)
                    if n.func.id=="MAX":return max(args)
                    if n.func.id=="MIN":return min(args)
                    if n.func.id=="AVERAGE":return math.fsum(args)/len(args)
                    if n.func.id=="ABS" and len(args)==1:return abs(args[0])
                if isinstance(n,ast.UnaryOp) and type(n.op) in (ast.UAdd,ast.USub):
                    return (-1 if isinstance(n.op,ast.USub) else 1)*expression(n.operand)
                if isinstance(n,ast.BinOp):
                    a,b=expression(n.left),expression(n.right)
                    if isinstance(n.op,ast.Add):return a+b
                    if isinstance(n.op,ast.Sub):return a-b
                    if isinstance(n.op,ast.Mult):return a*b
                    if isinstance(n.op,ast.Div):return a/b
                    if isinstance(n.op,ast.Pow):
                        need(a>0 and abs(b)<=16)
                        return math.pow(a,b)
                raise ValueError("unsupported")
            try:
                parsed=re.sub(r"(?<![\w.])(?:('[^']+'|[A-Z0-9_.]+)!)?([A-Z]{1,3})([1-9]\d*)(?::([A-Z]{1,3})([1-9]\d*))?(?![\w])",token,text)
                if "^" in parsed:
                    need(parsed.count("^")==1 and "-" not in parsed)
                    parsed=parsed.replace("^","**")
                if not re.fullmatch(r"[A-Z0-9_,.+*/() \-]+",parsed):raise ValueError("unsupported")
                v=expression(ast.parse(parsed,mode="eval").body)
            finally:active.remove(key)
        need(math.isfinite(v))
        values[key]=v
        return v
    for key in formulas:
        try:
            calc=num(key)
            raw=cells[key].findtext("{*}v","")
            if not raw:unresolved["cache_absent"]+=1;continue
            if not math.isclose(float(raw),calc,rel_tol=1e-9,abs_tol=1e-9):
                errors.append(dict(sheet=key[0],cell=key[1],expected=calc,cached=raw[:48]))
        except (SyntaxError,ValueError,ArithmeticError,RecursionError) as e:
            reason=str(e) if isinstance(e,ValueError) and str(e) in ("cycle","broken_ref","absent_ref","nonnumeric") else type(e).__name__
            unresolved[reason]+=1
    return dict(formula_count=len(formulas),formula_digest=signature(formulas.items()),references=sum(map(len,edges.values())),
                recalculated=sum(k in values for k in formulas),mismatches=len(errors),
                sample=errors[:6],unresolved=dict(unresolved),strict_subset=True)

def table(data,name,plan):
    if name.lower().endswith(".zip"):
        name=plan["member"]
        data=unpack(data,[LIMIT])[name]
    if name.lower().endswith(".csv"):
        it=csv.DictReader(io.StringIO(data.decode("utf-8-sig")),strict=True)
        need(it.fieldnames and len(set(it.fieldnames))==len(it.fieldnames))
        rows=list(it)
    elif name.lower().endswith(".json"):
        rows=json.loads(data,object_pairs_hook=pairs)
        for key in plan.get("path",[]):rows=rows[key]
    else:raise ValueError("table unavailable")
    need(isinstance(rows,list) and rows and len(rows)<=100000)
    col=plan.get("id","id")
    need(all(isinstance(x,dict) and col in x and type(x[col]) in (str,int) and None not in x for x in rows))
    return [str(x[col]) for x in rows],{str(x[col]):x for x in rows}

def compare_goal(spec,left,right,prior,scope_ok):
    """Only additive objectives over the same IDs and issued weights. No implicit design approval."""
    from fractions import Fraction
    def scalar(x):
        text=str(x)
        need(type(x) in (str,int) and re.fullmatch(r"[+-]?\d{1,22}(?:\.\d{1,15})?",text))
        return Fraction(text)
    try:
        need(set(spec)=={"weight","quantity","direction","unit"} and spec["direction"] in ("min","max"))
        need(isinstance(spec["unit"],str) and 0<len(spec["unit"])<=40)
        need(left.keys()==right.keys()==prior.keys())
        def value(items):
            return sum(scalar(left[k][spec["weight"]])*scalar(items[k][spec["quantity"]]) for k in left)
        a,b=value(prior),value(right)
        gain=(a-b) if spec["direction"]=="min" else (b-a)
        return dict(baseline=str(a),candidate=str(b),gain=str(gain),unit=spec["unit"],
                    result="recheck_scope" if not scope_ok else "improvement" if gain>0 else "regression" if gain<0 else "tie",
                    authority="arithmetic_only")
    except (KeyError,ValueError,TypeError):return dict(result="unknown")

def bound(data,name,path,before=None):
    raw=read_file(path)
    plan=json.loads(raw,object_pairs_hook=pairs)
    report=dict(plan_sha256=hashlib.sha256(raw).hexdigest(),binding="unknown")
    excluded=plan.get("excluded",{})
    need(isinstance(excluded,dict) and all(isinstance(x,str) and x.strip() for x in excluded.values()))
    expected=plan.get("expected")
    if "source" in plan:
        src=plan["source"]
        source=path.parent/src["file"]
        need(not source.is_symlink() and source.resolve().is_relative_to(path.parent.resolve()))
        raw_source=read_file(source)
        expected,left=table(raw_source,source.name,src)
        report.update(source_sha256=hashlib.sha256(raw_source).hexdigest(),same_bytes=raw_source==data)
    reviewed=plan.get("reviewed")
    if "checks" in plan:
        # Observed keys from a second saved file, not a restatement of the expected list.
        spec=plan["checks"]
        checker=path.parent/spec["file"]
        need(reviewed is None and not checker.is_symlink() and checker.resolve().is_relative_to(path.parent.resolve()))
        checked=read_file(checker)
        reviewed,witness=table(checked,checker.name,spec)
        field=spec["field"]
        target=spec["pass"]
        need(type(target) in (int,bool,str) and field!=spec.get("id","id"))
        bad=[k for k,row in witness.items() if type(row.get(field)) is not type(target) or row[field]!=target]
        report.update(check_sha256=hashlib.sha256(checked).hexdigest(),not_passed=len(bad),
                      failed_examples=bad[:8],reused=checked==data or ("source" in plan and checked==raw_source))
    report["declared"]=population(expected,reviewed,list(excluded))
    try:delivered,right=table(data,name,plan)
    except (ValueError,TypeError,KeyError,IndexError):
        report["attention"]=True
        return report
    measured=population(expected,delivered,list(excluded))
    scope=population(delivered,reviewed)
    report.update(binding="source_and_delivery" if "source" in plan else "delivery_only",
                  delivered=measured,review_scope=scope)
    report["attention"]=bool(report.get("not_passed") or report.get("reused")) or any(x["empty"] or any(x[k]["count"] for k in ("missing","extra","overlap","duplicates")) for x in (scope,measured))
    if "source" in plan:
        issues=[]
        for obj in sorted(set(left)&set(right)):
            for key in plan.get("compare",[]):
                if key not in left[obj] or key not in right[obj] or type(left[obj][key]) is not type(right[obj][key]) or left[obj][key]!=right[obj][key]:
                    issues.append([obj,key])
        report.update(field_changes=len(issues),examples=issues[:10])
        report["attention"] |= bool(issues or report["same_bytes"])
        if "adopted" in plan:
            adopted=plan["adopted"]
            edges=[population(expected,adopted,list(excluded)),population(adopted,delivered)]
            report["adoption"]={k:{x:v[x]["count"] for x in ("missing","extra","duplicates","overlap")}
                                for k,v in zip(("source_to_adopted","adopted_to_export"),edges)}
            report["attention"] |= any(v["empty"] or any(v[k]["count"] for k in ("missing","extra","duplicates","overlap")) for v in edges)
        if "objective" in plan:
            report["objective"]={"result":"unknown"}
            if before is not None:
                try:
                    raw_before=read_file(before)
                    ids,prev=table(raw_before,before.name,plan)
                    need(len(ids)==len(prev) and raw_source!=raw_before)
                    report["objective"]=compare_goal(plan["objective"],left,right,prev,not report["attention"])
                    report["objective"]["baseline_sha"]=hashlib.sha256(raw_before).hexdigest()
                except (KeyError,ValueError,OSError,TypeError):pass
    return report


def inspect_part(name, data, budget):
    ext = PurePosixPath(name).suffix.lower()
    out = {"format": ext, "bytes": len(data), "flags": []}
    def flag(reason):
        out["flags"].append(reason)
    if not data.strip():
        flag("empty")
        return out
    try:
        if ext in (".docx", ".xlsx"):
            parts = unpack(data, budget)
            xml(parts["[Content_Types].xml"])
            if ext == ".docx":
                root = xml(parts["word/document.xml"])
                need(root.tag.endswith("}document"))
                headers = []
                for table in root.iterfind(".//{*}tbl"):
                    row = table.find("{*}tr")
                    if row is not None:
                        headers.append(" ".join(t.text or "" for t in row.iterfind(".//{*}t")))
                out["tables"] = len(headers)
                out["structure"] = signature(headers)
                if not any((t.text or "").strip() for t in root.iterfind(".//{*}t")):
                    flag("no_text_check_visuals")
            else:
                root = xml(parts["xl/workbook.xml"])
                sheets = [s.attrib.get("name", "") for s in root.iterfind(".//{*}sheet")]
                need(sheets)
                out.update(sheets=len(sheets), structure=signature(sheets))
                files = [k for k in parts if k.startswith("xl/worksheets/") and k.endswith(".xml")]
                need(files)
                missing = errors = formulas = 0
                for k in files:
                    for cell in xml(parts[k]).iterfind(".//{*}c"):
                        errors += cell.get("t") == "e"
                        if cell.find("{*}f") is not None:
                            formulas += 1
                            missing += not (cell.findtext("{*}v") or "").strip()
                out.update(formulas=formulas, uncached=missing, error_cells=errors)
                audit=workbook(parts)
                out["calculation"]=audit
                if audit["mismatches"]:flag("cache_conflict")
                if audit["unresolved"]:flag("formula_unknown")
                if errors:
                    flag("check_error_cells")
        elif ext == ".csv":
            records = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
            cols = next(records)
            need(cols)
            out.update(structure=signature(cols), columns=len(cols),
                       rows=sum(any(s.strip() for s in row) for row in records))
            if not out["rows"]:
                flag("check_header_only")
        elif ext == ".json":
            obj = json.loads(data.decode("utf-8-sig"), object_pairs_hook=pairs,
                             parse_constant=lambda _: need(False))
            if isinstance(obj, dict):
                out["structure"] = signature(obj)
            out["kind"] = type(obj).__name__
        elif ext == ".py":
            need(len(data) < 2 << 20)
            tree = ast.parse(data)
            if not any(not isinstance(x, ast.Pass) and not (isinstance(x, ast.Expr)
                        and isinstance(x.value, ast.Constant)) for x in tree.body):
                flag("check_no_executable_body")
        elif ext == ".ifc":
            need(b"END-ISO-10303-21;" in data[-1024:] and re.search(br"#\d+\s*=\s*IFC", data, re.I))
        elif ext == ".pdf":
            need(data.startswith(b"%PDF-") and b"%%EOF" in data[-1024:])
        elif ext == ".dxf":
            need(data.rstrip().endswith(b"EOF"))
            if not data.startswith(b"AutoCAD Binary DXF"):
                lines = data.decode("latin1").splitlines()
                layers = [value.strip() for code,value in zip(lines[::2],lines[1::2]) if code.strip()=="8"]
                out["structure"] = signature(layers)
        elif ext in (".txt", ".md"):
            if len(data.strip()) < 4:
                flag("check_short_text")
            if ext == ".md":
                headings = re.findall(r"(?m)^ {0,3}#{1,6}[ \t]+([^\r\n]+)", data.decode("utf-8-sig"))
                out["structure"] = signature([" ".join(x.split()) for x in headings])
        else:
            flag("unexamined_type")
    except (KeyError, ValueError, RuntimeError, OverflowError, SyntaxError, StopIteration,
            ET.ParseError, csv.Error, zipfile.BadZipFile, OSError):
        flag("unreadable_or_unsupported")
    return out

def profile(name, data):
    budget = [LIMIT]
    if name.lower().endswith(".zip"):
        items = unpack(data, budget)
        need(len(items) <= 256)
    else:
        items = {"(file)": data}
    return {k: inspect_part(name if k == "(file)" else k, v, budget) for k, v in items.items()}

def compare(current, before=None):
    alerts = {k: list(v["flags"]) for k,v in current.items() if v["flags"]}
    if before is not None:
        for k, row in before.items():
            if k not in current:
                alerts[k] = ["missing_since_prior"]
            elif any(row.get(f) != current[k].get(f) for f in ("format", "structure", "kind")):
                alerts.setdefault(k, []).append("structure_changed_check_intent")
    return alerts

def population(primary, reviewed, excluded=()):
    """Set difference with duplicate detection, even if totals agree."""
    def index(keys):
        need(type(keys) in (list,tuple) and len(keys)<=100000)
        need(all(isinstance(x,str) and x.strip() and len(x)<=256 for x in keys))
        return Counter(keys)
    p,r,e=map(index,(primary,reviewed,excluded))
    diff=lambda keys:dict(count=len(keys),examples=sorted(keys)[:8])
    return dict(expected=len(p),reviewed=len(r),excluded=len(e),missing=diff(p.keys()-r.keys()-e.keys()),
                extra=diff((r.keys()|e.keys())-p.keys()),overlap=diff(r.keys()&e.keys()),
                duplicates=diff({k for seq in (p,r,e) for k,n in seq.items() if n>1}),
                empty=not p)

def topology(model,ids,boxes):
    """Compare declared ports, element links, service groups and nearby geometry without inferring compliance."""
    import numpy as np
    links={k:set() for k in boxes}
    port={}
    for rel in model.by_type("IfcRelConnectsPortToElement"):
        port[rel.RelatingPort.GlobalId]=rel.RelatedElement.GlobalId
    for rel in model.by_type("IfcRelNests"):
        for child in rel.RelatedObjects:
            if child.is_a("IfcDistributionPort"):port[child.GlobalId]=rel.RelatingObject.GlobalId
    def link(a,b):
        if a in links and b in links and a!=b:
            links[a].add(b)
            links[b].add(a)
    for r in model.by_type("IfcRelConnectsElements"):
        link(r.RelatingElement.GlobalId,r.RelatedElement.GlobalId)
    for r in model.by_type("IfcRelConnectsPorts"):
        link(port.get(r.RelatingPort.GlobalId),port.get(r.RelatedPort.GlobalId))
    groups={}
    for r in model.by_type("IfcRelAssignsToGroup"):
        if r.RelatingGroup.is_a("IfcSystem"):
            k=r.RelatingGroup.GlobalId
            groups.setdefault(k,set()).update(x.GlobalId for x in r.RelatedObjects if x.GlobalId in boxes)
    def components(keys):
        left=set(keys)
        sizes=[]
        while left:
            q=[left.pop()]
            n=0
            while q:
                x=q.pop()
                n+=1
                extra=links[x]&left
                left-=extra
                q.extend(extra)
            sizes.append(n)
        return dict(elements=len(keys),components=len(sizes),largest=max(sizes,default=0),
                    without_link=sum(not (links[x]&keys) for x in keys))
    def family(e):
        return (e.is_a()+" / "+str(getattr(e,'ObjectType',None) or getattr(e,'PredefinedType',None) or '-'))[:112]
    # Include auxiliary and generic objects. Never assume all of them require a physical joint.
    aux={k for k in boxes if any(ids[k].is_a(t) for t in
         ('IfcBuildingElementProxy','IfcDiscreteAccessory','IfcDistributionElement','IfcElementAssembly'))}
    carriers=sorted(k for k in boxes if ids[k].is_a('IfcFlowSegment'))
    groups_of_interest={}
    for k in sorted(aux-set(carriers)):
        if not links[k]:groups_of_interest.setdefault(family(ids[k]),[]).append(k)
    findings=[]
    by_family={}
    # Proximity to an unrelated service is weak evidence. Match only unambiguous
    # words from the export itself, keep gaps for the entire auxiliary family.
    def words(label):
        return {w.lower() for w in re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+',label)
                if len(w)>=3 and w.lower() not in ('ifc','segment','assembly','element','proxy','component','type','object')}
    for i,k in enumerate(carriers):
        by_family.setdefault(family(ids[k]),[]).append(i)
    related=[]
    if carriers:
        lo=np.stack([boxes[k][0] for k in carriers])
        hi=np.stack([boxes[k][1] for k in carriers])
        for typ,keys in sorted(groups_of_interest.items()):
            far=[]
            candidates=[fam for fam in by_family if words(fam)&words(typ.split(' / ')[-1])]
            gaps=[]
            for k in keys:
                l,h=boxes[k]
                g=np.max(np.maximum(l-hi,lo-h),axis=1)
                i=int(np.argmin(g))
                far.append((float(g[i]),k,carriers[i]))
                if len(candidates)==1:
                    j=min(by_family[candidates[0]],key=lambda j:g[j])
                    gaps.append((float(g[j]),k,carriers[j]))
            if gaps:
                worst,example,which=max(gaps)
                related.append(dict(kind=typ,carrier=candidates[0],count=len(gaps),
                                    positive_gaps=sum(x>1e-5 for x,_,_ in gaps),min_mm=round(min(gaps)[0],3),
                                    max_mm=round(worst,3),example=example,closest=which))
            gap,key,near=max(far)
            findings.append(dict(kind=typ,count=len(keys),max_nearest_box_gap_mm=round(gap,3),
                                 example=key,nearest=near,nearest_kind=family(ids[near])))
    membership=set().union(*groups.values())
    return dict(mesh_count=len(boxes),physical_edges=sum(map(len,links.values()))//2,
                system_count=len(groups),systems={k:components(v) for k,v in sorted(groups.items())},
                carriers=len(carriers),candidates=len(aux),outside_systems=len(aux-membership),
                without_explicit_link=sum(not links[k] for k in aux),unlinked_groups=len(groups_of_interest),
                unlinked_by_kind=dict(Counter(family(ids[k]) for k in aux if not links[k]).most_common(16)),
                examples=sorted(findings,key=lambda x:-x['max_nearest_box_gap_mm'])[:12],
                possible_hosts=sorted(related,key=lambda x:-x['max_mm'])[:16],
                limit="Possible hosts use shared label words only. Check each intended connection against the design. "
                      "Nearest box may belong to another system. Overlap, link and proximity are distinct."
                      " Unlinked or ungrouped elements can be intentional. This is not a connectivity verdict.")

def identity_lists(raw):
    data=json.loads(raw,object_pairs_hook=pairs)
    need(isinstance(data,dict) and {'expected','reviewed'}<=set(data)<=
         {'expected','reviewed','excluded'} and isinstance(data.get("excluded",{}),dict))
    skipped=data.get('excluded',{})
    need(all(isinstance(v,str) and v.strip() for v in skipped.values()))
    return population(data['expected'],data['reviewed'],list(skipped))



def network(model,ids,boxes,contacts,tol,scope):
    """A contact graph is a geometric observation, distinct from formal service assignment."""
    import numpy as np
    from ifcopenshell.util import element, placement, unit
    adj={k:set() for k in boxes}
    for a,b in contacts:
        if a!=b and a in adj and b in adj:adj[a].add(b);adj[b].add(a)
    declared={}
    for r in model.by_type("IfcRelAssignsToGroup"):
        if r.RelatingGroup.is_a("IfcSystem"):
            declared.setdefault(r.RelatingGroup.GlobalId,set()).update(x.GlobalId for x in r.RelatedObjects if getattr(x,"GlobalId",None) in boxes)
    attrs={}
    for k in boxes:
        fields={}
        for pset in element.get_psets(ids[k],psets_only=True).values():
            for key,v in pset.items():
                key=re.sub("[^a-z]","",key.casefold())
                if type(v)==str and v.strip():fields.setdefault(key,set()).add(v.upper().split(",")[0].strip())
        attrs[k]=fields
    def values(k,types):return {v for field in types for v in attrs[k].get(field,set())}
    services={k:values(k,["service","systemtype","servicetype","systemname","systemid"]) for k in boxes}
    attached={k for k in boxes if values(k,["targetequipment","servesequipment","connectedto","equipmentid","terminalid","servedby"])}
    roots={}
    for key,core in declared.items():
        for k in core:
            for service in services[k]:roots.setdefault(service,set()).add(key)
    auto={};unassigned=[]
    for k in sorted(attached):
        found={r for s in services[k] for r in roots.get(s,set())}
        if len(found)==1:auto.setdefault(next(iter(found)),set()).add(k)
        else:unassigned.append(k)
    def analyze(nodes,seeds,ends):
        pending=set(nodes)
        groups=[]
        while pending:
            stack=[pending.pop()];seen=set(stack)
            while stack:
                more=pending&adj[stack.pop()]
                seen.update(more);pending-=more;stack.extend(more)
            groups.append(seen)
        reached=set().union(*(g for g in groups if g&seeds))
        stranded=ends-reached
        def gap(k):
            a,b=boxes[k]
            return min((float(np.linalg.norm(np.maximum(0,np.maximum(a-d,c-b)))),n)
                       for n,(c,d) in ((t,boxes[t]) for t in seeds) if n!=k)
        samples=[]
        for k in sorted(stranded)[:12]:
            dist,host=gap(k)
            samples.append(dict(id=k,nearest_seed=host,box_lower_bound_mm=round(dist,5)))
        return dict(members=len(nodes),components=len(groups),seeds=len(seeds),terminals=len(ends),
                    reached=len(ends&reached),stranded=len(stranded),examples=samples)
    graphs={}
    for key,core in sorted(declared.items()):
        if core:graphs[key]=analyze(core|auto.get(key,set()),core,auto.get(key,set())-core)
    manual={}
    for row in scope.get("systems",[]):
        core,seeds,ends=(set(row[k]) for k in ("members","seeds","terminals"))
        missing=core-set(boxes)
        need(core and seeds and seeds<=core and ends<=core and not seeds&ends)
        need(row["id"] not in manual and ends and all(len(set(row[k]))==len(row[k]) for k in ("members","seeds","terminals")))
        manual[row["id"]]=dict(missing=sorted(missing)[:20],missing_count=len(missing),
            graph=analyze(core-missing,seeds,ends-missing) if not seeds&missing else None)
    included={k for row in scope.get("systems",[]) for k in row["members"]}
    candidate=attached|{k for core in declared.values() for k in core}
    population_gap=dict(candidate_count=len(candidate), outside_scope=len(candidate-included),
                        examples=sorted(candidate-included)[:12],
                        checked_by_explicit_seeds=bool(manual),
                        warning="Declared members and service-tagged candidates only. Core membership is not proof of a physical inlet.")
    ports=[]
    scale=1000*unit.calculate_unit_scale(model)
    def axis(p):
        if not p.ObjectPlacement or not p.ObjectPlacement.is_a("IfcLocalPlacement"):raise ValueError()
        m=placement.get_local_placement(p.ObjectPlacement)
        return m[:3,3]*scale,m[:3,2]
    for rel in model.by_type("IfcRelConnectsPorts"):
        a,b=rel.RelatingPort,rel.RelatedPort
        p=dict(ports=[a.GlobalId,b.GlobalId],status="unknown")
        try:
            x,u=axis(a);y,v=axis(b)
            p.update(distance_mm=round(float(np.linalg.norm(x-y)),6),dot=round(float(u@v),6),
                     status="inspect" if np.linalg.norm(x-y)>tol or u@v>-.99 else "opposed_near")
        except (ValueError,TypeError,AttributeError):pass
        ports.append(p)
    clashes=[]
    for r in scope.get("keepouts",[]):
        lo,hi=np.asarray(r["min_mm"]),np.asarray(r["max_mm"])
        need(lo.shape==hi.shape==(3,) and np.all(hi>lo))
        for k,(a,b) in boxes.items():
            if k in r.get("exclude",[]):continue
            overlap=np.minimum(b,hi)-np.maximum(a,lo)
            if np.all(overlap>0):clashes.append([r["id"],k,overlap.round(4).tolist()])
    return dict(unit_to_mm=scale,contact_edges=len(contacts),property_groups=graphs,scope=manual,population_gap=population_gap,
                ambiguous_targets=len(unassigned),target_properties=len(attached),unassigned_examples=unassigned[:10],
                ports=dict(total=len(model.by_type("IfcDistributionPort")),links=len(ports),
                           status=dict(Counter(p["status"] for p in ports)),attention=[r for r in ports if r["status"]!="opposed_near"][:10]),
                keepout_candidates=len(clashes),keepouts=clashes[:12],
                limits="Solid proximity within tolerance may include crossings. Service attributes suggest associations only. "
                       "Use scoped GUIDs and seeds for reachability. Boxes are broad phase. No implicit equipment or port qualification.")

def geometry(path, tol, scope=None, express=False):
    """Inspect actual world meshes, preserving disagreement and component identity."""
    import ifcopenshell as ifc
    import ifcopenshell.geom as geom
    import numpy as np
    need(path.suffix.lower() == ".ifc" and math.isfinite(tol) and tol > 0)
    model = ifc.open(str(path))
    all_items=model.by_type("IfcElement")
    inventory=[x for x in all_items if not x.is_a("IfcOpeningElement")]
    objects=[x for x in inventory if x.Representation]
    absent=[x.GlobalId for x in inventory if not x.Representation]
    validation=dict(schema=model.schema,checked=False)
    if express:
        from ifcopenshell import validate
        logger=validate.json_logger()
        validate.validate(model,logger,express_rules=True)
        validation.update(checked=True,issues=len(logger.statements),
            examples=[str(x.get("message",""))[:190] for x in logger.statements[:6]])
    need(0 < len(objects) <= 2500)
    ids = {e.GlobalId: e for e in objects}
    need(len(ids) == len(objects) and all(ids))
    settings = geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    it = geom.iterator(settings,model,1,include=objects)
    tree, boxes = geom.tree(), {}
    need(it.initialize())
    while True:
        shape = it.get()
        tree.add_element(shape)
        v = np.asarray(shape.geometry.verts).reshape((-1,3)) * 1000
        need(len(v) and np.isfinite(v).all())
        boxes[shape.guid] = (v.min(axis=0),v.max(axis=0))
        if not it.next():
            break
    def index(results):
        return {tuple(sorted([e.a.get_argument(0),e.b.get_argument(0)])) for e in results}
    a = index(tree.clash_intersection_many(objects,objects,tolerance=tol/1000,check_all=False))
    b = index(tree.clash_collision_many(objects,objects,allow_touching=False))
    counts, samples = Counter(), {}
    for pair in sorted(a | b):
        one,two = pair
        overlap = np.minimum(boxes[one][1],boxes[two][1])-np.maximum(boxes[one][0],boxes[two][0])
        method = "both" if pair in a and pair in b else "intersection_only" if pair in a else "collision_only"
        kind = " / ".join(sorted(e.is_a() for e in [ids[one],ids[two]]))
        group = method+" "+kind
        counts[group] += 1
        samples.setdefault(group, dict(ids=pair, axis_overlap_mm=np.round(overlap,6).tolist()))
    contact=index(tree.clash_clearance_many(objects,objects,clearance=tol/1000,check_all=False))|a|b
    result=network(model,ids,boxes,contact,tol,scope or {})
    return dict(elements=len(inventory),meshes=len(boxes),incomplete=bool(absent or set(boxes)!=set(ids)),
                excluded_openings=len(all_items)-len(inventory),no_representation=absent[:32],failed_mesh=sorted(set(ids)-set(boxes))[:32],
                validation=validation,network=result,
                topology=topology(model,ids,boxes),tolerance_mm=tol,intersection=len(a),collision=len(b),unique_pairs=len(a | b),
                groups=dict(counts.most_common(16)), examples=[samples[k] for k,_ in counts.most_common(16)],
                interpretation="Investigate contact, tolerance and intended joins. Overlapping bounds alone do not establish penetration. Verify connectivity and service after edits.")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("final",type=Path)
    parser.add_argument("--before",type=Path,help="Earlier saved version, optional")
    parser.add_argument("--mesh-mm",type=float,help="IFC only, intersection tolerance in mm. Requires IfcOpenShell and NumPy.")
    parser.add_argument("--coverage",type=Path,help='JSON {reviewed:[...],id:"id",expected:[...],excluded:{id:reason}}. Instead of expected use source:{file:"source.csv",id:"code"} and compare:["field"]. ZIP uses member and nested JSON uses path:[key].')
    parser.add_argument("--scope",type=Path,help="JSON systems [{id,members,seeds,terminals}] of IFC GUIDs, optional keepouts [{id,min_mm,max_mm,exclude}]")
    parser.add_argument("--express",action="store_true",help="With --mesh-mm, also run IFC schema and EXPRESS validation")
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_saved(args),ensure_ascii=False))
    except Exception as error:
        print(json.dumps(dict(status="incomplete",reason=type(error).__name__)))
        return 2
    return 0

def inspect_saved(args):
    need(not (args.express or args.scope) or args.mesh_mm is not None)
    data = read_file(args.final)
    current = profile(args.final.name,data)
    before = profile(args.before.name,read_file(args.before)) if args.before else None
    flags = compare(current,before)
    report = dict(sha256=hashlib.sha256(data).hexdigest(), parts=len(current), flagged=len(flags),
                  alerts=list(flags.items())[:20], added=sorted(set(current)-set(before))[:20] if before else [],
                  uncached_formulas=sum(m.get("uncached",0) for m in current.values()),
                  limits="Advisory only. Checks selected structure, not source truth, completeness or correctness. Uncached formulas require independent readback.")
    if args.coverage is not None:
        report["coverage"]=bound(data,args.final.name,args.coverage,args.before)
        if report["coverage"]["attention"]:
            flags["(coverage)"]=["object_evidence_requires_review"]
    book={k:v["calculation"] for k,v in current.items() if "calculation" in v}
    if book:
        unresolved=lambda v:sum(v.get("unresolved",{}).values())
        report["workbook_summary"]=dict(count=len(book),unresolved=sum(map(unresolved,book.values())),
                    mismatches=sum(v["mismatches"] for v in book.values()))
        report["workbooks"]=dict(sorted(book.items(),key=lambda p:(p[1]["mismatches"],unresolved(p[1])),reverse=True)[:16])
    if before:
        for key,x in book.items():
            if key in before and before[key].get("calculation",{}).get("formula_digest")!=x["formula_digest"]:
                flags.setdefault(key,[]).append("formula_change")
    report.update(flagged=len(flags),alerts=list(flags.items())[:20])
    if before is not None:
        report["regressions"]=[dict(member=k,field=f,previous=old[f],current=current[k].get(f))
            for k,old in before.items() if k in current for f in ("rows","columns","formulas","uncached","error_cells")
            if f in old and f in current[k] and (current[k][f]-old[f])*(1 if f in ("uncached","error_cells") else -1)>0]
        report["regression_count"]=len(report["regressions"])
        report["regressions"]=report["regressions"][:16]
    if args.mesh_mm is not None:
        report["mesh"]=geometry(args.final,args.mesh_mm,json.loads(read_file(args.scope)) if args.scope else None,args.express)
        need(hashlib.sha256(read_file(args.final)).hexdigest()==report["sha256"])
    return report
if __name__=="__main__":
    raise SystemExit(main())
