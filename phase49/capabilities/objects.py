"""Bounded native engineering records. Embedded by management.py into a task reader.
Requires evidence_task and proof. No active content or application access."""
import subprocess
def _pdf(blob,desc):
    page=int(desc.get("page",1));require(1<=page<=10000)
    if desc.get("annotations"):
        from pypdf import PdfReader
        pdf=PdfReader(io.BytesIO(blob));pg=pdf.pages[page-1]
        for n,ref in enumerate(pg.get('/Annots',[])):
            a=ref.get_object()
            yield dict(id=str(a.get('/NM')or n),kind='annotation',page=page,loc=f'p{page}:comment{n}',
                       text=str(a.get('/Contents',''))[:400],rect=[float(i) for i in a.get('/Rect',[])],units='PDF user space',confidence='lead')
        return
    def emit(text,loc,box):
        tags=[k for k,pattern in (('revision',r'\brev(?:ision)?\b|issued|addendum'),('legend',r'\blegend\b|\bsymbols?\b'),
          ('dimension',r'\d\s*(?:mm|ft|in|m)\b|[±Ø]|elev(?:ation)?|[\d.]+[′\x27]'),('table',r'schedule|table|quantity|qty|unit cost'))if re.search(pattern,text,re.I)]
        return dict(id=text,kind='line',loc=loc,text=text,page=page,xywh=box,tags=tags,confidence="native")
    if os.path.isfile('/usr/bin/pdftotext'):
        p=str(page)
        proc=subprocess.run(['/usr/bin/pdftotext','-q','-bbox-layout','-f',p,'-l',p,'-','-'],input=blob,stderr=subprocess.DEVNULL,stdout=subprocess.PIPE,timeout=5,env={'PATH':'/usr/bin:/bin'})
        require(not proc.returncode and len(proc.stdout)<=24<<20 and b'<!ENTITY' not in proc.stdout.upper())
        tree=ET.fromstring(proc.stdout)
        for pg in tree.iterfind('.//{*}page'):
            w,h=float(pg.get("width")),float(pg.get("height"))
            for i,line in enumerate(pg.iterfind('.//{*}line'),1):
                a,b,c,d=[float(line.get(k))for k in ('xMin','yMin','xMax','yMax')]
                words=[x.text or '' for x in line.iterfind('{*}word')]
                yield emit(' '.join(words),f'p{page}:line{i}',[a/w,b/h,(c-a)/w,(d-b)/h])
    else:
        import fitz
        with fitz.open(stream=blob,filetype='pdf')as f:
            pg=f[page-1];w,h=pg.rect.width,pg.rect.height
            n=0
            for block in pg.get_text('dict',flags=0)['blocks']:
                for ln in block.get('lines',[]):
                    n+=1;a,b,c,d=fitz.Rect(ln['bbox'])*pg.rotation_matrix
                    yield emit(''.join(t['text'] for t in ln['spans']),f'p{page}:line{n}',[a/w,b/h,(c-a)/w,(d-b)/h])

