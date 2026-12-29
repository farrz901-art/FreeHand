"""Pure, bounded survey of already fingerprinted files inside the task. No writes, expressions or imports from the project."""
def survey(root, targets, per_set, sources, offset=0, context=None):
    saved_hashes={h for n,h in targets}
    same=sum(h in saved_hashes for _,_,h in sources)
    sources=[r for r in sources if r[2] not in saved_hashes]
    kinds=(".csv",".tsv",".json",".xlsx",".docx",".zip",".md")
    catalog=[(i,PurePosixPath(k).name)for i,k,h in sources]
    def ext(k):return PurePosixPath(k).suffix.lower()
    refs=[(k,h)for i,k,h in sources if ext(k) in kinds]
    refs.sort(key=lambda x:({".csv":0,".tsv":0,".md":1,".xlsx":2,".json":3}.get(ext(x[0]),4),x[0]))
    refs=refs[:32]
    cw=Crosswalk(sources)
    context=context or {}
    book=DecisionBook(context)
    if same:cw.reasons["identical_source"]+=same
    issues=[];examples=[];seen=[];fields={};observations=[]
    counts=dict(checks=0,matched=0,disagreements=0,unknown=0,tables=0,skipped=0)
    def example(where,k,f,reason,before=None,after=None):
        counts[reason]+=1
        item=[str(x)[:70] for x in (where,k,f,reason,before,after)]
        bucket=observations if reason=='matched' else issues
        if len(bucket)<8:bucket.append(item)
    # Independent of a solver plan. Check self-consistency only. Never infer project authority.
    from fractions import Fraction
    native=dict(parallel=0,drivers=[],reference=0,arithmetic=0,links=0,unknown=0,suspect=0,examples=[],measured=[])
    def record(loc,kind,rule,a,b,ok):
        if ok is None:native['unknown']+=1;return
        native[kind]+=1
        if not ok:native["suspect"]+=1
        bucket=native["measured"] if ok else native["examples"]
        if len(bucket)<5:bucket.append([loc[:168],rule[:80],str(a)[:72],str(b)[:72]])
    def compare(loc,rule,a,b,op):
        try:
            x,y=Fraction(exact(a)),Fraction(exact(b))
            ok={"<=":x<=y,">=":x>=y,"<":x<y,">":x>y,"=":x==y}[op]
        except Exception:ok=None
        record(loc,"arithmetic",rule,a,b,ok)
    def headings(r):
        fields={re.sub(r"[^a-z0-9]+","_",str(k).strip().lower()).strip("_"):v for k,v in r.items()}
        if len(fields)!=len(r):return {}
        return fields
    def intrinsic(loc,rows):
        for i,row in enumerate(rows[:3000],1):
            if native['arithmetic']+native['links']+native['unknown']>=6500:
                counts['skipped']+=1;return
            if not isinstance(row,dict):continue
            r=headings(row)
            if not r:continue
            pos=loc+"#data"+str(i)
            for key in ('id','stage_id','circuit_id','req_id','item_id','zone_id','activity_id','type_mark'):
                if r.get(key):pos+=' '+str(r[key])[:40];break
            if any(r.get(k) for k in ('unless','exception','condition_if')):continue
            for key in r:
                for a,b in (("demand","capacity"),("required_head","skid_head_avail"),("design_current","corrected_ampacity"),
                            ("start","finish"),("required","available"),("occupied_from","occupied_to"),("shored_from","shored_to")):
                    if key==a or key.startswith(a+'_'):
                        bound=b+key[len(a):]
                        if bound in r and key!=bound:
                            if a=="design_current" and "sets" in r:
                                try:
                                    m=Fraction(exact(r["sets"]))
                                    require(m.denominator==1 and 0<m<=10000)
                                    x=Fraction(exact(r[key]));y=Fraction(exact(r[bound]))
                                    if m>1 and not per_set:
                                        # Demand exceeding the single value can still be legal in parallel.
                                        if y<x<=m*y:native["unknown"]+=1;continue
                                    if m>1:native["parallel"]+=1
                                    record(pos,"arithmetic",key+" <= "+bound+" x sets; confirm sharing",x,m*y,x<=m*y)
                                except Exception:native["unknown"]+=1
                                continue
                            compare(pos,key+" <= "+bound,r[key],r[bound],"<=")
            if {"document","clause"}<=r.keys() and {"requirement","value","items_bound","applies_to"}&r.keys():
                if any(r.get(x) for x in ('requirement','value','items_bound','applies_to')):
                    record(pos,"links","document and clause populated",r['document'],r['clause'],
                        all(v is not None and str(v).strip() for v in (r["document"],r["clause"])))
            if {"quantity","unit_price","extended_price"}<=r.keys():
                try:
                    v=Fraction(exact(r["quantity"]))*Fraction(exact(r["unit_price"]))
                    w=Fraction(exact(r["extended_price"]))
                    record(pos,"arithmetic","quantity x unit_price vs extended_price; confirm rounding",v,w,v==w)
                except Exception:native["unknown"]+=1
    # Map explicit full filename mentions to startup IDs. No claim about the cited content.
    names={}
    for loc,name in catalog:
        names.setdefault(name.casefold(),[]).append(loc)
    native.update(mentions=0,catalog_hits=0,citation_hints=[],unlocated=0)
    endings=r"(?:pdf|docx|xlsx|xls|doc|csv|dxf|dwg|xml|eml|png|ifc|txt|sec)"
    token=re.compile(r"(?i)(?<![\w.-])[\w-][\w.-]{3,96}\."+endings+r"\b")
    def text_checks(path,data):
        # Only explicit comparisons of two literals in the same unit. Formula text is not evaluated.
        expr=r"(?<![\w.,+\-])(-?\d+(?:\.\d+)?)\s*(%|kN|mm|ft|m|L/s|A|kW|kWh|MW|V|kV|psi|gpm|in|kg|MPa|kPa)\s*(<=|>=|≤|≥|<|>)\s*(-?\d+(?:\.\d+)?)\s*\2(?![\w/])"
        for n,r in enumerate(ET.fromstring(data).iterfind(".//{*}p"),1):
            if n>5000 or native['arithmetic']>=3000:counts['skipped']+=1;break
            line="".join(t.text or "" for t in r.iterfind(".//{*}t"))[:3000]
            folded=line.casefold()
            if native["mentions"]<500 and "." in folded and re.search(r"\."+endings+r"\b",folded):
                anchored=set()
                for name,ids in names.items():
                    if name not in folded or len(name)<5 or not re.search(r"(?<![\w.-])"+re.escape(name)+r"(?![\w-])",folded):continue
                    anchored.add(name);native["mentions"]+=1
                    native["catalog_hits"]+=int(len(ids)==1)
                    if len(native["citation_hints"])<4:
                        native["citation_hints"].append([path+"#p"+str(n),name[:96],ids[:3],"catalog only"])
                for match in token.finditer(folded):
                    ref=match.group()
                    if ref in names or any(n.endswith(ref) for n in anchored):continue
                    native["unlocated"]+=1
                    rootname=re.sub(r"\d+","#",ref)
                    alternatives=[id_ for name,ids in names.items() if re.sub(r"\d+","#",name)==rootname for id_ in ids]
                    if alternatives:
                        record(path+"#p"+str(n),"reference","edition or number differs; confirm applicable source",ref,alternatives[:3],False)
            for m in re.finditer(expr,line):
                a,u,op,b=m.groups()
                compare(path+"#p"+str(n),"confirm context "+m[0],a,b,{"≤":"<=","≥":">="}.get(op,op))
    def tables(path,raw,level=0):
        ext=path.lower().split('.')[-1]
        if ext=='zip' and level==0:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                left=6<<20
                for item in z.infolist()[:48]:
                    if not item.is_dir() and 0<item.file_size<=left and allowed(item.filename):
                        left-=item.file_size
                        try:
                            yield from tables(path+'!'+item.filename,part(raw,item.filename),level+1)
                        except Exception:counts['skipped']+=1
            return
        if ext=='xlsx':
            data=part(raw,"xl/workbook.xml")
            require(b"<!" not in data and b"\0" not in data)
            sheets=list(ET.fromstring(data).iterfind(".//{*}sheet"))
            # Treat registers near the end of a book as first-class evidence.
            sheets.sort(key=lambda item:not re.search(r"register|schedule|calc|summary|constraint|requirement",item.get("name",""),re.I))
            if len(sheets)>12:counts["skipped"]+=len(sheets)-12
            for s in sheets[:12]:
                label=s.get('name')
                try:
                    try:rows=sheet(raw,dict(sheet=label))
                    except Exception:rows=None
                    anchor=path+'!'+label
                    # Do not spend the row budget on cover matter. Scan the
                    # first eight physical rows once per small candidate sheet.
                    if (not rows or len(rows[0])==1) and len(raw)<=256000:
                        offset=[]
                        def matches(pos,labels):
                            cols=[cw.norm(t)for t in labels]
                            if any(t in ("code","line_item","circuit","tag","id") or t.endswith(("_id","_number","_code"))for t in cols):
                                offset.append(pos)
                                return True
                        probe=sheet(raw,dict(sheet=label),probe=matches)
                        if probe and offset:
                            rows=probe;anchor+="@header"+str(offset[0])
                    if rows is not None:yield anchor,rows
                    else:counts["skipped"]+=1
                except Exception:counts['skipped']+=1
            return
        if ext=='docx':
            data=part(raw,"word/document.xml")
            require(b"<!" not in data and b"\0" not in data)
            if path.split("!")[0] in delivered:text_checks(path,data)
            for i,t in enumerate(ET.fromstring(data).iterfind(".//{*}tbl")):
                if i>=6:break
                vals=[[''.join(n.text or '' for n in c.iterfind('.//{*}t'))for c in r.iterfind('{*}tc')] for r in t.iterfind('{*}tr')]
                if vals and len(set(vals[0]))==len(vals[0]) and all(len(r)==len(vals[0])for r in vals):
                    yield path+'!table'+str(i+1),[dict(zip(vals[0],v))for v in vals[1:]]
            return
        if ext in ('csv','tsv','json'):
            yield path,load_rows(dict(file=path,exact=True),{path:raw})
    delivered={k for k,h in targets}
    def load(name,h):
        b=read(root,name,8<<20)
        require(hashlib.sha256(b).hexdigest()==h)
        seen.append((name,h))
        return b
    def scan(pairs):
        out=[]
        for name,h in pairs:
            try:
                b=load(name,h)
                if name.lower().endswith(".md"):
                    cw.rates(cw.source_ids.get(name,"?"),b);continue
                for loc,rows in tables(name,b):
                    if name in delivered:intrinsic(loc,rows)
                    if name in cw.source_ids or name in delivered:
                        try:
                            book.table(loc if name in delivered else cw.source_ids.get(name,'?')+loc[len(name):],rows,name in delivered)
                            cw.add(loc,rows,name,name in delivered)
                        except Exception:cw.reasons["unmapped"]+=1
                    if not rows or len(rows)>3000 or len(out)>=24:counts['skipped']+=1;continue
                    if not all(isinstance(r,dict) and 'id' in r and len(r)<=128 for r in rows):continue
                    ix={row_id(r['id']):r for r in rows}
                    if len(ix)!=len(rows):
                        example(loc,"id","duplicate","unknown");continue
                    out.append((loc,ix,h))
                    counts['tables']+=1
            except Exception:
                counts['skipped']+=1
                cw.reasons["unavailable_or_changed"]+=1
        return out
    exports=scan(targets);issued=scan(refs)
    try:
        cw.compare()
        for dst,tab in cw.export:
            if cw.prices and {"quantity","unit_price","line_item","unit"}<=set(cw.keys[dst]):
                cw.prices_for(dst,tab)
        cw.names()
        cw.check_text(load)
    except Exception:cw.reasons["incomplete"]+=1
    for loc,scope,dh in issued:
        terms=set()
        for row in scope.values():
            terms.update(s for s in row if isinstance(s,str) and s.startswith(('min_','max_','required_')))
        if not terms:continue
        # Do not splice two deliverables or choose between competing tables.
        candidates=[(n,ix)for n,ix,h in exports if h!=dh and scope.keys()&ix.keys()
                    and any(s.partition('_')[2] in r for r in list(ix.values())[:32] for s in sorted(terms)[:32])]
        if len(candidates)!=1:
            example(loc,'scope','no unique export','unknown');continue
        name,idx=candidates[0]
        if len(examples)<5:examples.append([loc,name])
        for i,(k,r) in enumerate(scope.items(),1):
            where=loc+'#'+str(i)
            if counts['checks']+counts['unknown']>4000:counts["skipped"]+=1;break
            if any(r.get(x) not in (None,'') for x in ('from','to','exception','unless','condition','except')) or str(r.get("applies",True)).lower()!='true':
                example(where,k,'applicability','unknown');continue
            if len(native["drivers"])<3:
                unused=[]
                for col,v in r.items():
                    if col=="id" or col in terms:continue
                    try:exact(v)
                    except Exception:continue
                    unused.append(col[:40])
                envelope=[t for t in terms if re.search(r"(?i)(?:^|_)(?:peak|envelope|worst|governing)(?:_|$)",t)]
                if unused or envelope:
                    native["drivers"].append([where,k[:60],sorted(unused)[:4],sorted(envelope)[:4]])
            for s in sorted(terms)[:32]:
                op,_,field=s.partition('_')
                if s not in r or not field:continue
                item=idx.get(k,{})
                x=r[s];y=item.get(field)
                fields.setdefault(name,set()).add(field)
                if x in (None,'') or y in (None,'') or r.get("unit")!=item.get("unit"):
                    example(where,k,s,"unknown",x,y);continue
                try:
                    if op=='required':ok=typed(x)==typed(y)
                    else:ok=exact(y)>=exact(x) if op=='min' else exact(y)<=exact(x)
                except Exception:
                    example(where,k,s,'unknown',x,y);continue
                if field in item and op in ('min','max'):
                    cw.factor_basis(where,name,k,r,item,field)
                counts['checks']+=1
                example(where,k,s,'matched' if ok else 'disagreements',x,y)
    try:
        book.rules()
        if context.get('review'):
            import time
            until=time.monotonic()+1.9
            corpus=[]
            def peek(name,h,alias,export):
                if ext(name)not in (".txt",".docx",".pdf",".md",".eml",".sec",".xml",".csv"):return
                try:
                    raw=load(name,h)
                    for i,(loc,s) in enumerate(lines(name,raw)):
                        if i>800 or len(corpus)>=2900 or time.monotonic()>until:
                            book.count['partial']+=1;break
                        if s.strip():corpus.append((alias,loc,s[:720],export))
                except Exception:book.count['unavailable']+=1
            for name,h in targets:peek(name,h,name,True)
            lookup={i:(name,h) for i,name,h in sources}
            for alias in context.get('read',[])[:8]:
                if alias in lookup:
                    if time.monotonic()>until:
                        book.count['partial']+=1;break
                    peek(*lookup[alias],alias,False)
            book.prose(corpus)
    except Exception:book.count['partial']+=1
    require(all((n,h) in seen for n,h in targets))
    for name,h in seen:require(hashlib.sha256(read(root,name,8<<20)).hexdigest()==h)
    print(json.dumps(dict(**counts,decisions=book.finish(offset),links=cw.result(offset),native=native,pairs=examples,findings=issues,observed=observations[:2],
        fields={k:sorted(v)[:32] for k,v in list(fields.items())[:5]},basis=hashlib.sha256(typed(seen).encode()).hexdigest())))
