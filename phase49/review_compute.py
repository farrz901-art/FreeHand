"""Embedded after evidence_task, proof and objects. Bind source and result independently.
This program accepts a validated selection, never project code or an audit script.
"""
import copy,unicodedata
def pack(v):
    return json.dumps(v,ensure_ascii=False,allow_nan=False,separators=(',',':'))
def fingerprint(b):return hashlib.sha256(b).hexdigest()
def sample(v,n=160):
    s=pack(v)
    return v if len(s.encode())<=n else s.encode()[:n-4].decode(errors='ignore')+'...'

def excerpt(name,b,q):
    if q.get("native"):
        desc=dict(q,page=q["page"] or 1)
        gen=native_match(native_records(name,b,desc),desc)
        rows=list(itertools.islice(gen,5))
        return dict(state='selected' if rows else 'no_match_in_selection',
                    first=[sample(r,395) for r in rows[:4]],more=len(rows)>4,page=desc['page'])
    def fold(s):return " ".join(unicodedata.normalize("NFKC",s).casefold().split())
    term=fold(q["find"]);p=q['page']
    previous=[];hits=[];left=0;header=None
    # Preserve line/cell labels. Reject projection of a silent page as a confirmed absence.
    for page in ([p,p+1] if q.get("through") else [p]):
        for address,line in itertools.islice(lines(name,b,page),30000):
            if not line.strip():continue
            if not header:header=[address,line[:125]]
            text=fold(line);pos=text.find(term)
            record=[address,line[max(0,pos-65):max(190,pos+len(term)+75)]]
            if pos>=0 or (q.get("anchor") and text and len(text)>6 and text in fold(q['anchor'])):
                if not hits:hits=previous[-2:]
                left=3
            if left:
                if record not in hits:hits.append(record)
                left-=1
                if len(hits)>=6:break
            previous=[record]
        if len(hits)>=6:break
    return dict(state='context' if hits else 'no_literal_in_excerpt',page=p,
                first_line=header,lines=hits[:6])

def result(root,bindings,q):
    index={r["id"]:r for r in bindings}
    require(len(index)==len(bindings))
    def load(ref):
        b=read(root,ref["path"])
        if fingerprint(b)!=ref['sha256']:raise RuntimeError("drift")
        return b
    files={}
    for k,r in index.items():
        files[r['path']]=load(r)
        require(sum(map(len,files.values()))<=96<<20)
    schema=q.get('proof')
    if not schema:
        path=index[q['id']]['path'];b=files[path]
        if 'member' in q:
            path=q['member'];b=part(b,path)
        res=excerpt(path,b,q)
    else:
        inputs={};source=set();saved=set();tables={};shared=False;suspect=False
        for key,t in schema['tables'].items():
            r=index[t['id']];path=r["path"]
            raw=files[path]
            for member in t.get('members',[]):raw=part(raw,member)
            sha=fingerprint(raw)
            output=key in ('export','summary','register','totals')
            if output:saved.add(sha)
            else:
                source.add(sha)
                if not t['id'].startswith('S'):shared=True
            selected=load_rows(dict(t,file=path),files,key=="authority",schema["mode"]=="windows")
            n=len(selected)
            if "range" in t:
                start,end=t["range"];require(end<=n);selected=selected[start-1:end]
            require(selected and len(selected)<=5000)
            if any(row.get('confidence') in ('lead','unknown') for row in selected):suspect=True
            tables[key]=selected
            inputs[key]=dict(id=t['id'],version=r['sha256'],member_hash=sha,total=n,count=len(selected),
                             identity=fingerprint(pack([x.get('id',[x.get('from'),x.get('to')]) for x in selected]).encode()),
                             records=fingerprint(pack(selected).encode()),first=sample(selected[0],150))
        for independent in ("authority","mandatory"):
            if independent in inputs and any(inputs[independent]["member_hash"]==inputs[k]["member_hash"]
                    for k in ("source","export","register","totals") if k in inputs):shared=True
        if schema.get('crossings_from_dxf'):
            require(schema["mode"]=="objects" and 'assets'in tables)
            tables['export']=crossing_records(tables["assets"],tables["export"],schema)
        def run(ts):
            result=evaluate(schema,ts)
            return dict(checks=result['checks'],conflicts=result['conflicts'],unknown=result['unknown'],
                        examples=result['examples'][:3],gaps=result['unconfirmed'][:2],
                        counts=result['counts'],population=result.get("population"),extremes=result.get("max_abs_error",{}))
        # Probe.cases and balance derive new input columns. Never perturb a mutated base.
        base=run(copy.deepcopy(tables))
        origin='same_origin' if shared or source&saved else 'separate_files'
        state='unverified' if origin!='separate_files' or suspect or base['unknown'] or not base['checks'] else (
            'conflict' if base['conflicts'] else 'consistent_in_selection')
        res=dict(state=state,mode=schema['mode'],origin=origin,inputs=inputs,base=base)
        if 'alternative' in schema:
            a=schema['alternative']
            matching=[x for x in tables['source'] if str(x.get('id'))==a['id']]
            if len(matching)==1 and a['field'] in matching[0]:
                row=matching[0];old=number(row[a['field']]);row[a['field']]=a['value']
                res['sensitivity_only']=dict(original=old,**a,outcome=run(tables))
            else:res['sensitivity_only']=dict(state='ambiguous perturbation')
    for r in index.values():load(r)
    return res

def entry(root,bindings,q):
    try:
        v=result(root,bindings,q)
        if len(pack(v).encode())>18500:raise ValueError()
        return v
    except RuntimeError as err:
        if str(err)=="drift":return {"state":"source_changed"}
        return {"state":"unavailable"}
    except (TypeError,OSError,KeyError,ValueError,ArithmeticError,IndexError,ImportError,AttributeError,StopIteration,ET.ParseError,zipfile.BadZipFile,csv.Error,subprocess.SubprocessError):
        return {"state":"unavailable"}

if __name__=="__main__":
    print(pack(entry(*json.loads(sys.argv[1]))))
