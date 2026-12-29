"""Session-local evidence. A retry of a file observation never creates an execution."""
import hashlib,json
def stamp(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def outputs(spec,data):
    p=data["result"].get("proof",{})
    return {spec["final"]}|set(p.get("output_files",[]))

def priorities(book,inv,parts):
    # Within a changed archive, inspect the affected member first. A newer
    # export of the same outer archive does not imply each member changed.
    candidates=[]
    for key,(s,d,e) in book.items():
        if not d or not s.get("proof") or d["result"].get("proof",{}).get("replay") is not True:continue
        files=outputs(s,d)
        changed={n for n in files if inv.get(n,{}).get("sha256")!=d["inputs"].get(n)}
        scope=e["scope"]
        delta=[x for k,x in scope.items() if parts.get(k)!=x["hash"]]
        if any(not x["dependent"] for x in delta):rank=0
        elif delta:rank=1
        elif changed:rank=2
        elif e["signal"] or d["result"]["proof"].get("unknown"):rank=3
        else:continue
        candidates.append((rank,key,s,d))
    return sorted(candidates,key=lambda c:c[0])

def remember(owner,key,spec,data):
    if not hasattr(owner,"book"):owner.book={};owner.events=[]
    if key not in owner.book and len(owner.book)>=64:
        owner.overflow=True
        return
    n=len(owner.events)+1
    report=(data or {}).get("result",{})
    p=report.get("proof",{})
    e=(data or {}).get("execution")
    source=p.get("source",{})
    verified=source.get("file") and all(any(x.get("path")==name and x.get("sha256")
        and x["sha256"]==data["inputs"].get(name) for x in owner.pinned)
        for name in [source["file"]]+source.get("also",[]))
    level=("independent_original_extraction" if verified and p.get("extracted") and not p.get("unknown")
           else "shared_input" if p else "fresh_checker" if e else "readback" if report else "unknown")
    if p:
        p["basis"]=level
        # Separate observed file provenance from semantic independence. Include ALL input tables.
        srcs=[v for role,v in p.get("lineage",{}).items() if role not in ("export","summary","register","totals")]
        p["pinned_inputs"]=bool(verified and srcs and all(
            any(row.get("path")==item["file"] and row.get("sha256")==item["sha256"] for row in owner.pinned)
            for item in srcs))
    rec=dict(n=n,key=stamp(key),level=level,executed=bool(e or p),scope=p.get("objects",{}),
             signal=bool(report.get("flagged") or report.get("regressions") or p.get("conflicts")),
             inputs=stamp((data or {}).get("inputs",{})))
    # A renamed plan or a narrower re-registration must not erase the scope
    # of the original issue. Never persist filenames or excerpts in metrics.
    if data:
        rec["basis_stamp"]=stamp({n:h for n,h in data["inputs"].items() if n not in outputs(spec,data)})
    owner.events.append(rec)
    owner.book[key]=(spec,data,rec)

def result(book,cut,before,after,current,overflow=False,history=()):
    # All member hashes are measured on both sides. Changed but uncovered and
    # unparseable dependencies cannot be upgraded by a success on a sibling.
    changed={k for k in before.keys()|after.keys() if before.get(k)!=after.get(k)}
    missing=not before or not after or any(v is None for v in [*before.values(),*after.values()])
    hits=set();links=set();need=set();unresolved=[];active=post=direct=depend=0
    bindings={};executions=[]
    for prior in history:
        if not prior.get("executed") or prior["n"]>cut:continue
        if prior.get("signal") or prior.get("scope"):bindings[prior["key"]]=prior
    if len(current)!=len(book):missing=True
    for (s,d,e),r in zip(book,current):
        good=r.get("verification")=="consistent_in_scope" and e["executed"]
        prev=bindings.get(e["key"])
        if prev and e["n"]>cut and (prev.get("basis_stamp")!=e.get("basis_stamp") or not prev["scope"].keys()<=e["scope"].keys()):
            good=False
            unresolved.append([prev["n"],"changed_basis_or_reduced_scope"])
        if prev and changed & prev["scope"].keys():
            need.update(k for k,v in prev["scope"].items() if v["dependent"])
        active+=int(good)
        late=e["n"]>cut and e["executed"]
        post+=int(late)
        if e["executed"]:
            executions.append(dict(run=e["n"],inputs=e["inputs"],registered=e["key"],
                result=r.get("verification","unknown"),basis=e.get("level"),after_cut=late,valid=bool(good)))
        if not good:
            unresolved.append([e["n"],r.get("verification","unknown")])
        scopes=e["scope"]
        affected=changed&scopes.keys()
        if affected:need.update(k for k,v in scopes.items() if v.get("dependent"))
        if not (late and good):continue
        for k,v in scopes.items():
            if after.get(k)!=v["hash"] or not v.get("closed") or not v["count"]:continue
            if k in changed:
                hits.add(k);direct+=1
            if v["dependent"]:
                links.add(k);depend+=1
    unresolved_count=len(unresolved)+int(overflow or missing)
    eligible=bool(changed) and hits==changed and need<=links and not unresolved_count
    covered={k for _,_,e in book for k,v in e["scope"].items()
             if v.get("closed") and v.get("count") and v["hash"]==after.get(k)}
    outside=sorted(set(after)-covered)
    return dict(outside_selected_scope=len(outside) if after else None,
                uncovered_examples=[stamp(k) for k in outside[:6]],exhaustive="unknown",runs=executions[-8:],omitted_runs=max(0,len(executions)-8),
                changed=[dict(object_id=stamp(k),before=before.get(k),after=after.get(k),
                              covered=k in hits) for k in sorted(changed)[:8]],
                population=len(changed),valid=active,executed_after=post,modified=direct,dependencies=depend,
                unresolved=unresolved_count,issues=unresolved[:12],untested=len(changed-hits),pending=len(need-links),
                verdict="retested_in_scope" if eligible else "unconfirmed" if unresolved_count or changed else "unchanged",
                claim="Selected fields in complete observed populations only. No inference of physical sufficiency.")
