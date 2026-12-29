"""Bundled with evidence_task and inspect_files, runs only inside the task.
Use private snapshots of explicitly named regular files. Only an explicit solver --run-check dispatch can execute a checker in the
task. No replay during fingerprinting, review, restoration or lookup.
"""
import tempfile
from types import SimpleNamespace

def fetch_inputs(root, spec):
    if spec.get("proof"):return proof_files(root,spec["proof"])[1]
    result={}
    def take(name):
        if name not in result:
            need(allowed(name) and PurePosixPath(name).name not in
                 {"config.json","transcript.json","auth.json","credentials.json"})
            result[name]=read(root,name,12<<20)
        return result[name]
    for name in spec.get("generation_inputs",[]):take(name)
    for field in ("final","generator","scope","before","coverage","checker"):
        if spec.get(field):take(spec[field])
    if spec.get("coverage"):
        target=PurePosixPath(spec["coverage"])
        plan=json.loads(take(str(target)),object_pairs_hook=pairs)
        deps=plan.get("dependencies",[])
        need(type(deps)==list and len(deps)<=24)
        for name in deps:
            need(allowed(name))
            take(str(target.parent/name))
        if spec.get("checker"):
            need("source" in plan and "checks" in plan and not spec.get("generator")==spec["checker"])
        for role in ("checks","source"):
            if role in plan:
                name=plan[role]["file"]
                need(allowed(name))
                if role!="checks" or not spec.get("checker"):take(str(target.parent/name))
    need(sum(map(len,result.values()))<=64<<20)
    return result

def fingerprint(inputs):
    return {k:hashlib.sha256(v).hexdigest() for k,v in inputs.items()}

def compact(report):
    out={k:report[k] for k in ("sha256","parts","flagged","uncached_formulas")}
    out["regressions"]=report.get("regression_count",len(report.get("regressions",[])))
    out["alerts"]=report["alerts"][:3]
    if "coverage" in report:
        c=report["coverage"]
        out["coverage"]={k:c[k] for k in ("attention","binding","not_passed","failed_examples",
                "field_changes","examples","same_bytes","reused","adoption","objective") if k in c}
        for key in ("delivered","review_scope"):
            if key in c:
                out[key]={k:(v if type(v)!=dict else [v["count"],v["examples"][:2]]) for k,v in c[key].items()}
    if "workbook_summary" in report:out["workbooks"]=report["workbook_summary"]
    if "mesh" in report:
        mesh=report["mesh"];net=mesh["network"]
        groups=[[v["members"],v["components"],v["stranded"]] for v in net["property_groups"].values()]
        scopes=[[k,v["missing_count"],(v["graph"] or {}).get("stranded")] for k,v in net["scope"].items()]
        group_alert=lambda g:g[1]>1 or bool(g[2])
        scope_alert=lambda g:bool(g[1]) or g[2] not in (0,None)
        out["mesh"]={k:mesh[k] for k in ("elements","meshes","incomplete","unique_pairs","tolerance_mm")}
        out["mesh"].update(examples=mesh.get("examples",[])[:4],missing=mesh.get("no_representation",[])[:4],
                           failed_mesh=mesh.get("failed_mesh",[])[:4],clearance_examples=net.get("keepouts",[])[:3])
        out["mesh"].update(express_errors=mesh["validation"].get("issues"),
            candidate_gap=net["population_gap"],unassigned=net["ambiguous_targets"],
            keepouts=net["keepout_candidates"],ports=net["ports"]["status"],
            totals=dict(groups=len(groups),scopes=len(scopes),group_alerts=sum(map(group_alert,groups)),
                        scope_alerts=sum(map(scope_alert,scopes)),unknown=sum(x[2] is None for x in scopes)),
            groups=sorted(groups,key=group_alert,reverse=True)[:8],
            from_seeds=sorted(scopes,key=lambda x:(scope_alert(x),x[2] is None),reverse=True)[:8],
            limits="Groups are service hints, not physical inlet tests. Inspect crossings, actual endpoints and exclusions.")
    return out

def fresh_output(folder,spec,inputs):
    # Called by the explicitly requested task operation only. The disposable
    # directory provides input separation, not another OS security boundary.
    import subprocess,resource
    base=PurePosixPath(spec["coverage"])
    plan=json.loads(inputs[str(base)],object_pairs_hook=pairs)
    name=plan["checks"]["file"]
    need(allowed(name) and name.lower().endswith((".csv",".json")))
    result=folder/base.parent/name
    need(not result.exists())
    def bounds():
        resource.setrlimit(resource.RLIMIT_FSIZE,(2<<20,2<<20))
    with tempfile.TemporaryDirectory(prefix="selected-") as work, tempfile.TemporaryFile() as stream:
        for path,raw in inputs.items():
            dest=Path(work)/path
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(raw)
        proc=subprocess.run([sys.executable,"-I","-B",str(Path(work)/spec["checker"]),spec["final"],spec["coverage"]],
                            cwd=work,env={"PATH":"/usr/local/bin:/usr/bin:/bin","LANG":"C.UTF-8","HOME":work},
                            stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.DEVNULL,timeout=25,preexec_fn=bounds)
        stream.seek(0)
        raw=stream.read((2<<20)+1)
        need(proc.returncode==0 and 0<len(raw)<2<<20)
        need(all(read(work,k,12<<20)==v for k,v in inputs.items()))
    result.parent.mkdir(parents=True,exist_ok=True)
    result.write_bytes(raw)
    return dict(exit_code=0,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))

def observe(root,spec):
    inputs=fetch_inputs(root,spec)
    with tempfile.TemporaryDirectory(prefix="audit-") as tmp:
        folder=Path(tmp)
        for name,data in inputs.items():
            p=folder/name
            p.parent.mkdir(exist_ok=True,parents=True)
            p.write_bytes(data)
        execution=fresh_output(folder,spec,inputs) if spec.get("checker") else None
        args=SimpleNamespace(**{k:folder/spec[k] if spec.get(k) else None for k in ("final","before","scope","coverage")},
                             mesh_mm=spec.get("mesh_mm"),express=spec.get("express",False))
        report=compact(inspect_saved(args))
    need(inputs==fetch_inputs(root,spec))
    return dict(inputs=fingerprint(inputs),result=report,execution=execution)

def run_request(root,mode,plans):
    if mode=="parts":
        scope={}
        for spec in plans:
            name=spec["final"];raw=read(root,name)
            if hashlib.sha256(raw).hexdigest()!=spec["sha"]:raise ValueError()
            if name.lower().endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    if len(z.infolist())>400 or sum(i.file_size for i in z.infolist())>96<<20:raise ValueError()
                    for item in z.infolist():
                        if item.is_dir():continue
                        k=name+"!"+item.filename
                        if not allowed(item.filename) or k in scope or "!" in item.filename:raise ValueError()
                        scope[k]=hashlib.sha256(z.read(item)).hexdigest()
            else:scope[name]=spec["sha"]
        return scope
    if mode=="inspect":
        if plans[0].get("proof"):return proof_run(root,plans[0])
        return observe(root,plans[0])
    if mode!="fingerprints" or len(plans)>3:raise ValueError()
    rows=[]
    for spec in plans:
        try:rows.append(fingerprint(fetch_inputs(root,spec)))
        except Exception:rows.append(None)
    return rows

if __name__=="__main__":
    try:
        print(json.dumps(run_request(*json.loads(sys.argv[1])),ensure_ascii=False,allow_nan=False))
    except Exception as exc:
        print(json.dumps(dict(error=type(exc).__name__)))
        sys.exit(2)
