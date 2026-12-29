"""Task-local reading and bounded search. The controller, never a model, owns cursors and cache seals."""
import asyncio,base64,hashlib,json,re,shlex
from pathlib import Path
from uuid import uuid4
import review2,critique,taskbridge

def reader_command(program,params):
    # Only bundled reader code is compressed. Paths and other untrusted data stay in argv.
    if len(program.encode())>74000:
        import zlib
        source=base64.b64encode(zlib.compress(program.encode(),1)).decode("ascii")
        program="import zlib,base64;exec(compile(zlib.decompress(base64.b64decode("+repr(source)+")),'<bundled-reader>','exec'))"
    cmd=shlex.join(["python3","-I","-B","-c",program,params])
    if len(cmd.encode())>110000:raise ValueError("reader request")
    return cmd

def source_program(name):
    root=Path(__file__).parent
    return (root/'evidence_task.py').read_text('utf8').split('if __name__')[0]+(root/name).read_text('utf8')

PART=r"""
import os,stat,json,sys,base64
token,skip,n=json.loads(sys.argv[1])
p='/tmp/fh-img-'+token
fd=os.open(p,os.O_NOFOLLOW|os.O_NONBLOCK|os.O_RDONLY)
with os.fdopen(fd,'rb')as f:
    st=os.fstat(fd)
    if not stat.S_ISREG(st.st_mode)or st.st_nlink!=1 or st.st_size!=n:raise ValueError()
    f.seek(skip);b=f.read(21000)
if skip+len(b)==n:os.unlink(p)
print(json.dumps(dict(block=base64.b64encode(b).decode(),offset=skip,length=n)))
"""
def dumps(o):return json.dumps(o,ensure_ascii=False,separators=(',',':'))
class Investigator:
    async def local_reader(self,src,args,seconds):
        cmd=reader_command(src,dumps(args))
        r=await asyncio.wait_for(self.session.exec(cmd,timeout_sec=seconds),seconds+1)
        if r['timed_out'] or r['truncated'] or r['exit_code'] or len(r['output'].encode())>42000:raise ValueError("incomplete transport")
        return json.loads(r['output'],object_pairs_hook=review2.distinct)

    async def picture(self,row,q):
        failure=dict(id=row['id'],status="invalid_transport",matches=[])
        try:
            async with asyncio.timeout(20):
                critique.queries([q])
                if q['id']!=row['id'] or 'crop' not in q:raise ValueError()
                ticket=uuid4().hex
                info={k:row[k]for k in ('id','path','sha256')}
                rec=await self.local_reader(source_program('lens_task.py'),[str(self.session.workdir),info,q,ticket],15)
                if rec==dict(id=q["id"],sha256=info["sha256"],status="visual_unavailable",matches=[]):return rec
                if rec["id"]!=q["id"] or rec['sha256']!=info["sha256"] or rec["status"]!="partial":raise ValueError()
                n=rec.pop("length")
                if type(n)!=int or not 4<=n<=196608 or rec.pop("offset")!=0:raise ValueError()
                buf=bytearray(base64.b64decode(rec.pop("block"),validate=True))
                if len(buf)!=min(n,21000):raise ValueError()
                while len(buf)<n:
                    part=await self.local_reader(PART,[ticket,len(buf),n],3)
                    if part["offset"]!=len(buf) or part['length']!=n:raise ValueError()
                    chunk=base64.b64decode(part['block'],validate=True)
                    if len(chunk)!=min(21000,n-len(buf)):raise ValueError()
                    buf.extend(chunk)
                critique.check_picture(bytes(buf),rec['matches'],q)
                review2.protect(dumps(rec))
                rec.update(jpeg=base64.b64encode(buf).decode(),blocks=(n+20999)//21000)
                return rec
        except (ValueError,KeyError,IndexError,TypeError,TimeoutError,OSError,taskbridge.TaskError):
            return failure

    async def preview(self):
        # First turn is optional. No default image tax on ordinary text queries.
        if not self.vision or (self.session.time_left() or 0)<690:return
        words=set(re.findall(r'[a-z0-9]{3,}',self.session.instruction.lower()))
        candidates=[]
        for row in self.pool.values():
            p=Path(row['path'])
            if not row['id'].startswith('S') or p.suffix.lower() not in ('.pdf','.png','.jpg','.jpeg'):continue
            terms=set(re.findall(r'[a-z0-9]{3,}',p.stem.lower()))
            if p.suffix.lower()=='.pdf' and row.get('status') not in ('unread','empty') and not (row.get('related') and terms&words):continue
            weight=len(words & terms)*3+bool(row.get('related'))*2+bool(terms&{'legend','schedule','section','plan','revision','revb'})
            if row.get('version_hint'):weight-=4
            if weight>0:candidates.append((weight,row))
        if not candidates:return
        row=max(candidates,key=lambda item:item[0])[1]
        q=dict(id=row['id'],find="",page=1,crop=[0,0,1,1])
        r=await self.picture(row,q)
        if r.get('jpeg'):
            self.preview_source=row
            return dict(query=q,record=r)

    async def library(self,roots,term,start=0,cursor=None,review=False,advance=False):
        if not hasattr(self,'shelf'):
            self.shelf=uuid4().hex
            self.seals={};self.turns={}
        if cursor:
            if cursor not in self.turns:raise ValueError("expired cursor")
            roots,term,start,offset,gap,seen=self.turns.pop(cursor) if advance else self.turns[cursor]
        else:offset=0;gap=bool(start);seen=False
        if not term.strip() or len(term)>160 or not 0<=start<=len(roots):raise ValueError()
        review2.protect(term)
        data=[];notes=[];idx=start;cached=0
        seconds=12 if review else min(15,self.request_budget())
        until=asyncio.get_running_loop().time()+seconds
        scope=bool((getattr(self.session,'_sources',None)or{}).get('scan_limit')) and len(roots)>1
        while idx<len(roots) and len(data)<10 and len(notes)<28:
            left=until-asyncio.get_running_loop().time()
            if left<1.2:break
            group=[]
            for x in roots[idx:idx+min(16,28-len(notes))]:
                if not x.get('sha256'):break
                key=(Path(x["path"]).suffix.lower(),x['sha256'])
                group.append(dict(id=x["id"],path=x["path"],sha256=x["sha256"],prior=self.seals.get(key),offset=offset if not group else 0))
            if not group:
                notes.append(dict(id=roots[idx]["id"],reason="unfixed"));gap=True;idx+=1;continue
            try:
                res=await self.local_reader(source_program('library_task.py'),
                    [str(self.session.workdir),self.shelf,term,group,min(7,left-1),10-len(data)],int(left))
                if not res:break
                for v in res:
                    row=roots[idx]
                    if v["id"]!=row["id"] or v['version']!=row['sha256']:raise ValueError()
                    if v.get("token"):self.seals[(Path(row["path"]).suffix.lower(),row['sha256'])]=v["token"]
                    cached+=int(v["cache_hit"])
                    why=v.get("reason")
                    notes.append(dict(id=row["id"],pages=[v["parsed"],v["total"]],blank=v["blank"][:16],low=v["low"][:16],
                        counts=[len(v["blank"]),len(v["low"])],reason=why))
                    if v["hits"]:
                        self.observed.add(row["id"])
                        data.append(dict(id=row["id"],path=row["path"],sha256=row["sha256"],version_hint=row.get('version_hint'),
                            related=row.get('related',[]),matches=v["hits"]))
                        seen=True
                    if v["more"]:
                        offset=v.get("next",0)
                        if not v.get('token') and not offset:gap=True;idx+=1
                        break
                    if v["state"]!="searched_text":gap=True
                    idx+=1;offset=0
                if offset or (res[-1]["more"] and not review):break
            except (ValueError,KeyError,TypeError,TimeoutError,OSError,taskbridge.TaskError):
                notes.append(dict(id=roots[idx]["id"] if idx<len(roots) else None,reason="transport_incomplete"));break
        token=None
        if idx<len(roots) and (not review or advance):
            token=uuid4().hex[:16];self.turns[token]=(roots,term,idx,offset,gap,seen)
            if len(self.turns)>24:self.turns.pop(next(iter(self.turns)))
        partial=gap or scope or idx<len(roots) or not roots
        state=("hits" if seen else "not_found_in_text") if not partial else ("partial_hits" if seen else "incomplete")
        reply=dict(status=state,partial=partial,results=data,range=notes,visited_until=idx,total=len(roots),cache_hits=cached,
                next_cursor=token,scope="Pinned text only. One hit per page and span. Low/blank pages need visual review. Version names are leads.")
        review2.protect(dumps(reply))
        return reply

    async def library_leads(self,term):
        roots=[x for x in self.pool.values() if x['id'].startswith('S')]
        tokens=set(re.findall(r"[a-z0-9]{3,}",term.lower()))
        def priority(x):
            match=len(tokens & set(re.findall(r"[a-z0-9]{3,}",x["path"].lower())))
            return (-match,not bool(x.get("related")),not x["path"].lower().endswith(".pdf"))
        results=await self.library(sorted(roots,key=priority),term,review=True)
        hits=[["scope",results["status"]]]
        for row in results["results"][:3]:
            item=row["matches"][0]
            hits.append([row["id"],row['path'][-66:],row['sha256'],[item["page"],item["end"]],item["snippet"][:148]])
        sig=hashlib.sha256(dumps(hits).encode()).hexdigest()
        if not hasattr(self,"lead_hashes"):self.lead_hashes={}
        if self.lead_hashes.setdefault(term,sig)!=sig:return dict(id="SALL",status="source_changed",matches=[])
        return dict(id="SALL",status="partial" if len(hits)>1 else "unavailable",sha256=sig,matches=hits if len(hits)>1 else [])

    async def by_term(self,row,q):
        result=await self.library([row],q['find'],review=True)
        if not result['results']:
            reason=next((x.get('reason')for x in result['range'] if x.get('reason')),result['status'])
            return dict(id=row['id'],status=reason,matches=[])
        hits=result['results'][0]['matches']
        return dict(id=row['id'],status='partial',sha256=row['sha256'],matches=[
            ['p%d-%d'%(x['page'],x['end']),x['snippet']]for x in hits[:3]]+[['scope',result['status']]])

    async def compute(self,q,refs):
        # Static trusted libraries. No arbitrary path, shell fragment, solver plan or formula execution.
        root=Path(__file__).parent
        program=source_program("capabilities/proof.py")+"\n"+(root/"capabilities/objects.py").read_text("utf8")+"\n"+(root/"review_compute.py").read_text("utf8")
        binding=[{k:r[k]for k in ('id','path','sha256')} for r in refs]
        ret=await self.local_reader(program,[str(self.session.workdir),binding,q],12)
        if ret.get('state')=='source_changed':raise ValueError("evidence drift")
        review2.protect(dumps(ret))
        return ret

    async def calculate(self,q,fresh=None):
        p=q['proof'];bindings={}
        for table in p["tables"].values():
            k=table["id"];r=self.pool[k]
            if k.startswith('F') and fresh is not None:r=dict(r,sha256=fresh[r["path"]]["sha256"])
            bindings[k]=r
        data=await self.compute(q,bindings.values())
        ident=hashlib.sha256(dumps(q).encode()).hexdigest()
        if not hasattr(self,"independent"):self.independent={}
        if data["state"]=="unavailable":
            self.independent.setdefault(ident,None)
            return dict(id=q["id"],status="unavailable",matches=[])
        # Recalculate all selected dependencies. Never allow a new primary key or a smaller
        # selected population to silently replace the original after an edit.
        data["plan"]=ident
        for label,t in p["tables"].items():
            r=data['inputs'][label]
            if r['version']!=bindings[t['id']]['sha256'] or r['id']!=t['id']:raise ValueError("bad binding")
        if fresh is not None:
            old=self.independent.get(ident)
            if not old or old['origin']!='separate_files':return dict(status='unknown')
            for k,r in data["inputs"].items():
                prev=old["inputs"][k]
                if r['id'].startswith('S') and r!=prev:raise ValueError("source changed")
                if r['id'].startswith('F') and ('range' in p['tables'][k] or 'where' in p['tables'][k] or 'region' in p['tables'][k] or 'find' in p['tables'][k]):
                    if r['total']!=prev['total'] or r['identity']!=prev['identity']:data['state']='unverified'
            return dict(status={"consistent_in_selection":"consistent_in_scope","conflict":"review"}.get(data['state'],'unknown'),
                plan=ident,prior=old['state'],current=data['state'],checks=data['base']['checks'],
                checked={k:[r['version'],r['records'],r['count']]for k,r in data["inputs"].items()})
        self.independent[ident]=data
        info=dict(state=data['state'],mode=p['mode'],origin=data['origin'],plan=ident,
            result=data["base"],inputs={})
        if 'sensitivity_only' in data:info['sensitivity_only']=data['sensitivity_only']
        for k,r in data["inputs"].items():
            t=p['tables'][k]
            loc={key:v for key,v in t.items() if key not in ('native','text')}
            info["inputs"][k]=dict(at=loc,version=r['version'],rows=[r['count'],r['total']],first=r['first'])
        if len(dumps(info).encode())>2900:
            for entry in info["inputs"].values():entry.pop("first",None)
        return dict(id=q["id"],status='partial',sha256=bindings[q['id']]['sha256'],
                    matches=[["reviewer comparison",info]],lead=data["state"]=='unverified')

    async def replay_calculations(self,fresh):
        tests=[]
        for q in getattr(self,"queried",[]):
            if 'proof' not in q:continue
            try:
                result=await self.calculate(q,fresh)
                if result.get("status") not in ("consistent_in_scope","review","unknown"):raise ValueError()
            except (KeyError,ValueError,TypeError,TimeoutError,OSError,taskbridge.TaskError):
                result=dict(status='unknown')
            tests.append(dict(kind='reviewer_recalculation',**result))
        return tests

    async def expanded(self,q):
        # One declared request may continue the controller's own cursor. No solver cursor,
        # extra model turn, discretionary tool call or broad retrieval passed to the reviewer.
        name=q["id"];term=q["find"]
        roots=[x for x in self.pool.values()if x['id'].startswith('S')] if name=="SALL" else [self.pool[name]]
        byid={x["id"]:x for x in roots}
        choices=[];skipped=[];cursor=None;rounds=0;visited=0;state="incomplete"
        if q['page'] or q.get("native"):
            choices=[(roots[0],q['page'],False,"")];state="selected";visited=1
        else:
            for step in range(9):
                res=await self.library(roots,term,cursor=cursor,review=True,advance=True)
                rounds+=1;visited=res['visited_until'];state=res['status'];cursor=res['next_cursor']
                for r in res["range"]:
                    if r.get('reason')=='source_changed':raise ValueError("source changed")
                    if r.get('reason'):skipped.append([r['id'],r['reason']])
                for hit in res["results"]:
                    x=hit["matches"][0]
                    choices.append((byid[hit["id"]],x["page"],x["end"]!=x["page"],x["snippet"]))
                if not cursor or len(choices)>=3:break
            if cursor:self.turns.pop(cursor,None)
        selected=choices[:2]
        if name.startswith("S") and choices and q.get("expand"):
            byid.update({k:v for k,v in self.pool.items() if k.startswith("S")})
            for rel in choices[0][0].get("related",[]):
                if rel not in byid or any(x[0]['id']==rel for x in selected):continue
                other=byid[rel]
                h=await self.library([other],term,review=True)
                if any(z.get("reason")=="source_changed" for z in h["range"]):raise ValueError("version drift")
                if h["results"]:
                    item=h["results"][0]["matches"][0]
                    selected.append((other,item['page'],item['end']!=item['page'],item['snippet']))
                else:selected.append((other,1,False,""))
                break
        if len(selected)<3 and len(choices)>2:selected.append(choices[2])
        details=[];hashes=[]
        for row,page,through,anchor in selected:
            d=await self.compute(dict(q,id=row["id"],page=page,through=through,anchor=anchor),[row])
            hashes.append([row['id'],row['sha256']])
            if d.get("state")=="selected" and d.get("first"):
                d["candidates_only"]=all(not isinstance(u,dict) or u.get("confidence") in ("unknown","lead") for u in d["first"])
            if d['state'] in ('context','selected') or anchor:
                if d["state"]=="context":
                    if len(selected)>1:d['lines']=d['lines'][:4]
                    if anchor:d["anchor"]=anchor[:210]
                details.append([row['id'],row['path'][-64:],row['sha256'],page,d])
            else:skipped.append([row['id'],d['state']])
        summary=dict(status=state,visited=visited,total=len(roots),remaining=len(roots)-visited,more=bool(cursor),
                     batches=rounds,limited=len(choices)>len(selected),gaps=len(skipped),reasons=skipped[:4])
        version=hashlib.sha256(dumps(hashes).encode()).hexdigest() if name=='SALL' else roots[0]['sha256']
        if not hasattr(self,"expanded_versions"):self.expanded_versions={}
        if self.expanded_versions.setdefault(dumps(q),version)!=version:raise ValueError("expanded source changed")
        return dict(id=name,status="partial",sha256=version,matches=[["scope",summary],*details],
                    lead=not details or all(x[-1].get("candidates_only") for x in details))
