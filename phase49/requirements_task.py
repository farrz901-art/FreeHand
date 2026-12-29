"""Evidence links for a solver-selected obligation list. No side effects or script execution.
Uses the task-local bounded file readers in evidence_task.py.
"""
def coverage(root,plan):
    import ast
    def unique(items):
        obj=dict(items)
        if len(items)!=len(obj):raise ValueError()
        return obj
    raw=read(root,plan,65536)
    cfg=json.loads(raw,object_pairs_hook=unique)
    rows=cfg["obligations"]
    if not isinstance(rows,list) or not 1<=len(rows)<=40:raise ValueError()
    cache={}
    versions={}
    remaining=32<<20
    def load(path):
        nonlocal remaining
        if path not in cache:
            b=read(root,path,min(remaining,12<<20))
            cache[path]=b
            remaining-=len(b)
            versions[path]=hashlib.sha256(b).hexdigest()
        return cache[path]
    def locate(ref):
        name=ref["path"];data=load(name);text=ref["quote"]
        if type(text)!=str or not 2<=len(text)<=280:raise ValueError()
        if "member" in ref:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                name=ref["member"]
                part=z.getinfo(name)
                if z.namelist().count(name)!=1 or part.file_size>8<<20:raise ValueError()
                data=z.read(part)
        hits=[loc for loc,s in lines(name,data,ref.get("page",0)) if text in s and loc==ref.get("at",loc)]
        return {"matches":len(hits),"location":hits[0] if len(hits)==1 else None,"sha256":hashlib.sha256(data).hexdigest()}
    result={}
    claims={}
    for item in rows:
        key=item["id"]
        if not re.fullmatch("[A-Za-z0-9_-]{1,48}",key) or key in result:raise ValueError()
        deps=item.get("after",[])
        if not all(d in result for d in deps):raise ValueError()
        issues=[]
        row=dict(after=deps,attention=issues)
        data={"entry":item}
        try:
            for role in ("source","output"):
                ref=item[role]
                fact=locate(ref)
                row[role]=fact
                data[role]=[versions[ref["path"]],fact["sha256"]]
                if fact["matches"]!=1:issues.append(role+"_not_unique")
            if row["source"]["sha256"]==row["output"]["sha256"]:issues.append("same_content")
            for role in ("generator","parameters","readback"):
                if role in item:
                    load(item[role])
                    data[role]=versions[item[role]]
            if item.get("checker"):
                code=load(item["checker"])
                data["checker"]=versions[item["checker"]]
                number=item["line"]
                if len(code)>1<<20 or type(number)!=int:raise ValueError()
                tree=ast.parse(code)
                controls=[node for node in ast.walk(tree) if isinstance(node,(ast.Assert,ast.If,ast.Raise,ast.Compare))
                          and node.lineno==number]
                row["checker"]={"sha256":data["checker"],"at":number,"control_nodes":len(controls),
                                "execution":"unproven"}
                if not controls:issues.append("no_control_at_line")
                if any(isinstance(n,ast.Assert) and isinstance(n.test,ast.Constant) for n in controls):
                    issues.append("constant_assertion")
                if not item.get("negative") or not item.get("positive"):issues.append("countertest_unspecified")
            else:issues.append("judgment_needed")
            for field in ("basis","unit","tolerance"):
                if field not in item:issues.append("missing_"+field)
            if "subject" in item:
                claims.setdefault(item["subject"],{}).setdefault(str(item["basis"]),[]).append(key)
        except Exception:issues.append("unavailable")
        row["version"]=hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
        result[key]=row
    for bases in claims.values():
        if len(bases)>1:
            for keys in bases.values():
                for key in keys:result[key]["attention"].append("conflicting_basis")
    return dict(rows=result,scope="Selected exact anchors only. Neither semantic completeness nor checker execution is certified.")
