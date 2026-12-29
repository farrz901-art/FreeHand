"""Append to evidence_task inside a single task. Local compressed page and token index.
The controller holds cache digests. A session cache is never a source of authority."""
import time,unicodedata,subprocess,zlib,tempfile,collections
VERSION="pg4"
def fold(s):
    return ' '.join(unicodedata.normalize('NFKC',s.replace('\u00ad','')).casefold().split())

def _proc(binary,args,b,seconds):
    p=subprocess.run(['/usr/bin/'+binary,*args],input=b,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        timeout=max(.1,seconds),env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
    if p.returncode or len(p.stdout)>32<<20:raise ValueError("extract")
    return p.stdout.decode("utf8","replace")

def _pdfpages(b,start,until,limit):
    end=lambda:min(6,until-time.monotonic())
    try:
        import contextlib,io as _stream
        with contextlib.redirect_stdout(_stream.StringIO()):
            try:import pymupdf as fitz
            except ImportError:import fitz
    except ImportError:fitz=None
    if os.path.isfile("/usr/bin/pdftotext") and os.path.isfile("/usr/bin/pdfinfo"):
        total=int(re.search(r"(?m)^Pages:\s+(\d+)",_proc("pdfinfo",["-"],b,end()))[1])
        count=min(limit,total-start)
        while count>0:
            try:
                raw=_proc("pdftotext",["-q","-enc","UTF-8","-f",str(start+1),"-l",str(start+count),"-","-"],b,end())
                pages=raw.split("\f")
                if pages[-1]=="":pages.pop()
                if len(pages)!=count:raise ValueError("page_count")
                return total,pages
            except (ValueError,subprocess.TimeoutExpired):
                if count==1 or end()<.4:raise
                count=max(1,count//3)
        return total,[]
    if fitz:
        doc=fitz.open(stream=b,filetype="pdf");total=len(doc)
        extract=lambda i:doc[i].get_text()
    else:
        from pypdf import PdfReader
        doc=PdfReader(io.BytesIO(b));total=len(doc.pages)
        extract=lambda i:doc.pages[i].extract_text()
    pages=[]
    for i in range(start,min(start+limit,total)):
        if end()<=.2:break
        pages.append(extract(i) or "")
    return total,pages

def _add(ix,body):
    n=len(ix["p"])
    if len(body)>1000000 or ix["chars"]+len(body)>16000000:raise ValueError("character_budget")
    ix["chars"]+=len(body)
    # Keep original snippets with a normalized literal view. Only full tokens act as accelerators.
    flattened=" ".join(body.split())
    norm=fold(flattened)
    head=' '.join(s.strip() for s in body.splitlines() if s.strip())[:140]
    ix["p"].append([flattened,norm,head])
    if len(norm)<35:ix["low"].append(n+1)
    if not norm:ix["blank"].append(n+1)
    if ix["inv"] is not None:
        for token in set(re.findall(r'\w{2,40}',norm)):
            ix["inv"].setdefault(token,[]).append(n)
        if len(ix["inv"])>90000:ix["inv"]=None

def _cache(session,key):
    if not re.fullmatch('[0-9a-f]{32}',session) or not re.fullmatch('[0-9a-f]{64}',key):raise ValueError()
    return '/tmp/fh-'+session+'-'+key
def _restore(path,prior):
    if not prior:return
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb')as f:
            st=os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>32<<20:return
            raw=f.read((32<<20)+1)
        if hashlib.sha256(raw).hexdigest()!=prior:return
        dec=zlib.decompressobj();doc=dec.decompress(raw,80<<20)
        if dec.eof and not dec.unused_data:return json.loads(doc)
    except (OSError,ValueError,zlib.error):return
def _store(path,ix):
    tmp=None
    try:
        raw=json.dumps(ix,ensure_ascii=False,separators=(',',':')).encode()
        if len(raw)>78<<20:return
        raw=zlib.compress(raw,2)
        if len(raw)>32<<20:return
        with tempfile.NamedTemporaryFile(dir='/tmp',delete=False)as f:
            tmp=f.name;f.write(raw)
        os.replace(tmp,path);tmp=None
        return hashlib.sha256(raw).hexdigest(),len(raw)
    except OSError:return
    finally:
        if tmp:
            try:os.unlink(tmp)
            except OSError:pass

def search_doc(root,row,term,session,prior=None,offset=0,seconds=7,limit=10,chunk=256,persist=True):
    """One offset enumerates hits in a deterministic page-priority order. Never reuse a changed source."""
    until=time.monotonic()+seconds
    path=row["path"];ext=PurePosixPath(path).suffix.lower()
    key=hashlib.sha256((VERSION+ext+row['sha256']).encode()).hexdigest()
    location=_cache(session,key);q=fold(term)
    a=dict(id=row["id"],version=row['sha256'],key=key,hits=[],state="incomplete",parsed=0,total=None,
           low=[],blank=[],cache_hit=False,more=False)
    if not 0<len(q)<=160 or offset<0:raise ValueError("literal")
    try:
        b=read(root,path)
        if hashlib.sha256(b).hexdigest()!=row["sha256"]:return dict(a,reason="source_changed")
        ix=_restore(location,prior)
        if ix is not None and ix['key']==key:
            a.update(cache_hit=True,token=prior,stored=os.stat(location,follow_symlinks=False).st_size)
        else:ix=dict(key=key,p=[],inv={},chars=0,blank=[],low=[],total=None)
        start=len(ix["p"])
        if ix['total'] is None or start<ix["total"]:
            if ext=='.pdf':
                while time.monotonic()<until-.15 and len(ix["p"])-start<chunk:
                    n=len(ix['p'])
                    ix["total"],pages=_pdfpages(b,n,until,min(chunk-n+start,128))
                    for body in pages:_add(ix,body)
                    if not pages or len(ix["p"])==ix["total"]:break
            else:
                # Same bounded extractor as the original reader. No absence claim for derived text.
                parts=[];length=0
                for loc,txt in lines(path,b):
                    if txt.strip():parts.append(str(loc)+' '+txt)
                    length+=len(txt)+len(str(loc))+2
                    if length>=960000 or time.monotonic()>until:break
                _add(ix,"\n".join(parts));ix['total']=1
            if persist and len(ix['p'])!=start:
                token=_store(location,ix)
                if token:a.update(token=token[0],stored=token[1])
                else:a.update(token=None,warning="cache_unavailable")
        del b
        pages=ix['p'];n=len(pages)
        a.update(parsed=n,total=ix["total"],low=ix["low"],blank=ix["blank"],pdf=ext=='.pdf')
        done=n>0 and n==ix['total']
        # Reorder only once full. Never paginate in a shifting order during indexing.
        if not done:
            a.update(reason="building",more=True)
            if persist and a.get('token'):return a
        def rank(i):
            head=fold(pages[i][2])
            return (0 if q in head else 1 if re.search(r'\b(rev(?:ision)?|amendment|contents|addendum|index)\b',head)else 2,i)
        internal=re.findall(r'(?<!\w)\w{2,40}(?!\w)',q)
        postings=None
        for tok in internal[1:-1] if ix['inv'] is not None else []:
            where=set(ix['inv'].get(tok,[]))
            if postings is None or len(where)<len(postings):postings=where
        count=0
        for i in sorted(range(n),key=rank):
            s=pages[i][1]
            if not s:continue
            candidates=[]
            if postings is None or i in postings:
                pos=s.find(q)
                if pos>=0:candidates.append((pos,i,s))
            if i+1<n and pages[i+1][1]:
                tail=s[-(len(q)+90):]
                pair=tail+' '+pages[i+1][1][:len(q)+140]
                k=pair.find(q,max(0,len(tail)-len(q)+1))
                if 0<=k<len(tail) and k+len(q)>len(tail)+1:candidates.append((k,i+1,pair))
            for k,j,s2 in candidates:
                if len(a["hits"])>=limit:
                    a.update(more=True,next=offset+len(a["hits"]))
                    break
                count+=1
                if count<=offset:continue
                part=s2[max(0,k-78):k+len(q)+110]
                # Prefer original spelling if literal normalization is length-preserving.
                orig=pages[i][0]+(" "+pages[j][0] if i!=j else "")
                pos=fold(orig).find(part)
                exact=pos>=0 and fold(orig[pos:pos+len(part)])==part
                a["hits"].append(dict(page=i+1,end=j+1,heading=pages[i][2][:90],
                    snippet=orig[pos:pos+len(part)] if exact else part,normalized=not exact,
                    location="page" if ext=='.pdf' else "derived excerpt"))
            if a.get("next"):break
        a.update(state="searched_text" if done and ext=='.pdf' and not ix["blank"] else "incomplete")
        if not done:a.update(reason="building")
        elif ext!='.pdf':a.update(reason="bounded_extract")
        elif ix['blank']:a.update(reason="empty_pages")
        return a
    except Exception as err:
        reason=str(err) if str(err) in ("character_budget","binary","page_count") else type(err).__name__
        return dict(a,reason=reason,more=False)

def run_search(root,session,query,items,seconds,limit=10):
    stop=time.monotonic()+seconds
    out=[];shared={}
    for row in items:
        if time.monotonic()>stop-.25:break
        k=(row['sha256'],PurePosixPath(row['path']).suffix.lower())
        result=search_doc(root,row,query,session,shared.get(k,row.get('prior')),row.get('offset',0),max(.1,stop-time.monotonic()),limit)
        if result.get('token'):shared[k]=result["token"]
        out.append(result)
        limit-=len(result['hits'])
        if result['more'] or limit<=0:break
    return out
if __name__=="__main__":
    print(json.dumps(run_search(*json.loads(sys.argv[1])),ensure_ascii=False,separators=(',',':')))