def _drawing(blob):
    """Group-code reader. Only model-space native coordinates, never implicit block expansion."""
    require(not blob.startswith(b'AutoCAD Binary'))
    stream=io.TextIOWrapper(io.BytesIO(blob),encoding='utf-8-sig',errors='replace')
    def groups():
        kind=None;data=collections.defaultdict(list)
        for code in stream:
            val=next(stream).strip();key=int(code.strip())
            if key==0:
                if kind:yield kind,data
                kind=val;data=collections.defaultdict(list)
            else:data[key].append(val)
        if kind:yield kind,data
    section='';parent=None
    for n,(k,d)in enumerate(groups()):
        def first(code,default=''):return d[code][0]if code in d else default
        if k=='SECTION':section=first(2)
        if k=='ENDSEC':section=''
        if section!='ENTITIES' or k in ('SECTION','SEQEND'):continue
        handle=first(5,str(n));label=first(2) if k in ('INSERT','ATTRIB') else first(1)
        rec=dict(id=handle,kind=k,layer=first(8,'0'),loc='handle:'+handle,block=first(2),text=''.join(d.get(3,[]))+first(1),
                 label=label,layout=first(410,'paper' if first(67)=='1'else'model'),confidence='native')
        if k=='INSERT':parent=handle
        elif k=='ATTRIB':rec.update(owner=parent,tag=first(2),value=first(1))
        else:parent=None
        if k=='DIMENSION':rec.update(measured=first(42),override=first(1),style=first(3))
        if 10 in d and 20 in d:
            rec['xyz']=[number(first(i,'0'))for i in (10,20,30)]
            if k=='LINE':rec['end']=[number(first(i,'0'))for i in (11,21,31)]
            if k=='LWPOLYLINE':
                rec.update(vertices=[[number(x),number(y)]for x,y in zip(d[10],d[20],strict=True)],closed=bool(int(first(70,'0'))&1),
                           curved=any(number(v)for v in d.get(42,[])))
        yield rec

def _bim(blob):
    try:
        import ifcopenshell,ifcopenshell.util.placement as placement,ifcopenshell.util.unit as unit
    except ImportError:
        for line in io.TextIOWrapper(io.BytesIO(blob),encoding='utf8',errors='replace'):
            m=re.match(r"^#(\d+)\s*=\s*(IFC\w+)\('([^']+)'",line)
            if m:yield dict(id=m[3],kind=m[2],loc='#'+m[1],text=line[:160],confidence='lead')
        return
    model=ifcopenshell.file.from_string(blob.decode("utf8"))
    scale=unit.calculate_unit_scale(model)
    system=collections.defaultdict(list);adj=collections.defaultdict(set);ports={}
    for link in model.by_type('IfcRelAssignsToGroup'):
        for e in link.RelatedObjects:system[e.id()].append(link.RelatingGroup.GlobalId)
    for link in model.by_type('IfcRelConnectsPortToElement'):ports[link.RelatingPort.id()]=link.RelatedElement
    if model.schema!='IFC2X3':
        for rel in model.by_type('IfcRelNests'):
            for port in rel.RelatedObjects:
                if port.is_a('IfcPort'):ports[port.id()]=rel.RelatingObject
    def connect(a,b):
        if a and b:adj[a.id()].add(b.GlobalId);adj[b.id()].add(a.GlobalId)
    for rel in model.by_type('IfcRelConnectsElements'):connect(rel.RelatingElement,rel.RelatedElement)
    for rel in model.by_type('IfcRelConnectsPorts'):connect(ports.get(rel.RelatingPort.id()),ports.get(rel.RelatedPort.id()))
    for e in model.by_type('IfcProduct'):
        loc=None
        if e.ObjectPlacement and e.ObjectPlacement.is_a('IfcLocalPlacement'):
            try:loc=[float(v)*scale for v in placement.get_local_placement(e.ObjectPlacement)[:3,3]]
            except Exception:pass
        yield dict(id=e.GlobalId,loc='#'+str(e.id()),kind=e.is_a(),name=e.Name,type=e.ObjectType,xyz_m=loc,systems=system[e.id()],
                   connected=sorted(adj[e.id()]),representation=e.Representation is not None,confidence='native')

def _cells(blob):
    book=part(blob,'xl/workbook.xml');require(b'<!' not in book)
    rel=part(blob,'xl/_rels/workbook.xml.rels');require(b'<!' not in rel)
    paths={v.get('Id'):posixpath.basename(v.get('Target'))for v in ET.fromstring(rel)}
    titles={paths[next(k for f,k in s.attrib.items()if f.endswith('}id'))]:s.get('name') for s in ET.fromstring(book).iterfind('.//{*}sheet')}
    for loc,text in lines('file.xlsx',blob):
        partname,cell=loc.split('!',1)
        yield dict(id=loc,loc=titles.get(partname,partname)+'!'+cell,text=text,kind='cell',confidence='lead',
            reference=re.findall(r"(?:'[^']+'!|[A-Za-z0-9_]+!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?",text)[:10])

