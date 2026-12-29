"""Bounded comparisons of supplied evidence. No rules selected by task identity.
Runs in the task with evidence_task.py. No evaluation of project code or formulas.
"""
import csv,math,posixpath,collections,itertools
from datetime import date
from decimal import Decimal,localcontext

def exact(x):
    require(type(x) in (str,int,float) and len(str(x))<=120)
    a=Decimal(str(x));require(a.is_finite() and abs(a.adjusted())<=300)
    return a

def difference(a,b):
    with localcontext() as ctx:
        ctx.prec=750
        return abs(exact(a)-exact(b))

def precision(p,label):
    # Comparison resolution never relaxes a physical inequality. Disallow
    # legacy, dimensionless tolerances on position/force/moment or geometry.
    rule=p.get("precision",{}).get(label)
    if rule is not None:
        require(set(rule)=={"value","unit","basis"} and all(type(rule[k])==str and rule[k].strip() for k in ("unit","basis")))
        res=exact(rule["value"])
    else:
        eligible=(p["mode"] in ("cases","windows") or
                  (p["mode"] in ("objects","requirements") and len(p.get("fields",[]))==1))
        res=exact(p.get("abs_tol",0) if eligible else 0)
    require(res>=0)
    return res

def require(ok):
    if not ok:raise ValueError("incomplete or unsupported inputs")

def unique(items):
    d=dict(items);require(len(d)==len(items));return d

def number(x):
    require(type(x) in (str,int,float))
    y=float(x);require(math.isfinite(y));return y

def row_id(x):
    require(type(x) in (str,int) and str(x).strip());return str(x)

def proof_files(root,name):
    data={}
    def load(p):
        require(allowed(p) and PurePosixPath(p).name.lower() not in {"auth.json","credentials.json","config.json","transcript.json"})
        if p not in data:data[p]=read(root,p)
        require(sum(map(len,data.values()))<=64<<20)
    load(name)
    obj=json.loads(data[name],object_pairs_hook=unique)
    defs=obj["tables"]
    require({"source","export"}<=defs.keys() and len(defs)<=12)
    for kind,desc in defs.items():
        load(desc["file"])
        if "also" in desc:
            require(kind=="source" and type(desc["also"])==list and len(desc["also"])<=24)
            for name in desc["also"]:load(name)
    return obj,data

def part(blob,path):
    require(allowed(path))
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        require(z.namelist().count(path)==1 and z.getinfo(path).file_size<=12<<20)
        return z.read(path)

