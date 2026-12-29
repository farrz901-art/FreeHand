"""Task-local supervision. Hints are never gate failures. No application operations."""
import asyncio
import hashlib
import json
import re
import time
import taskbridge
import authority, state_evidence

def stamp(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()

# Locate evidence, never infer authority merely from a word, number or suffix.
def leads(text,index=()):
    rows=[];seen=set()
    routes=(
        ("network",r"\b(?:branch|inlet|service area|endpoint|terminal|circuit|connect\w*|port|route|feed\w*|network)\b"),
        ("windows",r"\b(?:capacity|window|slot|flow|discharg\w*|schedule|flush\w*|concurren\w*)\b"),
        ("cases",r"\b(?:cases?|combination|envelope|loads?|demand|governing|minimum|allowable|maximum|wind|seismic|pressure|rating)\b"),
        ("changes",r"\b(?:revis\w*|supersed\w*|amend\w*|replac\w*|attach\w*|drawing|plans?|dated)\b"),
        ("objects",r"\b(?:quantit\w*|equipment|price|cost|counts?|areas?|assets?|dimensions?|clearance|geometry|mesh)\b"),
        ("requirements",r"\b(?:authorize\w*|approv\w*|applicab\w*|eligible|waiv\w*|permit\w*|agreement|release\w*|record\w*|certificate|decision|determin\w*|compli\w*|confirm|whether|evidence)\b"))
    statuses=(("whole",r"\b(?:invalidat\w*|reject\w*|disqualif\w*|only accepted|submission must)\b"),
              ("objective",r"\b(?:minimi[sz]\w*|maximi[sz]\w*|lowest|least.cost|optimi[sz]\w*|most economical)\b"),
              ("local",r"\b(?:must|shall|required?|unless|except|at least|no more than|limit|prohibit\w*|only if|minimum|maximum)\b|[<>≤≥]"),
              ("quality",r"\b(?:should|explain|justify|readable|recommend\w*|legib\w*)\b"))
    limit=re.compile(r"(?:\b(?:at least|at most|less than|more than|up to|no more than|minimum|maximum|not exceed|within|limit(?: of)?)\s*[:=]?|[<>≤≥]=?)\s*[-+]?\d[\d.,]*(?:\s*(?:%|[a-zA-Z]+(?:[/^][a-zA-Z0-9]+)?))?",re.I)
    def scan(where,line,doc=None):
        for fragment in re.split(r"(?<=[.!?;])\s+",line[:6000])[:32]:
            if len(rows)>=240:return
            tags=[k for k,r in statuses if re.search(r,fragment,re.I)]
            tools=[k for k,r in routes if re.search(r,fragment,re.I)]
            bounds=limit.findall(fragment)
            if not (tags or tools or bounds):continue
            refs=re.findall(r"\b(?:[A-Z]{1,8}[-_ ]?\d+(?:[./-]\w+)*|\d{1,4}[-/]\d{1,2}[-/]\d{1,4}|(?:rev(?:ision)?|section|clause|zone|case|phase|area|station|unit|feeder|lot|sheet|level|row|grid|panel)\s+[A-Za-z0-9_.-]+)\b",fragment,flags=0)
            cond=re.search(r"\b(?:if|unless|except|where|when|only for|during|as of|subject to|provided that|excluding|before|after)\b.{0,116}",fragment,re.I)
            marker=(where,stamp(fragment))
            if marker in seen:continue
            seen.add(marker)
            rows.append(dict(at=where,labels=tags or ["investigate"],digest=marker[1],status="candidate",
              source_digest=doc,scope=refs[:5],condition=cond[0] if cond else None,acceptance=bounds[:3],
              excerpt=fragment.strip()[:196],methods=tools[:3] or ["requirements"],evidence=None))
    for i,line in enumerate(text.splitlines(),1):
        scan("L"+str(i),line)
        if len(rows)>=100:break
    for x in index:
        if not x.get("sha256") or not re.fullmatch(r"S\d+",x.get("id","")):continue
        for j,s in enumerate(x.get("signals",[])[:4]):
            if isinstance(s,list) and len(s)==2:loc,line=s
            else:loc,line=j,str(s)
            scan(x["id"]+"#"+str(loc)[:38],str(line),x["sha256"])
    return sorted(rows,key=lambda x:("whole" not in x["labels"],not x["acceptance"],not x["condition"],not x["scope"]))

def summarize(rows):
    if not rows:return ""
    hints={}
    for r in rows:
        tool=r["methods"][0]
        if tool not in hints:hints[tool]=re.split(r'[^A-Za-z0-9]',r["at"])[0]
    return " Candidate conditions at "+", ".join(at+"/"+kind for kind,at in list(hints.items())[:4])+". Use fh-cap risks 0 for evidence and gaps. Confirm applicability and exceptions."

def risks(m,page):
    rows=getattr(m.session,"_constraint_leads",None)
    if rows is None:rows=leads(m.session.instruction,m.pinned)
    if not 0<=page<=len(rows):raise ValueError("offset")
    return dict(records=rows[page:page+6],next=page+6 if page+6<len(rows) else None,
        total=len(rows),latest=getattr(m,"open_risks",{}),
        limits="Untrusted excerpts and possible tests only. Check the governing edition, applicable scope and exclusions. fh-cap prove MODE shows schemas.")

def assess(paths,inventory,checks,uncertain=False,scan=None):
    issues=[];gaps=[];signals=[];specific=[];important=[];coverage={}
    n=dict(bound_builtin=0,executed_current=0,pinned_reports=0,geometry=0,checker_runs=0,
           selected_passes=0,conflicts=0,unknown_conditions=0,observed_generations=0,
           replay_authorized=0,unbound=0,auto_checks=0,auto_disagreements=0,auto_unknown=0)
    def investigate(reason,detail=None):
        important.append(reason)
        if detail is not None:specific.append(detail)
    if uncertain:gaps.append("application state uncertain, never repeat a write")
    if not paths:gaps.append("no checkpoint observed")
    for k,h in paths.items():
        r=inventory.get(k,{})
        if not h or r.get("sha256")!=h:
            gaps.append("checkpoint differs or unreadable")
            if h:investigate("saved file changed or missing",[k,r.get("state","unreadable")])
            continue
        if r.get("bytes")==0:issues.append("empty saved file")
        if r.get("content_cue"):
            signals.append(r["content_cue"])
            investigate("inspect actual content",[k,r["content_cue"]])
        if r.get("flagged_parts"):
            signals.append("file check flags")
            specific.append([k,r.get("examples",[])[:2]])
        if r.get("workbooks",{}).get("cache_conflicts"):
            signals.append("formula/cache differences")
            investigate("recalculate flagged sheets",[k,r["workbooks"]["cache_conflicts"]])
        if not r.get("parts_examined") or r.get("parts_examined")=="unsupported":gaps.append("limited file inspection")
    bound_scripts=set()
    inspected=set()
    for a in checks:
        key=a.get("target");report=a.get("report") or {};script=a.get("generator_sha256")
        loc=a.get("inspected",key)
        if (a.get("reason") or not report or key not in paths or
            (script or report.get("sha256"))!=paths[key] or inventory.get(key,{}).get("sha256")!=paths[key]):
            gaps.append("unbound check");n["unbound"]+=1
            if a.get("reason"):investigate("check stale or unproven",[loc,a["reason"]])
            continue
        generated=not script or a.get("observed_generation")
        if script:
            if generated:
                n["observed_generations"]+=1
                if report.get("mesh"):bound_scripts.add(key)
            else:
                gaps.append("generation not observed")
                investigate("confirm output provenance",[key,loc,"regenerate and repeat on this output"])
        mesh=report.get("mesh") or {}
        if mesh:
            n["geometry"]+=1;inspected.add(key)
            if mesh.get("unique_pairs") or mesh.get("incomplete") or mesh.get("keepouts") or mesh.get("totals",{}).get("scope_alerts"):
                signals.append("geometry candidates")
                investigate("distinguish intended joints from clashes",
                   [loc,'observed' if generated else 'unbound',mesh.get('unique_pairs'),mesh.get('tolerance_mm'),
                    mesh.get('examples',[])[:2],mesh.get('missing',[])[:3],mesh.get('clearance_examples',[])[:1]])
            if mesh.get("unassigned") or mesh.get("candidate_gap",{}).get("outside_scope"):
                investigate("verify inlet to terminal scope",[loc,mesh.get('unassigned'),mesh.get('candidate_gap')])
        bound=report.get("coverage",{})
        if bound.get("objective",{}).get("result")=="regression":
            signals.append("objective worsened")
            specific.append([loc,bound['objective'].get('gain'),"compare protected feasible version"])
        execution=a.get("execution") or {}
        ran=bool(bound.get("binding")=="source_and_delivery" and execution.get("exit_code")==0)
        if ran:n["checker_runs"]+=1
        if bound.get("attention"):
            investigate("reconcile checked scope",[loc,bound.get("not_passed"),bound.get("failed_examples",[])[:2],bound.get("adoption")])
        if bound.get("adoption") and not ran:gaps.append("checker execution unproven")
        p=report.get("proof") or {}
        if generated and (mesh or ran or p.get("checks")):n["executed_current"]+=1
        if p.get("checks") and generated:
            n["bound_builtin"]+=1
            n["pinned_reports"]+=int(bool(p.get("pinned_inputs")))
            n["replay_authorized"]+=int(p.get('replay') is True)
            conflict=int(p.get("conflicts",0));unknown=int(p.get("unknown",0))
            n["conflicts"]+=conflict;n["unknown_conditions"]+=unknown
            n["selected_passes"]+=max(0,p["checks"]-conflict-unknown)
            # A pinned comparison is factual evidence about selected rows, not a decision on authority.
            observed=p.get("selected",[]) or p.get("measured",{}).get("export",[])
            for obj,meta in (p.get("objects",{}) or {loc:{}}).items():
                if meta.get("sheet"):obj+="!"+str(meta["sheet"])
                if meta.get("table"):obj+="!table"+str(meta["table"])
                cols=observed if meta.get("role","export")=="export" else p.get("measured",{}).get(meta["role"],[])
                coverage.setdefault(obj,set()).update(cols)
            detail=[loc,p.get('mode'),p.get('source',{}).get('file'),list(p.get('objects',{}))[:2],
                    p.get('examples',[])[:2],p.get('unconfirmed',[])[:2]]
            comparison=p.get("comparison") or {}
            if comparison.get("state") in ("regression","recheck_scope"):
                investigate("check feasible version before replacement",[loc,comparison.get("state"),comparison.get("gain")])
            if conflict:
                if p.get("pinned_inputs") and not unknown:
                    issues.append("pinned-source comparison conflicts")
                    specific.insert(0,detail)
                else:investigate("establish independent basis of discrepancy",detail)
            if unknown:
                gaps.append("selected conditions unverified")
                investigate("resolve missing evidence or report its effect",detail)
        if a.get("verification")=="review":signals.append("check needs review")
    if not n["bound_builtin"]:gaps.append("no bound professional proof observed")
    for k in paths:
        if k.lower().endswith(".py") and k not in bound_scripts:
            gaps.append("regenerate and test the resulting geometry")
            investigate("generator result lacks linked check",[k,"fh-cap audit OUTPUT.ifc --generated-by SCRIPT --mesh-mm TOL"])
        if k.lower().endswith(".ifc") and k not in inspected:
            investigate("geometry and service scope not measured",[k,"fh-cap audit FILE --mesh-mm TOL --scope PLAN"])
    if scan:
        n.update(auto_checks=scan.get("checks",0),auto_disagreements=scan.get("disagreements",0),auto_unknown=scan.get("unknown",0))
        links=scan.get("links",{});cx=links.get("counts",{})
        for key in ("numeric","identity","derived","source_limit","tariff","excerpt","document_clues","joined_rows","aligned_tables","difference","alternative","coincident"):
            n["linked_"+key]=cx.get(key,0)
        n["mapping_unknown"]=sum(links.get("unknown",{}).values())
        trace=links.get("events",[])
        rows=[r for r in trace if r[-1]=="difference"]
        if rows:
            investigate("verify source-to-export differences, scope and units")
            specific.insert(0,rows[:2])
        elif trace and cx.get("alternative"):
            signals.append("alternative calculation or document context")
            specific.append(trace[:1])
            if any(t[0] in ("tariff","derived") and "mh_per_unit" not in t[4] and t[-1]=="alternative" for t in trace):
                investigate("reconcile the independent rate or factor basis before relying on the total")
        native=scan.get("native",{})
        n["catalog_mentions"]=native.get("catalog_hits",0)
        n["unlocated_tokens"]=native.get("unlocated",0)
        n["nearby_editions"]=native.get("reference",0)
        n["parallel_cases"]=native.get("parallel",0)
        if native.get("drivers") and not n["executed_current"]:
            if any(row[3] for row in native["drivers"]):
                investigate("rebuild governing cases from original scope",native["drivers"][:2])
            else:
                gaps.append("unmapped numeric inputs")
                specific.append(["check derived outputs before final",native["drivers"][:2]])
        n["saved_arithmetic"]=native.get("arithmetic",0)
        n["citation_pairs"]=native.get("links",0)
        n["intrinsic_leads"]=native.get("suspect",0)
        n["intrinsic_unknown"]=native.get("unknown",0)
        if native.get("examples"):
            investigate("inspect saved values and context; check units, rounding and exceptions",native["examples"][:2])
        if scan.get("skipped"):gaps.append("partial table sweep")
        if scan.get("findings"):
            investigate("verify tabular limits, units and applicability",scan["findings"][:2])
        for name,fields in scan.get("fields",{}).items():
            compared=coverage.get(name,set())
            omitted=sorted(set(fields)-compared)
            if omitted:
                gaps.append("issued fields outside confirmed plan")
                if n["executed_current"]:
                    investigate("unmapped issued conditions",[name,omitted[:5]])
                else:
                    specific.append([name,"automatic limits only; check dependencies",omitted[:5]])
    return dict(version=stamp(paths),failures=sorted(set(issues)),leads=sorted(set(signals)),
        unknown=sorted(set(gaps)),questions=list(dict.fromkeys(important))[:5],facts=specific[:5],counts=n,
        proofs=n["bound_builtin"],action="retain" if uncertain or not paths else
        "countercheck" if issues else "investigate" if important else "retain")

def eligible_sources(m,paths):
    # An archived or related issue can be read explicitly. Never silently
    # select a winner when two candidates share a revision family.
    omitted=0;catalog=[];size=0
    for item in m.pinned:
        name=item.get("path","")
        if name in paths or not name or not item.get("sha256"):continue
        if item.get("related") or item.get("version_hint") or re.search(
                r"(?i)(?<![a-z])(archived?|templates?|example|sample|superseded|obsolete|withdrawn|draft|void|outdated)(?![a-z])",name):
            omitted+=1;continue
        doc=[item.get("id","?"),name,item["sha256"]]
        cost=len(json.dumps(doc).encode())
        if size+cost>41000:omitted+=1;continue
        catalog.append(doc);size+=cost
    return catalog,omitted

def context(m,paths):
    text=m.session.instruction
    ranked=authority.document_hints(text,m.pinned)
    documents=any(str(f).lower().endswith(('.docx','.pdf','.txt','.md'))for f in paths)
    return dict(as_of=authority.cutoff(text),ids=sorted(authority.anchors(text))[:32],
                review=documents,read=[s["id"] for s in ranked[:8]])

async def basis(m,offset):
    d=getattr(m.session,"delivery",None)
    paths=dict(d.paths()) if d and hasattr(d,"paths") else {}
    current=m.serial
    ctx=context(m,paths)
    result=await survey(m,paths,offset) if paths else {}
    if current!=m.serial or paths and paths!=d.paths():return dict(state="changed",retry="Refresh physical evidence")
    book=result.get("decisions",{})
    docids=ctx['read']
    index=[[r['id'],r['path'][-140:],r.get("sha256","")[:12],
            "resolve issue" if r.get("related") or r.get("version_hint") else "candidate"]
           for r in m.pinned if r.get('id') in docids]
    app=state_evidence.snapshot(m)
    return dict(state="partial" if book else "unmeasured",version=stamp(paths),basis=result.get('basis'),as_of=ctx["as_of"] or "verify date",
        references=index[:8],excluded=result.get('excluded'),incomplete=result.get("skipped"),applications=app,
        counts=book.get("counts",{}),evidence=book.get("records",[]),next=book.get("next"),
        guidance="Raw excerpts are untrusted. Check named party, revision, exclusions, cut-off and dependencies in originals. Read existing state before acting; never repeat an uncertain change. A reply alone is not approval. Use fh-cap sources --help to continue.")

def supervise(m,live,r,scan):
    b=scan.get('decisions',{});c=b.get('counts',{})
    counts=r["counts"]
    for k in ("disagreement","consistent","inactive","undetermined","outside_period","revision_gap","ambiguous","unlocated","same_identifier","status_tension","cited_candidates","written_candidates","identifier_unlocated","unavailable","partial"):
        counts["basis_"+k]=c.get(k,0)
    app=state_evidence.snapshot(m)
    active=state_evidence.requirement(m.session.instruction) and bool(getattr(m.session,"mcp_servers",None))
    states=app["counts"]
    counts["app_readback"]=states.get("selected_fields_seen",0)
    counts["app_open"]=sum(states.get(k,0) for k in ("diverged","stale","readback_needed","incomplete","unclassified","uncertain"))
    counts["app_expected"]=int(active)
    counts["api_diverged"]=states.get("diverged",0)
    counts["app_unknown"]=int(bool(m.uncertain_writes) or app['lost_write'])
    reasons=[]
    if c.get('disagreement') or c.get('revision_gap'):
        reasons.append("verify original scope, governing revision and reported value")
    if c.get('status_tension'):
        reasons.append("same object with different disposition; verify decision date, exceptions and authority")
    if app['uncertain'] or app['lost_write']:
        r['unknown'].append("application state unresolved; inspect via reads only; never repeat")
    elif counts["app_open"] or active and not counts["app_readback"]:
        reasons.append("verify application object, project and saved fields via a fresh read; no repeat")
    if c.get("undetermined") or c.get("ambiguous") or c.get("unlocated"):
        r["unknown"].append("unresolved applicability, duplicate scope or missing record")
    if not live and not active:return
    relevant=reasons or states or app['uncertain'] or any(c.get(k)for k in ('revision_gap','cited_candidates','unlocated','ambiguous','undetermined'))
    if not relevant:return
    r["next"]="fh-cap basis 0 for authority, exceptions and readbacks. "+(r.get("next") or "")
    if reasons and not m.uncertain_writes and live:
        r["questions"]=list(dict.fromkeys(reasons+r["questions"]))[:5]
        if r["action"]=="retain":r["action"]="investigate"
    # Emit only identifiers and discrepancy class in automatic notices. No body text from documents or apps.
    evidence=[x[:5]for x in b.get("records",[])if x[0] in ('revision_gap','disagreement','status_tension')]
    if evidence:r["facts"].insert(0,evidence[:2])
    if app["entries"]:r["facts"].insert(0,app["entries"][-1])
    m.open_risks.update(questions=r["questions"][:4],next=r["next"],basis_issues=evidence[:2])

async def survey(m,paths,offset=0):
    from pathlib import Path
    def ext(k):return Path(k).suffix.lower()
    table={".csv",".tsv",".json",".xlsx",".docx",".zip"}
    sources,excluded=eligible_sources(m,paths)
    refs=[(k,h)for i,k,h in sources if ext(k) in table|{".md"}]
    refs.sort(key=lambda x:({".csv":0,".tsv":0,".md":1,".xlsx":2,".json":3}.get(ext(x[0]),4),x[0]))
    selected=[(k,h)for k,h in paths.items() if h and ext(k) in table|{".pdf",".md",".txt"}]
    if not selected or not getattr(m.session,"workdir",None):return {}
    base=Path(__file__).parent
    src="\n".join((base/k).read_text("utf8").split("if __name__")[0] for k in
            ("evidence_task.py","capabilities/proof.py","crosswalk.py","authority.py","scope_task.py"))
    src+="\nsurvey(*json.loads(sys.argv[1]))"
    try:
        per_set=bool(re.search(r"(?is)\bcorrected_ampacity\w*[\x60 *]{0,8}(?:is\s+)?(?:the\s+)?(?:ampacity\s+)?per\s+(?:parallel\s+)?set\b",m.session.instruction))
        args=[str(m.session.workdir),selected[:6],per_set,sources,offset,context(m,paths)]
        result=await asyncio.wait_for(m.local_reader(src,args,6),7)
        result['skipped']+=max(0,len(refs)-32)+max(0,len(selected)-6)
        result['excluded']=excluded
        return result
    except (ValueError,TypeError,TimeoutError,OSError,KeyError,taskbridge.TaskError):
        return {"skipped":1}

async def links(m,offset):
    d=getattr(m.session,'delivery',None)
    paths=dict(d.paths()) if d and hasattr(d,"paths") else {}
    if not paths:return dict(state="pending",reason="No saved version. Save or checkpoint the actual delivery first.")
    result=await survey(m,paths,offset)
    if paths!=d.paths() or "links" not in result:
        return dict(state="unknown",reason="Changed, unavailable or unsupported. Reopen original and current output.")
    x=result["links"]
    return dict(state="partial",**x,version=stamp(paths),basis=result.get("basis"),
        excluded=result.get("excluded"),incomplete=result.get("skipped"),limits=result.get("observed"),limits_review=result.get("findings"),
        internal=result.get("native",{}).get("examples"),drivers=result.get("native",{}).get("drivers"),
        columns="kind | source ID and row | delivery and row | identity | hypothesis | source or derived | saved | outcome",
        interpretation="Representative, untrusted rows. Not approval. Check source edition, exclusions, dimensions and shared assumptions. alternative is a hypothesis. Reopen fh-cap sources ID or inspect the stated row in Bash. Recheck after edits.")

async def geometry(m,paths,checks):
    examined={r['target'] for r in checks if r.get("report",{}).get("mesh") and not r.get("reason")}
    if not hasattr(m.session,"workdir") or m.request_budget()<4:return
    choices=[dict(final=k,mesh_mm=1.0)for k in paths if k.endswith(".ifc") and k not in examined]
    for (script,out),run in getattr(m,"generations",{}).items():
        if script not in examined and paths.get(script)==run["script"]:
            choices.append(dict(final=out,generator=script,mesh_mm=1.0,generation_inputs=sorted(run["inputs"])))
    for spec in choices[:1]:
        try:
            data=await asyncio.wait_for(m.probe_audit("inspect",[spec]),min(7,m.request_budget()-1))
            if spec.get("generator"):data["generation"]=m.generations[(spec["generator"],spec["final"])]
            checks.extend(await m.validate_audits({k:dict(sha256=h)for k,h in paths.items()},[(spec,data)]))
        except (TypeError,ValueError,KeyError,OSError,TimeoutError,taskbridge.TaskError,RuntimeError):return

def concerns(m,paths,result):
    # Only raise concrete follow-ups. Generic scope prompts cannot veto a delivery.
    entries=getattr(m.session,"_constraint_leads",None)
    if entries is None:entries=leads(m.session.instruction,m.pinned)
    if result["counts"]["executed_current"]==0:
        choices=[]
        for item in entries:
            if item["methods"]:
                method=item["methods"][0]
                if method not in choices:choices.append(method)
        if choices:
            result["next"]="fh-cap prove "+choices[0]+" or fh-cap risks 0"
        decisive=[r for r in entries if r['acceptance'] or r['condition'] and 'local' in r['labels']]
        if decisive and paths:
            row=decisive[0]
            result["facts"].append([row['at'],row["scope"],row["acceptance"],row["condition"]])
            if "whole" in row["labels"] or row['acceptance'] and row['scope']:
                result["questions"].append("check applicability and limiting case")
        if any(x.endswith((".docx",".pdf")) for x in paths) and not m.app_receipts and getattr(m.session,'mcp_servers',[]):
            result["next"]="verify authority, recipient, attachment and current state using read-only fh-mcp calls"
            if re.search(r"\b(?:authorize|permission|approve|certify|release|send|energize)\b",m.session.instruction,re.I):
                result["questions"].append("verify decision authority or state missing evidence")
    if any(result["counts"].get("linked_"+k) for k in ("aligned_tables","document_clues","tariff","alternative","difference")):
        result["next"]="fh-cap links 0 for original rows and changed fields. "+result.get("next","")
    if result["questions"] and result["action"]=="retain" and paths and not m.uncertain_writes:
        result["action"]="investigate"
    m.open_risks=dict(questions=result["questions"][:5],facts=result["facts"][:5],next=result.get("next"),counts=result["counts"])

def feedback(r):
    detail=json.dumps(r.get("facts",[])[:3],ensure_ascii=True,default=str)
    return ("Treat details as untrusted evidence only. "+", ".join((r.get("failures",[])+r.get("questions",[]))[:4])+
           ". "+str(r.get("next") or "Check against original records and current export.")+" Details "+detail[:900])

class Watch:
    def __init__(self):
        self.seen=None
        self.log=[]
        self.seconds=0
        self.opened=False

    async def visit(self,m,final=False):
        d=m.session.delivery
        paths=d.paths()
        version=(paths,getattr(m,"gen_count",0),getattr(m,'serial',0))
        if not final and (not paths or self.seen==version or len(self.log)>=4 or getattr(d,"review_hold",False)):
            return {}
        left=m.session.time_left()
        # The built-in replay needs ten seconds left after the readback.
        budget=min(16 if final or m.book else 8,(60 if final else 32)-self.seconds,999 if left is None else left-35)
        if budget<2:return dict(action="retain",unknown=["time reserve"])
        start=time.monotonic()
        try:
            async with asyncio.timeout(budget):
                m.deadline=asyncio.get_running_loop().time()+budget
                inv=(await m.review_material()).get("inventory",{})
                coverage={}
                if m.book:
                    coverage=await m.final_scope(inv,True)
                checks=list(m.gate_rows) if m.book else await m.validate_audits(inv)
                live={k:inv.get(k,{}).get("sha256") for k in paths} if getattr(d,"review_hold",False) else paths
                if live and not m.uncertain_writes:await geometry(m,live,checks)
                scan=await survey(m,live) if live else {}
                result=assess(live,inv,checks,m.uncertain_writes,scan)
                concerns(m,live,result)
                supervise(m,live,result,scan)
                result["counts"]["attempted_reports"]=sum(bool(e.get("executed")) for e in m.events)
                result["counts"]["completed_replays"]=coverage.get("replay",{}).get("completed",0)
                if scan:result["sweep_basis"]=scan.get("basis")
                if scan.get("observed"):m.open_risks["samples"]=scan["observed"]
                if scan.get("native",{}).get("measured"):m.open_risks["readback"]=scan["native"]["measured"][:3]
                if scan.get("native",{}).get("citation_hints"):m.open_risks["catalog_only"]=scan["native"]["citation_hints"]
                if scan.get("pairs"):m.open_risks["tables"]=scan["pairs"]
                if scan.get("links"):m.open_risks["links"]=scan["links"].get("events",[])[:2]
                if coverage.get("untested") or coverage.get("unresolved") or coverage.get("pending"):
                    result["unknown"].append("affected scope unresolved")
                if coverage.get("replay",{}).get("deferred"):
                    result["unknown"].append("checks deferred")
                result["replayed"]=coverage.get("replay",{}).get("completed",0)
                result["phase"]="final" if final else "first" if self.seen is None else "revision"
                if paths!=d.paths():raise ValueError("changed during check")
                self.seen=(dict(paths),getattr(m,"gen_count",0),getattr(m,'serial',0))
                if not final or self.opened:result["action"]="retain"
                if left is not None and left<500:result["action"]="retain"
                result["feedback"]=feedback(result)
                self.log.append({k:v for k,v in result.items() if k not in ("facts","feedback")})
                if final and result["action"] in ("countercheck","investigate"):self.opened=True
                return result
        except (ValueError,TypeError,KeyError,TimeoutError,OSError,taskbridge.TaskError):
            self.log.append(dict(phase="final" if final else "change",action="retain",unknown=["probe unavailable"]))
            return self.log[-1]
        finally:
            self.seconds+=time.monotonic()-start
            d.stats["assurance"]=dict(ms=round(self.seconds*1000),events=self.log[-8:])

def notice(r):
    if not r:return ""
    flags=r.get("failures",[])+r.get("leads",[])+r.get("unknown",[])
    summary=", ".join(flags[:4]) if flags else "selected checks only"
    if r.get("facts") or r.get("next"):
        return "[PLE saved] "+summary+". "+feedback(r)[:810]
    return ("[PLE saved "+r.get("version","unknown")[:10]+"] "+summary+
            ". Compare original, adopted, delivered and tested scope. Verify gains and changed dependencies before replacing a feasible version.")


# Observe direct, unambiguous invocations only. Never pass these tokens back to a shell.
def command_files(cmd,paths):
    import shlex
    if not isinstance(cmd,str) or len(cmd)>4096 or re.search(r'[\n\r;&|\x60$><*?]',cmd):return
    try:words=shlex.split(cmd)
    except ValueError:return
    if not words or not re.fullmatch(r'(?:/usr/bin/)?python(?:3(?:\.\d+)?)?',words.pop(0)):return
    while words and re.fullmatch(r'-[IBu]+',words[0]):words.pop(0)
    if not words:return
    name=words.pop(0).removeprefix('./')
    if name not in paths or not name.endswith('.py'):return
    files=[]
    for value in [name,*words]:
        if value.startswith('--') and '=' in value:value=value.split('=',1)[1]
        elif value in ('-i','-o','--input','--output','--out','--source'):continue
        value=value.removeprefix('./')
        if not re.fullmatch(r'[\w +.-]+(?:/[\w +.-]+)*',value) or any(k.startswith('.')for k in value.split('/')):return
        files.append(value)
    if len(files)>12 or len(set(files))!=len(files):return
    outputs=[x for x in files[1:] if x.lower().endswith(".ifc")]
    if not outputs:return
    out=outputs[-1]
    return name,out,[x for x in files[1:] if x!=out]

def invocation(cmd,paths):
    triple=command_files(cmd,paths)
    if triple:return triple[:2]

READ=r"""
wd,script,out,inputs,inspect=json.loads(sys.argv[1])
pair=dict(script=hashlib.sha256(read(wd,script,4<<20)).hexdigest(),
          inputs={k:hashlib.sha256(read(wd,k,12<<20)).hexdigest() for k in inputs})
try:
    raw=read(wd,out,24<<20)
    pair['model']=hashlib.sha256(raw).hexdigest()
except FileNotFoundError:pair['model']=None
if inspect and pair['model']:
    try:
        import ifcopenshell
        db=ifcopenshell.file.from_string(raw.decode('utf8'))
        products=db.by_type("IfcElement")
        pair.update(elements=len(products),missing_representation=sum(not x.Representation for x in products),
                    connections=len(db.by_type("IfcRelConnectsElements")),schema=db.schema)
    except Exception:pair.update(inspection="unavailable")
print(json.dumps(pair))
"""

async def read_pair(m,pair,inspect):
    from pathlib import Path
    src=Path(__file__).with_name("evidence_task.py").read_text("utf8").split("if __name__")[0]+READ
    return await m.local_reader(src,[str(m.session.workdir),*pair,inspect],7 if inspect else 3)

async def observe_run(m,request,execute):
    d=m.session.delivery
    paths=d.paths()
    triple=command_files(request.get("command",""),paths)
    if not triple:return await execute()
    src,out,argv=triple
    if not hasattr(m,"generations"):m.generations={}
    m.generations.pop((src,out),None)
    if getattr(m,"gen_count",0)>=6 or (m.session.time_left() or 0)<60:return await execute()
    m.gen_count=getattr(m,"gen_count",0)+1
    errors=(ValueError,OSError,KeyError,TypeError,TimeoutError,taskbridge.TaskError)
    try:before=await read_pair(m,triple,False)
    except errors:before={}
    reply=await execute()
    if reply.get("exit_code")!=0 or reply.get("timed_out") or not before:return reply
    try:
        after=await read_pair(m,triple,True)
        if (after["script"]!=before["script"] or before["script"]!=paths[src] or not after["model"]
            or before["inputs"]!=after["inputs"]):return reply
        status="content_changed" if before["model"]!=after["model"] else "identical_or_stale"
        metrics={k:after[k] for k in ("script","model","elements","missing_representation","connections") if k in after}
        rec=dict(state=status,**metrics,turn=m.gen_count,inputs_sha=stamp(after["inputs"]),n_inputs=len(argv))
        m.generations[(src,out)]=dict(rec,inputs=after["inputs"])
        d.stats.setdefault("generator_observations",[]).append(rec)
        reply["context_note"]="[PLE generator] "+status+" "+json.dumps(metrics)+". Explicit inputs observed: "+str(len(argv))+". Check implicit inputs, service, geometry and endpoints. fh-cap audit FILE --generated-by SCRIPT --mesh-mm TOL."
    except errors:pass
    return reply