def native_records(name,blob,desc):
    ext=PurePosixPath(name).suffix.lower()
    if ext=='.pdf':return _pdf(blob,desc)
    if ext=='.dxf':return _drawing(blob)
    if ext=='.ifc':return _bim(blob)
    if ext=='.xlsx':return _cells(blob)
    raise ValueError("Choose sources --ocr for scans or use table mapping")

def native_match(rows,desc):
    for row in rows:
        if 'handles' in desc and row.get('id') not in desc['handles']:continue
        if any(row.get(k)!=v for k,v in desc.get("where",{}).items()):continue
        if desc.get("find") and not any(desc["find"].casefold() in str(v).casefold() for v in row.values()):continue
        if 'region' in desc:
            x,y,w,h=map(number,desc["region"]);a,b,c,d=row['xywh']
            if not (x<=a+c/2<x+w and y<=b+d/2<y+h):continue
        yield row

def view_records(root,desc):
    name=desc["file"];raw=read(root,name);blob=raw
    for name in desc.get('members',[]):blob=part(blob,name)
    rows=native_match(native_records(name,blob,desc),desc)
    start=desc.get("offset",0);output=[];cursor=None;used=0
    for i,row in enumerate(rows):
        if i<start:continue
        size=len(json.dumps(row).encode())
        if size>6500:
            row={k:v for k,v in row.items()if len(str(v))<360}
            row.update(incomplete=True,confidence="lead")
            size=len(json.dumps(row).encode())
        if used+size>7200 or len(output)>=20:cursor=i;break
        used+=size;output.append(row)
    return dict(rows=output,next=cursor,file=desc["file"],version=hashlib.sha256(raw).hexdigest(),
        member_sha=hashlib.sha256(blob).hexdigest(),state="partial" if output else "unknown",
        scope="Native candidates only. PDF normalized xywh. Block internals, implicit contacts, OCR, formula correctness, and unselected pages are not attested.")