def sheet(blob,desc,probe=None):
    def xml(k):
        raw=part(blob,k);require(b"<!" not in raw and b"\0" not in raw)
        return ET.fromstring(raw)
    rels={r.get("Id"):r.get("Target") for r in xml("xl/_rels/workbook.xml.rels")}
    keys=[next(v for k,v in e.attrib.items() if k.endswith("}id")) for e in xml("xl/workbook.xml").iterfind(".//{*}sheet") if e.get("name")==desc["sheet"]]
    require(len(keys)==1)
    path=posixpath.normpath(posixpath.join("xl",rels[keys[0]])).lstrip("/")
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        shared=["".join(r.itertext()) for r in xml("xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in z.namelist() else []
    header=None;out=[];target=int(desc.get("header",1))
    for n,r in enumerate(xml(path).iterfind(".//{*}row"),1):
        pos=int(r.get("r",n))
        if pos<target:continue
        cells={}
        for c in r.iterfind("{*}c"):
            col=re.fullmatch(r"([A-Z]+)[0-9]+",c.get("r",""))[1]
            require(col not in cells)
            # Neither formulas nor their cached values are independent observations.
            if c.find("{*}f") is not None or c.get("t")=="e":v=None
            else:
                v=c.findtext("{*}v","")
                if c.get("t")=="s":
                    require(0<=int(v)<len(shared));v=shared[int(v)]
                if c.get("t")=="inlineStr":v="".join(c.itertext())
                if c.get("t")=="b":v=v=="1"
            cells[col]=v
        if probe is not None and header is None:
            if pos>8:break
            labels=[v for v in cells.values() if v]
            if len(labels)<3 or not probe(pos,labels):continue
            target=pos
        if pos==target:
            header={c:v for c,v in cells.items() if v}
            require(header and len(set(header.values()))==len(header))
        elif any(v!="" for v in cells.values()):
            require(header)
            out.append({v:cells.get(c) for c,v in header.items()})
    return out

units={"m":("L",1),"mm":("L",.001),"ft":("L",.3048),"kN":("F",1000),"N":("F",1),
        "L/s":("Q",.001),"m3/s":("Q",1),"kW":("P",1000),"W":("P",1),"s":("T",1),"h":("T",3600)}

def load_rows(desc,files,issued=False,windows=False):
    name=desc["file"];blob=files[name]
    for name in desc.get("members",[]):
        blob=part(blob,name)
    ext=PurePosixPath(name).suffix.lower()
    if desc.get("native"):
        rows=list(native_match(native_records(name,blob,desc),desc))
    elif ext==".xml" and desc.get("element"):
        require(b"<!" not in blob and b"\0" not in blob and len(blob)<=12<<20)
        require(re.fullmatch("[A-Za-z_][A-Za-z0-9_.-]*",desc["element"]))
        rows=[]
        for item in ET.fromstring(blob).iter():
            if item.tag.split("}")[-1]!=desc["element"]:continue
            fields=dict(item.attrib)
            for x in item:
                key=x.tag.split("}")[-1]
                if len(x) or key in fields:continue
                fields[key]=x.text
            rows.append(fields)
    elif desc.get("text"):
        rows=[{"id":loc,"text":line} for loc,line in lines(name,blob,desc.get("page",0)) if line.strip()]
    elif ext==".docx" and "table" in desc:
        raw=part(blob,"word/document.xml")
        require(len(raw)<4<<20 and b"<!" not in raw and b"\0" not in raw)
        idx=desc["table"];require(type(idx)==int and 1<=idx<=100)
        tbl=list(ET.fromstring(raw).iterfind(".//{*}tbl"))[idx-1]
        require(not any(x.tag.rsplit("}",1)[-1] in ("tbl","del","ins","vMerge","gridSpan","fldChar")
                        for x in tbl.iter() if x!=tbl))
        data=[["".join(n.text or "" for n in c.iterfind(".//{*}t")) for c in r.iterfind("{*}tc")]
              for r in tbl.iterfind("{*}tr")]
        require(data and all(data[0]) and len(set(data[0]))==len(data[0]) and all(len(r)==len(data[0]) for r in data))
        rows=[dict(zip(data[0],r)) for r in data[1:]]
    elif ext==".json":
        rows=json.loads(blob,object_pairs_hook=unique,parse_float=str) if windows or desc.get("exact") else json.loads(blob,object_pairs_hook=unique)
        for k in desc.get("path",[]):rows=rows[k]
    elif ext in (".csv",".tsv"):
        it=csv.DictReader(io.StringIO(blob.decode("utf-8-sig")),delimiter="," if ext==".csv" else "\t",strict=True)
        require(it.fieldnames and len(it.fieldnames)==len(set(it.fieldnames)))
        rows=list(it)
    elif ext==".xlsx":rows=sheet(blob,desc)
    else:raise ValueError()
    require(type(rows)==list and 0<len(rows)<=100000 and all(type(v)==dict and None not in v for v in rows))
    if issued and ext in (".csv",".tsv",".json",".xlsx",".xml") and not desc.get("native"):
        for n,row in enumerate(rows,1):
            if "locator" not in row and "loc" not in row:row["locator"]="selected data row "+str(n)
    cols=desc.get("columns")
    identity=desc.get("identity")
    if identity is not None:
        require(type(identity)==list and 0<len(identity)<=12 and len(set(identity))==len(identity))
        require(not cols or "id" not in cols)
        # Use structural encoding. A separator in a part number must not merge unrelated rows.
        labels=[typed([row_id(row[k]) for k in identity]) for row in rows]
    if cols:
        require(len(set(cols.values()))==len(cols) and all(k in r for k in cols.values() for r in rows))
        for k in ("applies","exclusion","from","to","mandatory","locator","revision","register_required","alternates","outages","pool","resource","case"):
            if any(k in row for row in rows) and k in cols and cols[k]!=k:
                require(not any(k in r and r[k]!=r[cols[k]] for r in rows))
        rows=[{**{k:row[k] for k in ("applies","exclusion","from","to","mandatory","locator","revision","register_required","alternates","outages","pool","resource","case") if k in row},
               **({k:row[k] for k in ("loc","xywh","page","confidence") if k in row} if desc.get("native") else {}),
               **{field:row.get(key) for field,key in cols.items()}} for row in rows]
    if identity is not None:
        rows=[dict(row,id=label) for row,label in zip(rows,labels)]
    # windows applies unit and scale factors at the comparison site, including
    # recurring conversions such as seconds to hours. Keep evidence serializable.
    if windows:
        for field in set(desc.get("units",{}))|set(desc.get("scale",{})):
            require(field in {"start","end","rate","volume"} and all(field in row for row in rows))
        return rows
    for field,(a,b) in desc.get("units",{}).items():
        require(field not in desc.get("scale",{}) and units[a][0]==units[b][0])
        for row in rows:row[field]=number(row[field])*units[a][1]/units[b][1]
    for field,k in desc.get("scale",{}).items():
        require(number(k)!=0)
        for row in rows:row[field]=number(row[field])*number(k)
    return rows

def typed(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True)

class Probe:
    def __init__(self,plan,tables):
        self.t=tables;self.p=plan;self.conflicts=0;self.unknown=0;self.tested=0
        self.examples=[];self.gaps=[];self.worst={}
        self.tol=number(plan.get("abs_tol",0));require(self.tol>=0)
    def test(self,ok,where,why,detail=None):
        self.tested+=1
        if ok is None:
            self.unknown+=1
            if len(self.gaps)<4:self.gaps.append([str(where)[:96],why])
        elif not ok:
            self.conflicts+=1
            if len(self.examples)<7:self.examples.append([str(where)[:96],why,str(detail)[:96] if detail!=None else ""])
    def compare(self,where,why,a,b):
        if a is None or b is None:
            self.test(None,where,why);return
        err=difference(a,b)
        if why not in self.worst or self.worst[why][0]<err:self.worst[why]=[float(err),str(where)[:70]]
        self.test(err<=precision(self.p,why),where,why,dict(left=str(a)[:24],right=str(b)[:24],delta=str(err)[:16]))
    def index(self,key):
        out={};alias=self.p.get("aliases",{}) if key not in ("source","authority","mandatory") else {}
        for row in self.t[key]:
            v=row_id(row["id"]);v=row_id(alias.get(v,v))
            if v in out:self.test(False,v,key+" duplicate")
            out[v]=row
        return out
    def compare_sets(self,left,right,label):
        for k in sorted(left-right):self.test(False,k,label+" missing")
        for k in sorted(right-left):self.test(False,k,label+" extra")
        self.test(left==right,label,"population difference")
    def applicability(self,k,x):
        if "from" in x or "to" in x:
            try:
                a,b,d=(date.fromisoformat(t) for t in (x["from"],x["to"],self.p["as_of"]))
                require(a<=b)
                if not a<=d<=b:return False
            except (KeyError,ValueError,TypeError):return None
        flag=x.get("applies",True)
        if type(flag)==str and flag.strip().lower() in ("true","false"):flag=flag.strip().lower()=="true"
        if type(flag)!=bool or (not flag and not str(x.get("exclusion") or "").strip()):return None
        return flag

    def scope(self,active,unclear,implemented):
        # Third reading of the issued population. A candidate hit or missing
        # locator is not a decision. No extra rights over the source directory.
        info=self.population=dict(status="not_supplied",complete="unknown")
        if "authority" not in self.t:
            if self.p.get("authority_fields"):self.test(None,"authority","no independent reference")
            return
        indexed=self.index("authority")
        register=self.index("register") if "register" in self.t else {}
        required=set();expired=set();pending=set()
        for key,row in indexed.items():
            applies=self.applicability(key,row)
            loc=row.get("locator") or row.get("loc")
            if applies is None or not str(loc or "").strip() or row.get("confidence") in ("lead","unknown"):
                pending.add(key);self.test(None,key,"unresolved authority, locator or date");continue
            if not applies:
                expired.add(key)
                if key in active:self.test(None,key,"scope or edition disagreement")
                continue
            required.add(key)
            ident=key+" @ "+str(loc)
            if key in unclear:self.test(None,ident,"unconfirmed applicability");continue
            self.test(key in active,ident,"not in working set")
            self.test(key in implemented,ident,"not implemented")
            must=str(row.get("register_required","false")).strip().lower()
            if must not in ("true","false"):
                self.test(None,ident,"register applicability")
            if must=="true" or self.p.get("register_fields"):
                self.test(key in register if "register" in self.t else None,ident,"required registration")
            for field in self.p.get("authority_fields",[]):
                for role,table in (("basis",active),("delivery",implemented)):
                    if key not in table:continue
                    x=row.get(field);y=table[key].get(field)
                    self.test(None if x in (None,"") or y in (None,"") else typed(x)==typed(y),ident,role+" "+field)
        extra=set(active)-required-pending-expired
        if extra:self.test(None,sorted(extra)[0],"outside reference population")
        info.update(status="selected_rows",required=len(required),excluded=len(expired),uncertain=len(pending),
                    outside=len(extra),registered=len(required & register.keys()),implemented=len(required & implemented.keys()))
    def relations(self):
        """Evaluate only bounded numeric operators and equality on keyed rows. No executable expressions."""
        from fractions import Fraction
        from operator import add,sub,mul,truediv,le,ge,eq,lt,gt
        ops={'add':add,'sub':sub,'mul':mul,'div':truediv,'min':min,'max':max}
        cmp={'le':le,'ge':ge,'eq':eq,'lt':lt,'gt':gt}
        tests=self.p['tests']
        require(type(tests)==list and 0<len(tests)<=24)
        require(set(self.t)<=set(("source","export","summary","register","baseline")))
        idx={r:self.index(r) for r in self.t}
        require(sum(map(len,idx.values()))<=12000)
        scope={};budget=120000
        def val(t,k,depth=0):
            nonlocal budget
            budget-=1
            require(depth<8 and budget>=0)
            if type(t)==list:
                if len(t)==2 and t[0]=='round_half_up':
                    val0=val(t[1],k,depth+1)
                    return Fraction((1 if val0>=0 else -1)*int(abs(val0)+Fraction(1,2)))
                if len(t)==2 and t[0]=='abs':return abs(val(t[1],k,depth+1))
                if len(t)==3 and t[0] in ('sum','largest','smallest'):
                    op,role,field=t
                    values=[val(role+'.'+field,key,depth+1) for key in idx[role]]
                    return {'sum':sum,'largest':max,'smallest':min}[op](values)
                require(len(t)==3 and t[0] in ops)
                q=ops[t[0]](val(t[1],k,depth+1),val(t[2],k,depth+1))
                require(type(q)==Fraction and abs(q)<=10**400)
                return q
            if type(t)==str and t.split('.')[0] in idx:
                r,f=t.split('.',1)
                x=idx[r][k][f]
                require(x is not None and str(x).strip())
                scope.setdefault(r,set()).add((k,f))
                return Fraction(exact(x))
            return Fraction(exact(t))
        active={}
        for k,row in idx["source"].items():
            applies=self.applicability(k,row)
            if applies is None:self.test(None,k,"ambiguous applicability")
            if applies:active[k]=row
        if not active:self.test(None,"source","no active scope")
        for rule in tests:
            tag=rule['name'];rel=rule['op']
            require(type(tag)==str and 0<len(tag)<=52 and (rel in cmp or rel=='same'))
            targets=rule.get('ids',list(active))
            require(type(targets)==list and targets and len(set(targets))==len(targets) and set(targets)<=set(active))
            if set(targets)!=set(active):self.test(None,tag,"unselected source rows")
            for k in targets:
                try:
                    if rel=='same':
                        def text(x):
                            role,col=x.split('.',1)
                            field=idx[role][k][col]
                            require(type(field)==str and field.strip())
                            scope.setdefault(role,set()).add((k,col))
                            return field
                        a,b=text(rule['left']),text(rule['right'])
                        self.test(a==b,k,tag,[a[:40],b[:40]])
                        continue
                    left=val(rule["left"],k);right=val(rule["right"],k)
                    self.test(cmp[rel](left,right),k,tag,[str(left)[:40],rel,str(right)[:40]])
                except (KeyError,TypeError,ValueError,ArithmeticError):
                    self.test(None,k,tag+" unavailable inputs")
        if not scope.get("source") or not scope.get("export"):
            self.test(None,"lineage","no source or export read")
        if "objective" in self.p:
            self.comparison=dict(state="unverified")
            try:
                o=self.p["objective"];term=o["per_row"]
                direction=o["direction"]
                require(direction in ("min","max"))
                require(active.keys()==idx["baseline"].keys()==idx["export"].keys())
                # The same expression and issued parameters on both designs.
                def prior(t):
                    if type(t)==list:
                        require(t and t[0] not in ("sum","largest","smallest"))
                        return [t[0],*[prior(v) for v in t[1:]]]
                    if type(t)==str and "." in t and not t[:1].isdigit():
                        require(t.startswith(("source.","export.")))
                        if t.startswith("export."):return "baseline."+t[7:]
                    return t
                t0=prior(term)
                require(t0!=term)
                before=sum(val(t0,k) for k in active)
                after=sum(val(term,k) for k in active)
                gain=(before-after)*(1 if direction=="min" else -1)
                require(max(len(str(v))for v in (before,after,gain))<=120)
                self.comparison=dict(direction=direction,baseline=str(before),candidate=str(after),gain=str(gain),
                    state="improvement" if gain>0 else "tie" if gain==0 else "regression",
                    scope="Declared objective only. Recheck all affected constraints and baseline eligibility.")
            except (KeyError,TypeError,ValueError,ArithmeticError):
                self.test(None,"objective","basis, expression or population unavailable")
        for role in idx:
            ids={k for k,f in scope.get(role,())}
            if set(idx[role])-ids:
                self.test(None,role,"records outside measured scope")
        self.measured={r:sorted({f for k,f in fields})[:32] for r,fields in scope.items()}

    def requirements(self):
        s=self.index("source");e=self.index("export");fields=self.p["fields"]
        require(fields and len(set(fields))==len(fields))
        active={};unclear=set()
        for k,x in s.items():
            flag=self.applicability(k,x)
            if flag is None:
                unclear.add(k);self.test(None,k,"applicability");continue
            if flag:active[k]=x
            else:self.test(True,k,"exclusion basis")
        self.scope(active,unclear,e)
        self.compare_sets(set(active),set(e)-unclear,"implementation")
        if self.p.get("register_fields") and "register" not in self.t:self.test(None,"register","registration unobserved")
        if "register" in self.t:
            reg=self.index("register")
            self.compare_sets(set(active),set(reg)-unclear,"registration")
            for k in set(reg)&set(active):
                for f in self.p.get("register_fields",[]):
                    a,b=active[k].get(f),reg[k].get(f)
                    self.test(None if a is None or b is None or not str(a).strip() or not str(b).strip() else typed(a)==typed(b),k,"register "+f)
        for k in sorted(active.keys()&e.keys()):
            for field in fields:
                x,y=active[k].get(field),e[k].get(field)
                if x is None or y is None or not str(x).strip() or not str(y).strip():self.test(None,k,field);continue
                if field in self.p.get("numeric",[]):self.compare(k,field,x,y)
                else:self.test(typed(x)==typed(y),k,field,[str(x)[:38],str(y)[:38]])
    def passages(self):
        # An alternative is a supplied hypothesis. Exact occurrence is all we can confirm.
        a,b=self.index("source"),self.index("export")
        rules=self.p["passages"];require(rules)
        for item in rules:
            x=item["source"];y=item["output"];anchor=item["quote"]
            require(type(anchor)==str and anchor.strip())
            if x not in a or anchor not in a[x]["text"]:
                self.test(None,x,"unconfirmed source quotation");continue
            if y not in b:self.test(None,y,"no readable target locator");continue
            literals=item.get("accepted",[anchor])
            require(type(literals)==list and literals and all(type(v)==str and v.strip() for v in literals))
            dest=b[y]["text"]
            self.test(any(v in dest for v in literals),y,"required passage",x)
            if any(v in dest for v in literals) and (dest.strip() not in literals or a[x]["text"].strip()!=anchor):
                self.test(None,y,"literal within larger context, check qualifiers")
            for v in item.get("forbidden",[]):self.test(v not in b[y]["text"],y,"forbidden passage",x)
    def windows(self):
        from fractions import Fraction
        def qty(table,row,key):
            desc=self.p.get("tables",{}).get(table,{})
            x=Fraction(exact(row[key]))
            scale=desc.get("scale",{})
            if key in desc.get("units",{}):
                a,b=desc["units"][key]
                require(key not in scale and units[a][0]==units[b][0])
                return x*Fraction(exact(units[a][1]))/Fraction(exact(units[b][1]))
            if key in scale:
                factor=Fraction(exact(scale[key]));require(factor)
                x*=factor
            return x
        schedule=collections.defaultdict(list);volumes=collections.defaultdict(list)
        src=collections.defaultdict(list)
        for w in self.t["source"]:
            k=row_id(w["id"]);a,b=qty("source",w,"start"),qty("source",w,"end");require(b>a)
            src[k].append((a,b,qty("source",w,"rate")))
        for r in self.t["export"]:
            k=row_id(r["id"]);a,b=qty("export",r,"start"),qty("export",r,"end");q=qty("export",r,"rate")
            if a>=b or q<0:self.test(False,k,"interval or rate");continue
            steps=sorted({a,b}|{v for x,y,_ in src.get(k,[]) for v in (x,y) if a<v<b})
            for left,right in zip(steps,steps[1:]):
                self.test(any(x<=left and right<=y and q<=cap for x,y,cap in src.get(k,[])),k,"window or rate",left)
            schedule[row_id(r.get("resource",k))].append((a,b))
            volumes[k].append((b-a)*q)
        for k,v in schedule.items():
            end=None
            for a,b in sorted(v):
                self.test(end is None or a>=end,k,"overlap",a)
                end=max(b,end if end!=None else b)
        if "limits" in self.t or any("pool" in r for r in self.t["export"]):
            caps=collections.defaultdict(list);events=collections.defaultdict(lambda:collections.defaultdict(list))
            for r in self.t.get("limits",[]):
                pool=row_id(r["id"]);a,b,c=(qty("limits",r,k) for k in ("start","end","rate"))
                require(a<b and c>=0);caps[pool].append((a,b,c))
                events[pool][a];events[pool][b]
            for r in self.t["export"]:
                pool=row_id(r["pool"]);q=qty("export",r,"rate")
                events[pool][qty("export",r,"start")].append(q)
                events[pool][qty("export",r,"end")].append(-q)
            for pool,t in events.items():
                flow=0;boundaries=sorted(t)
                for a,b in zip(boundaries,boundaries[1:]):
                    flow=sum(t[a],flow)
                    if flow<=0:continue
                    cap={v for x,y,v in caps[pool] if x<=a and b<=y}
                    self.test(None if len(cap)!=1 else flow<=next(iter(cap)),pool,"shared rate",a)
        if "mandatory" in self.t:
            mandatory=self.index("mandatory")
            for k in mandatory:
                self.test(k in volumes,k,"required activity omitted")
        elif self.p.get("require_mandatory"):
            self.test(None,"mandatory","no obligation list")
        totals=self.index("totals")
        self.compare_sets(set(totals),set(volumes),"volume keys")
        peak=None
        for k in sorted(totals.keys()&volumes.keys()):
            delta=abs(qty("totals",totals[k],"volume")-sum(volumes[k]))
            self.test(delta<=precision(self.p,"volume"),k,"volume",delta)
            if peak is None or delta>peak:
                peak=delta
                # The JSON diagnostic is approximate, never used for the verdict.
                self.worst["volume"]=[float(delta) if delta<=1.7976931348623157e308 else str(delta)[:96],k[:70]]
    def cases(self):
        # Permitted records are enumerated in the source. Optional axes expand only explicitly requested variants.
        src=self.index("source");export=self.index("export")
        for row in src.values():
            if "intensity" in row:
                # Independent tributary-area reconstruction. No implied design factors.
                row["demand"]=number(row["intensity"])*number(row["width"])*number(row["span"])*number(row["factor"])
        want={};axes=self.p.get("axes",{})
        for k,v in src.items():
            choices=[v[f] for f in axes]
            require(all(isinstance(x,list) and x for x in choices))
            require(len(want)+math.prod(map(len,choices))<=30000)
            for group in itertools.product(*choices):
                ident="|".join([k]+list(map(str,group)))
                require(ident not in want)
                if group:
                    mult=math.prod(number(axes[f][str(y)]) for f,y in zip(axes,group))
                    v2=dict(v,demand=number(v["demand"])*mult)
                else:v2=v
                want[ident]=v2
        self.compare_sets(set(want),set(export),"cases")
        scores=collections.defaultdict(dict)
        for k,x in want.items():
            c=number(x["capacity"]);require(c>0)
            ratio=abs(number(x["demand"]))/c
            scores[row_id(x.get("zone","all"))][k]=ratio
            self.test(ratio<=1,k,"limit",ratio)
            if k in export:self.compare(k,"ratio",ratio,export[k].get("ratio"))
        summ=self.index("summary")
        self.compare_sets(set(scores),set(summ),"zones")
        for zone in set(summ)&set(scores):
            peak=max(scores[zone].values());row=summ[zone]
            self.compare(zone,"peak",peak,row.get("peak"))
            value=scores[zone].get(str(row["governing"]))
            self.test(value is not None and value==peak,zone,"governing case",peak)
    def balance(self):
        a=self.index("source");b=self.index("export")
        for x in a.values():
            if "start" in x:
                l,r,q,w=map(number,(x["start"],x["end"],x["intensity"],x["width"]))
                require(r>l and w>0)
                x.update(force=(r-l)*q*w,x=(l+r)/2)
        self.compare_sets(set(a),set(b),"points")
        sign=number(self.p.get("sign",1));require(sign in (-1,1))
        origin=number(self.p.get("origin",0));axis=number(self.p.get("axis",1));require(axis in (-1,1))
        sums=[]
        for tag,d,dx,ds,ax in [("source",a,0,1,1),("export",b,origin,sign,axis)]:
            by=collections.defaultdict(list)
            for k,x in d.items():
                f=number(x["force"])*ds;pos=dx+ax*number(x["x"])
                zone=row_id(x.get("case","all"))
                by[zone].append((pos,f))
                if tag=="export" and k in a:
                    self.compare(k,"local force",a[k]["force"],f);self.compare(k,"station",a[k]["x"],pos)
                    self.test(a[k].get("case","all")==x.get("case","all"),k,"case")
            sums.append({k:(math.fsum(f for x,f in pairs),math.fsum(x*f for x,f in pairs)) for k,pairs in by.items()})
        for k in sums[0].keys()&sums[1].keys():
            for i,label in enumerate(["force","moment"]):self.compare(k,label,sums[0][k][i],sums[1][k][i])
    def route(self):
        # Compare 3-D piecewise-linear profiles at every endpoint of both station grids.
        groups=[]
        for name in ["source","export"]:
            d=collections.defaultdict(list)
            for item in self.t[name]:
                a=number(item["start"]);b=number(item["end"]);require(a<b)
                d[row_id(item["id"])].append((a,b,row_id(item["class"]),item))
            for k,v in d.items():
                v.sort(key=lambda x:x[0])
                for left,right in zip(v,v[1:]):self.test(left[1]==right[0],k,name+" gap or overlap",right[0])
            groups.append(d)
        a,b=groups;self.compare_sets(set(a),set(b),"routes")
        dims=self.p.get("coordinates",["x","y","z"]);require(dims)
        def interp(segment,t,dim):
            x,y,c,v=segment
            f=(t-x)/(y-x)
            return (1-f)*number(v[dim+"0"])+f*number(v[dim+"1"])
        for k in a.keys()&b.keys():
            ref,got=a[k],b[k]
            pts=sorted({t for seg in ref+got for t in seg[:2]})
            ptr=[0,0]
            for start,stop in zip(pts,pts[1:]):
                segs=[]
                for i,rows in enumerate((ref,got)):
                    while ptr[i]<len(rows) and rows[ptr[i]][1]<=start:ptr[i]+=1
                    if ptr[i]<len(rows) and rows[ptr[i]][0]<=start:segs.append(rows[ptr[i]])
                self.test(len(segs)==2,k,"interval coverage",start)
                if len(segs)<2:continue
                u,v=segs;self.test(u[2]==v[2],k,"crossing or service",start)
                for x in (start,stop):
                    for dim in dims:self.compare(k,dim,interp(u,x,dim),interp(v,x,dim))
                for field in self.p.get("attributes",[]):
                    self.compare(k,field,u[3].get(field),v[3].get(field))
        for c in self.t.get("crossings",[]):
            key=row_id(c["id"]);t=number(c["station"])
            relevant=[seg for seg in b.get(key,[]) if seg[0]<=t<=seg[1]]
            self.test(bool(relevant),key,"crossing not located",t)
            for seg in relevant:
                gap=abs(interp(seg,t,"z")-number(c["level"]))-number(c["radius"])
                self.test(gap>=number(c["minimum"]),key,"vertical clearance",gap)
    def network(self):
        alias=self.p.get("aliases",{})
        def node(v):return row_id(alias.get(v,v))
        req=set();adj=collections.defaultdict(set)
        for x in self.t["source"]:req.add((row_id(x["from"]),row_id(x["to"])))
        for x in self.t["export"]:
            u,v=node(x["from"]),node(x["to"])
            self.test(v not in adj[u],u,"repeated link",v);adj[u].add(v)
            if "demand" in x:
                self.test(abs(number(x["demand"]))<=number(x["capacity"]),u,"capacity",v)
        # Reachability from the union of all inlets cannot establish assigned service.
        def connected(start,end,omit):
            todo=[start];seen=set(todo)
            while todo:
                u=todo.pop()
                for v in adj[u]:
                    if (u,v) not in omit and v not in seen:
                        seen.add(v);todo.append(v)
            return end in seen
        services=self.t.get("service",self.t["source"])
        require(services)
        role=self.p.get("source_role","assignment" if not self.p.get("require_edges",True) else "edges")
        require(role in ("assignment","edges"))
        if role=="assignment" and "service" in self.t:
            declared={(row_id(x["from"]),row_id(x["to"])) for x in services}
            if declared!=req:self.test(None,"service","conflicting service assignments")
        if role=="edges" and "service" not in self.t and not self.p.get("require_edges",True):
            self.test(None,"service","no assignment evidence")
        for entry in services:
            a,b=row_id(entry["from"]),row_id(entry["to"])
            omit={(row_id(i),row_id(j)) for i,j in entry.get("outages",[])}
            require(type(entry.get("alternates",[]))==list)
            candidates=[a]+[row_id(i) for i in entry.get("alternates",[])]
            require(b not in candidates)
            self.test(any(connected(u,b,omit) for u in candidates),b,"assigned origin or authorized backup",a)
        if self.p.get("require_edges",True):
            for u,v in req:self.test(v in adj[u],u,"required connection",v)
        seeds=self.p["seeds"];ends=self.p["ends"];require(seeds and ends)
        require(type(seeds)==type(ends)==list)
        reached={row_id(v) for v in seeds}
        assignments={row_id(v["to"]) for v in services}
        for v in ends:
            if row_id(v) not in assignments:self.test(None,v,"terminal without assignment")
        supply_rows=list(services) if role=="assignment" or "service" in self.t else []
        if role=="assignment" and "service" in self.t:
            supply_rows+=self.t["source"]
        for origin,terminal in sorted({(row_id(v["from"]),row_id(v["to"])) for v in supply_rows}):
            # Assignment origins are declared supplies whether the assignment
            # comes from source or service. Edge origins can be relays.
            self.test(origin in reached,terminal,"undeclared supply",origin)
        queue=list(reached)
        while queue:
            for v in adj[queue.pop()]:
                if v not in reached:reached.add(v);queue.append(v)
        for v in ends:self.test(row_id(v) in reached,v,"unserved terminal")
    def changes(self):
        a=self.index("source");b=self.index("export");links=collections.defaultdict(set)
        for row in self.t["links"]:
            x,y=row_id(row["from"]),row_id(row["to"])
            self.test(x in a and y in a,x,"dependency endpoint",y)
            links[x].add(y)
        self.compare_sets(set(a),set(b),"documents")
        queue=[(k,k) for k,x in a.items() if x["revision"]!=x["prior"]];visited=set()
        while queue:
            k,origin=queue.pop()
            if (k,origin) in visited:continue
            require(len(visited)<100000);visited.add((k,origin))
            if k in b:
                z=b[k].get("checked_against")
                value=z.get(origin) if type(z)==dict else None
                self.test(None if value is None else value==a[origin]["revision"],k,"stale downstream",origin)
            queue.extend((t,origin) for t in links[k])
        for k in a.keys()&b.keys():
            self.test(b[k]["revision"]==a[k]["revision"],k,"issue revision")
            if "billable" in a[k]:self.test(typed(b[k].get("billable"))==typed(a[k]["billable"]),k,"fee eligibility")

MODES=("relations","requirements","passages","windows","balance","cases","route","network","changes")
def evaluate(plan,tables):
    mode=plan["mode"]
    if "authority" in tables:require(mode=="requirements")
    if "mandatory" in tables:require(mode=="windows")
    if mode=="objects":return check_records(plan,tables)
    require(mode in MODES)
    obj=Probe(plan,tables)
    try:getattr(obj,mode)()
    except (TypeError,ValueError,KeyError,IndexError,AttributeError,ArithmeticError):
        obj.test(None,mode,"missing, ambiguous or unsupported data")
    if not obj.tested:obj.test(None,mode,"empty check")
    if any(not tables.get(k) for k in ("source","export")):
        obj.test(None,mode,"no source or no export")
    return dict(mode=mode,checks=obj.tested,conflicts=obj.conflicts,unknown=obj.unknown,
        comparison=getattr(obj,"comparison",{}),measured=getattr(obj,"measured",{}),counts={k:len(v) for k,v in tables.items()},examples=obj.examples,unconfirmed=obj.gaps,
        max_abs_error=dict(list(obj.worst.items())[:12]),population=getattr(obj,"population",None))
def proof_run(root,spec):
    plan,files=proof_files(root,spec["proof"])
    target=plan["tables"]["export"]["file"]
    require(target==spec["final"])
    tables={k:load_rows(dict(v,exact=True) if plan["mode"]=="relations" else v,files,k=="authority",plan["mode"]=="windows") for k,v in plan["tables"].items()}
    for more in plan["tables"]["source"].get("also",[]):
        tables["source"].extend(load_rows(dict(plan["tables"]["source"],file=more),files,windows=plan["mode"]=="windows"))
    if plan.get("crossings_from_dxf"):
        require(plan["mode"]=="objects" and "assets" in tables)
        tables["export"]=crossing_records(tables["assets"],tables["export"],plan)
    result=evaluate(plan,tables)
    for independent in ("authority","mandatory"):
        if independent not in plan["tables"]:continue
        def content(desc):
            b=files[desc["file"]]
            for member in desc.get("members",[]):b=part(b,member)
            return hashlib.sha256(b).digest()
        if content(plan["tables"][independent]) in {content(plan["tables"][k]) for k in ("source","export","register","totals") if k in plan["tables"]}:
            result["unknown"]+=1;result["unconfirmed"].append([independent,"shared origin"])
    for k,desc in plan["tables"].items():
        actual=hashlib.sha256(files[desc["file"]]).hexdigest()
        if desc.get("pinned",actual)!=actual:
            result["unknown"]+=1;result["unconfirmed"].append([k,"reference version changed"])
    objs={}
    for k,desc in plan["tables"].items():
        if k not in ("export","summary","register","totals"):continue
        n=desc["file"];blob=files[n]
        for member in desc.get("members",[]):blob=part(blob,member);n+="!"+member
        records=tables[k];cols=set(plan.get("fields",[]) if k=="export" else plan.get("register_fields",[]))
        ids=sorted(str(x.get("id")) for x in records)
        # Never award enclosing archive, workbook or field coverage from a narrower selection.
        observed=cols|{"id"}
        closed=(plan["mode"]=="requirements" and bool(cols) and not any(v in desc for v in
            ("text","path","sheet","identity","element","columns","native")) and all(set(row)==observed for row in records)
            and len(set(ids))==len(records) and n not in objs)
        if (plan["mode"]=="passages" and desc.get("text") and n.lower().endswith((".txt",".md"))
                and {r["output"] for r in plan["passages"]}==set(ids)):
            # Scoped to required literals on all nonempty lines, not surrounding semantics.
            closed=True;cols={"required literals"}
        objs[n]=dict(hash=hashlib.sha256(blob).hexdigest(),count=len(ids),ids=hashlib.sha256(typed(ids).encode()).hexdigest(),
            sheet=desc.get("sheet"),table=desc.get("table"),role=k,fields=sorted(cols)[:16],dependent=k!="export",closed=closed)
    src=plan["tables"]["source"]
    outputs={v["file"] for k,v in plan["tables"].items() if k in ("export","summary","register","totals")}
    refs={v["file"] for k,v in plan["tables"].items() if k not in ("export","summary","register","totals")}|set(src.get("also",[]))|{spec["proof"]}
    if outputs & refs:
        result["unknown"]+=1;result["unconfirmed"].append(["inputs","shared output and basis"])
    if result.get("comparison"):
        comp=result["comparison"]
        if result["unknown"] or result["conflicts"] or plan["tables"].get("baseline",{}).get("file") in outputs:
            comp["state"]="recheck_scope"
    result["selected"]=sorted(set(plan.get("fields",[])))[:48] if plan["mode"]=="requirements" else []
    result.update(output_files=sorted(outputs-refs),replay=plan.get("replay") is True,objects=objs,source={k:src[k] for k in ("file","also","members","sheet","element","identity") if k in src},
                  extracted=bool(src.get("element") and src["file"].lower().endswith(".xml") and not src.get("members")))
    source=plan["tables"]["source"]["file"]
    if files[source]==files[target]:
        result["unknown"]+=1;result["unconfirmed"].append(["source","shared bytes"])
    result["lineage"]={key:dict(file=v["file"],sha256=hashlib.sha256(files[v["file"]]).hexdigest(),
        transform=hashlib.sha256(typed({k:t for k,t in v.items() if k not in ("file","pinned")}).encode()).hexdigest(),
        rows=len(tables[key])) for key,v in plan["tables"].items()}
    result["assurance"]={"mapping":"solver_selected","selected_conditions":list(k for k in ("as_of","axes","units","aliases","abs_tol","precision","require_edges") if k in plan),
        "authority":"not adjudicated","exhaustive":"unknown"}
    result["scope"]="Supplied records only. Shared omissions, applicability and independence of the selected evidence remain unverified."
    if plan["mode"]=="passages" and any(v.get("text") for v in plan["tables"].values()):
        result["limit"]="Only selected literal passages; no inference of equivalence or completeness."
    require(proof_files(root,spec["proof"])[1]==files)
    digests={k:hashlib.sha256(v).hexdigest() for k,v in files.items()}
    return dict(inputs=digests,result=dict(sha256=digests[target],flagged=result["conflicts"],regressions=0,proof=result))


def headers_only(root,paths):
    result=[]
    for path in paths:
        require(allowed(path) and PurePosixPath(path).name.lower() not in {"auth.json","credentials.json","config.json","transcript.json"})
        blob=read(root,path)
        desc={"file":path}
        if path.lower().endswith(".xlsx"):
            raw=part(blob,"xl/workbook.xml")
            require(b"<!" not in raw and b"\\0" not in raw)
            sheets=list(ET.fromstring(raw).iterfind(".//{*}sheet"))
            require(len(sheets)==1)
            desc["sheet"]=sheets[0].get("name")
        data=load_rows(desc,{path:blob})
        columns=list(data[0])
        require(len(columns)<=96 and all(type(k)==str and 0<len(k)<=96 for k in columns))
        require(all(r.keys()==data[0].keys() for r in data))
        result.append(dict(headers=columns,sheet=desc.get("sheet")))
    return result