def check_records(plan,tables):
    """C is populated by comparisons performed here. Never trust a checklist of supposedly checked IDs."""
    alias=plan.get('aliases',{})
    fields=plan["fields"];require(type(fields)==list and fields and len(set(fields))==len(fields))
    for k in fields:require(isinstance(k,str)and k!='id')
    require(not set(alias.values())&set(alias))
    errors=[];unknown=[];observed=[];checked=set();deferred=set()
    def hit(code,k,source,target,detail='',uncertain=False):
        def loc(x):
            if x is None:return None
            return dict(at=x.get('loc'),page=x.get('page'),box=x.get('xywh'))
        item=dict(issue=code,id=k,source=loc(source),output=loc(target),field=detail)
        (unknown if uncertain else errors).append(item)
    def population(label):
        out={}
        for n,r in enumerate(tables[label]):
            ident=row_id(r["id"]);k=ident if label=='source'else row_id(alias.get(ident,ident))
            r.setdefault('loc',label+' row '+str(n+1))
            if k in out:
                hit("duplicate",k,out[k],r,uncertain=(r.get("confidence")=="lead"));deferred.add(k)
            else:out[k]=r
        return out
    a=population('source');b=population('export')
    exclusions=plan.get('exclude',{})
    for k in exclusions:
        require(k in a and isinstance(exclusions[k],str)and len(exclusions[k].strip())>=8)
    scope=set(map(row_id,plan['inspect'])) if 'inspect' in plan else set(a)|set(b)
    reg=population("register") if "register" in tables else None
    for k in sorted(set(a)|set(b)):
        x=a.get(k);y=b.get(k)
        if k in exclusions:
            if y:hit('excluded_present',k,x,y,uncertain=True)
            continue
        if k in deferred:continue
        weak=any(r and r.get('confidence') in ('lead','unknown') for r in (x,y))
        if not x or not y:
            hit("extra" if y else "missing",k,x,y,uncertain=weak);continue
        if k not in scope:continue
        complete=True
        if reg is not None:
            if k not in reg:hit('missing_register',k,x,y)
            else:
                for field in plan.get('register_fields',[]):
                    if x.get(field) in (None,"") or reg[k].get(field) in (None,""):
                        hit("unknown_register",k,x,reg[k],field,True);complete=False
                    elif typed(x[field])!=typed(reg[k][field]):
                        hit("register_mismatch",k,x,reg[k],field,weak)
        for fld in fields:
            lhs=x.get(fld);rhs=y.get(fld)
            if lhs is None or rhs is None or lhs=='' or rhs=='':
                hit('unknown',k,x,y,fld,True);complete=False;continue
            if type(lhs) in (float,int) and type(rhs)in(float,int):
                same=difference(lhs,rhs)<=precision(plan,fld)
            else:same=typed(lhs)==typed(rhs)
            observed.append((k,fld,same))
            if not same:hit("mismatch",k,x,y,fld,weak)
        if complete and not weak:checked.add(k)
        elif weak:hit("lead",k,x,y,uncertain=True)
    missed=sorted(set(b)-checked)
    if missed:hit("unchecked",missed[0],a.get(missed[0]),b[missed[0]],uncertain=True)
    if not observed:hit("no_checks","",None,None,uncertain=True)
    return dict(mode="objects",checks=len(observed),conflicts=len(errors),unknown=len(unknown),counts=dict(A=len(a),B=len(b),C=len(checked)),
        examples=errors[:8],unconfirmed=unknown[:6],unchecked=missed[:24],
        trace=hashlib.sha256(typed(sorted(observed)).encode()).hexdigest(),checked=sorted(checked)[:24],excluded=list(exclusions)[:12],
        limitation="Executed field comparisons only. An ID list, narrative, script success, or unchanged dependency does not establish coverage.")


def crossing_records(obstacles,routes,plan):
    """Measure point crossings in a common plan view. No inference of clearance in Z."""
    def segments(r):
        if r.get('kind')=='LINE':return [(r['xyz'][:2],r['end'][:2])]
        if r.get('kind')=='LWPOLYLINE' and not r.get('curved'):
            nodes=r['vertices']
            return list(zip(nodes,nodes[1:]+nodes[:int(r['closed'])]))
        raise ValueError("only straight spans in one frame")
    def minus(a,b):return a[0]-b[0],a[1]-b[1]
    def cross(a,b):return a[0]*b[1]-a[1]*b[0]
    edges=[s for r in routes for s in segments(r)]
    require(edges and len(edges)*len(obstacles)<=1000000)
    out=[]
    for asset in obstacles:
        hits=set()
        for a,b in segments(asset):
            u=minus(b,a);require(math.hypot(*u)>0)
            for c,d in edges:
                v=minus(d,c);require(math.hypot(*v)>0)
                den=cross(u,v);t=minus(c,a)
                if abs(den)<1e-12:
                    if abs(cross(t,u))<1e-10:
                        axis=max([0,1],key=lambda i:abs(u[i]))
                        low,high=sorted([(p[axis]-a[axis])/u[axis] for p in (c,d)])
                        require(low>1 or high<0)
                    continue
                j=cross(t,v)/den;k=cross(t,u)/den
                if 0<=j<=1 and 0<=k<=1:hits.add(tuple(round(a[n]+j*u[n],8)for n in (0,1)))
        for i,(x,y)in enumerate(sorted(hits)):
            out.append(dict(id=asset['id']+'@'+str(i+1),layer=asset.get('layer'),loc=asset.get('loc'),x=x,y=y))
    return out
