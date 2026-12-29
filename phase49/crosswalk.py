"""Read-only joins of pinned project evidence to saved tables. All matches are scoped leads.
Bundled after the file readers and proof primitives. No execution of project code."""
class Crosswalk:
    def __init__(self,catalog):
        self.catalog=catalog
        self.keys={}
        self.export=[]
        self.original=[]
        self.notes=[]
        self.counts=collections.Counter()
        self.events=[]
        self.reasons=collections.Counter()
        self.seen=set()
        self.prices=[]
        self.package_tokens={}
        self.references=[]
        self.reader=[]
        self.limit=18000
        self.source_ids={x[1]:x[0] for x in catalog}
        self.digest=hashlib.sha256()
    @staticmethod
    def norm(v):
        return re.sub(r"[^a-z0-9]+","_",str(v).casefold()).strip("_")
    @staticmethod
    def label(v):
        if type(v) not in (str,int) or not str(v).strip():return ""
        return " ".join(str(v).strip().split())
    def add(self,loc,rows,parent,output):
        if not rows or not isinstance(rows[0],dict):return
        if len(rows)>4500 or len(rows[0])>110 or self.limit<len(rows):
            self.reasons["row_budget"]+=1;return
        if not all(isinstance(v,dict) for v in rows):return
        raw=list(rows[0])
        norm=[self.norm(k) for k in raw]
        if not all(norm) or len(norm)!=len(set(norm)):
            self.reasons["ambiguous_header"]+=1;return
        keys=dict(zip(norm,raw))
        relevant=any(re.search(r'(?:^|_)(?:id|no|number|tag|code|line_item|circuit|mark|ref)$',n) for n in norm)
        if not relevant and not {"document","clause"}<=set(norm):return
        self.limit-=len(rows)
        alias=(self.source_ids.get(parent,"?")+loc[len(parent):] if not output else loc)
        if alias in self.keys:
            self.reasons["ambiguous_table"]+=1;return
        self.keys[alias]=keys
        self.package_tokens[alias]=self.norm(PurePosixPath(parent).stem)
        table=[{k:r.get(v)for k,v in keys.items()}for r in rows]
        if output:
            self.export.append((alias,table))
            if {"document","clause"}<=set(norm):
                for i,r in enumerate(table[:600],1):
                    if len(self.references)<1800 and r.get("document"):
                        self.references.append((alias,i,r))
        else:self.original.append((alias,table))
    @staticmethod
    def conditional(r):
        return any(r.get(f) not in (None,"") for f in ("if","when","unless","except","exception","condition_if","effective_from","effective_to",
            "valid_from","valid_to","exclusion","applicability","waiver","superseded_by")) or str(r.get("applies",True)).lower()!="true"
    def emit(self,kind,src,dst,identity,rule,want,actual,status):
        # Keep examples separate from totals. Never turn a hypothesis into an engineering pass.
        row=[kind,str(src)[:91],str(dst)[:128],str(identity)[:70],str(rule)[:84],str(want)[:80],str(actual)[:80],status]
        self.digest.update(typed(row).encode()+b"\n")
        self.counts[kind]+=1
        self.counts[status]+=1
        key=(kind,status,str(src).split('#')[0],str(dst).split('#')[0],rule)
        if key not in self.seen:
            self.seen.add(key)
            if len(self.events)<150:self.events.append(row)
            elif status=="difference":
                for i in range(len(self.events)-1,-1,-1):
                    if self.events[i][-1]!="difference":
                        self.events[i]=row;break
    def index(self,alias,rows,key):
        mapping={}
        for i,r in enumerate(rows,1):
            k=self.label(r.get(key))
            if not k:continue
            mapping[k]=(i,r) if k not in mapping else None
        return mapping
    def compare(self):
        from fractions import Fraction
        # A column is eligible only with a stable identifier. Generic id/value
        # joins and ordinal row alignment are deliberately not attempted.
        budget=60000
        def same_issue(src,o,r):
            # Treat a missing issue on one side as unresolved, except for an
            # exact, delimited package identifier in the source filename.
            for k in ("unit","units","currency","edition","revision","stage","case","package","scenario","effective_date","phase_id"):
                a=o.get(k);b=r.get(k)
                if a==b:continue
                # A column such as "quantity [columns]" has no bearing on
                # separately labelled time/distance measurements.
                if k=="unit" and a and not b and "quantity" in o and "quantity" not in r:continue
                if k=="package" and a in ("",None) and b:
                    token=self.norm(b)
                    if len(token)>=3 and any(c.isdigit() for c in token) and self.package_tokens[src].endswith("_"+token):
                        continue
                return False
            return True
        for dst,tab in self.export:
            fields=set(self.keys[dst])
            for src,records in self.original:
                shared=set(self.keys[src])&fields
                ids=sorted(k for k in shared if k in ("circuit","tag","line_item","code","mark") or
                           k.endswith(("_number","_id","_tag","_no","_code","_mark")))
                if not ids:continue
                key=max(ids,key=lambda x:(len(x),x))
                measure={k for k in shared-{key} if k in ("from","to","zone","level","phase","phases","region","area","class","type",
                      "activity_type","zone_lift","system","discipline_designator","predecessors","material","unit","sheet_name","power_factor")
                      or k.endswith(("_ft","_kw","_v","_mm","_in","_lb","_kpa","_mb","_days","_hours","_usd","_gpm","_a"))}
                pairs=[]
                for col in self.keys[src]:
                    op,_,f=col.partition("_")
                    if f in fields and op in ("minimum","maximum","min","max","required"):
                        pairs.append((col,f,op))
                labor={"quantity","labor_mh","unit"}<=fields and {"mh_per_unit","unit"}<=set(self.keys[src])
                if not measure and not pairs and not labor:continue
                budget-=len(records)+len(tab)
                if budget<0:self.reasons["join_budget"]+=1;return
                x=self.index(src,records,key)
                active={self.label(r.get(key)) for r in tab}-{""}
                shared_ids=active&x.keys()
                if not shared_ids:continue
                # Only compare a single unambiguous source row. A shared device
                # in two issue sets is not identified by its tag alone.
                ambiguous=set()
                for peer,other in self.original:
                    if peer!=src and key in self.keys[peer] and set(self.keys[peer])&(measure|{p[0] for p in pairs}|({"mh_per_unit"} if labor else set())):
                        budget-=len(other)
                        if budget<0:self.reasons["join_budget"]+=1;return
                        ambiguous.update(self.label(o.get(key)) for o in other)
                self.counts["aligned_tables"]+=1
                unique=self.index(dst,tab,key)
                for j,r in enumerate(tab,1):
                    ident=self.label(r.get(key))
                    if ident not in shared_ids:continue
                    repeated=not unique.get(ident)
                    if not x[ident] or ident in ambiguous or (repeated and not (key=="code" and labor)):
                        self.reasons["ambiguous_identity"]+=1;continue
                    i,o=x[ident]
                    if self.conditional(o) or self.conditional(r):
                        self.reasons["conditional"]+=1;continue
                    if not same_issue(src,o,r):
                        self.reasons["units_or_scope"]+=1;continue
                    a,b=src+"#data"+str(i),dst+"#data"+str(j)
                    self.counts["joined_rows"]+=1
                    if key=="code" and labor and self.label(o.get("unit"))==self.label(r.get("unit")):
                        try:
                            q=Fraction(exact(r["quantity"]));v=Fraction(exact(o["mh_per_unit"]))
                            y=Fraction(exact(r["labor_mh"]));require(q>=0 and v>=0 and o.get("unit"))
                            # Productivity adjustments can be legitimate. Give the
                            # base and observed hours, without prescribing a factor.
                            def show(x):
                                return str(x) if len(str(x))<=16 else "~"+format(float(x),".10g")
                            self.emit("derived",a,b,ident,"quantity * original mh_per_unit vs labor_mh; confirm factors",
                                      show(v*q),show(y),"equal" if v*q==y else "alternative")
                        except Exception:self.reasons["unavailable_operand"]+=1
                    # One published rate can feed many bill rows. In that case
                    # their code is a rate reference, not a unique object key.
                    if repeated:continue
                    for col,d,op in pairs+[(k,k,"copy") for k in sorted(measure)]:
                        if o.get("unit")!=r.get("unit") and not (
                            d.endswith(("_ft","_kw","_v","_mm","_in","_lb","_kpa","_mb","_days","_hours","_usd","_gpm","_a"))
                            or d in ("zone","level","activity_type","zone_lift","predecessors","material","type","from","to")):
                            self.reasons["units_or_scope"]+=1;continue
                        left,right=o.get(col),r.get(d)
                        if left in (None,"") or right in (None,""):
                            self.reasons["empty_cell"]+=1;continue
                        try:
                            v,y=exact(left),exact(right)
                            ok=y>=v if op in ("min","minimum") else y<=v if op in ("max","maximum") else y==v
                            mode="source_limit" if op!="copy" else "numeric"
                        except Exception:
                            if op not in ("required","copy") or not (self.label(left) and self.label(right)):
                                self.reasons["unparsed"]+=1;continue
                            ok=self.label(left)==self.label(right)
                            mode="identity"
                        if mode=="identity" and col=="unit":continue
                        status="equal" if ok else "alternative" if op=="copy" and col in ("predecessors","sheet_name","activity_type","material","class","type","phase","region","zone","level","area") else "difference"
                        self.emit(mode,a,b,ident,key+" / "+col+" -> "+d,left,right,status)
    def factor_basis(self,where,dest,key,r,item,field):
        # A unit factor and an unambiguous count give an alternative basis,
        # never a mandatory rounding mode or a substitute for project factors.
        from fractions import Fraction
        if self.conditional(r) or self.conditional(item) or r.get('unit')!=item.get('unit'):return
        choices=[v[n] for v in (r,item) for n in ("qty","quantity","count") if n in v]
        if len(choices)!=1:return
        factors=["unit_"+field, field+"_each", field+"_per_unit"]
        if field in ("load","total_weight"):factors+=["weight","unit_weight"]
        if field=="total_cost":factors.append("unit_cost")
        matches=[k for k in factors if k in r]
        if len(matches)!=1:return
        try:
            q=Fraction(exact(choices[0]));v=Fraction(exact(r[matches[0]]))
            y=Fraction(exact(item[field]))
            require(q>=0 and v>=0)
            alt=q*v;hint="confirm factors"
            if field.endswith("cents") and alt.denominator!=1:
                alt=(2*alt.numerator+alt.denominator)//(2*alt.denominator)
                hint="half up; confirm rounding basis"
            self.emit("derived",where,dest,key,"qty * "+matches[0]+" -> "+field+"; "+hint,alt,y,"equal" if y==alt else "alternative")
        except Exception:self.reasons["unavailable_operand"]+=1

    def rates(self,src,data):
        # Repeated range / rate pairs in a Markdown price list. No assumed breakpoint.
        for n,line in enumerate(data.decode("utf-8-sig").splitlines()[:6000],1):
            if not line.lstrip().startswith("|"):continue
            values=[v.strip().strip(chr(96)) for v in line.strip().strip("|").split("|")]
            h=[self.norm(v) for v in values]
            if len(h)>48:continue
            if 'line_item' in h and 'unit' in h and h.count('rate')>=2:
                header=h;continue
            if 'header' not in locals() or len(values)!=len(header):continue
            try:
                bands=[]
                for i,name in enumerate(header):
                    if name!='rate':continue
                    require(i and header[i-1].startswith(('band','tier','quantity','range')))
                    x=re.fullmatch(r'(\d+)(?:\s*[-–—]\s*(\d+)|\s*\+)',values[i-1].replace(',',''))
                    require(x)
                    lower=int(x[1]);upper=int(x[2]) if x[2] else None
                    require(upper is None or lower<=upper)
                    require(not bands or bands[-1][1] is not None and lower==bands[-1][1]+1)
                    bands.append((lower,upper,exact(values[i])))
                if len(self.prices)<1500:self.prices.append((src+'#L'+str(n),values[header.index('line_item')],values[header.index('unit')],bands))
            except Exception:continue
    def prices_for(self,dst,tab):
        from fractions import Fraction
        totals=collections.Counter();invalid=set()
        for r in tab:
            k=self.label(r.get('line_item'))
            try:
                qty=Fraction(exact(r["quantity"]))
                require(qty.denominator==1 and qty>=0)
                totals[(k,self.label(r.get('unit')))]+=qty
            except Exception:invalid.add(k)
        idx={}
        for a,k,u,bands in self.prices:
            idx[k]=(a,u,bands) if k not in idx else None
        for i,r in enumerate(tab,1):
            k=self.label(r.get("line_item"));u=self.label(r.get("unit"))
            if not u or k in invalid or not idx.get(k) or self.conditional(r):continue
            if len({each for name,each in totals if name==k})!=1:
                self.reasons["units_or_scope"]+=1;continue
            a,unit,bands=idx[k]
            if u!=unit:self.reasons["units_or_scope"]+=1;continue
            q=totals[k,u]
            try:
                chosen=[v for lo,hi,v in bands if lo<=q and (hi is None or q<=hi)]
                require(len(chosen)==1)
                y=exact(r["unit_price"])
                self.emit("tariff",a,dst+"#data"+str(i),k,"grouped qty "+str(q)+" "+u+" -> unit_price; confirm basis",chosen[0],y,"equal" if y==chosen[0] else "alternative")
            except Exception:self.reasons["unavailable_operand"]+=1

    def names(self):
        cache={}
        for name,i,r in self.references:
            text=str(r["document"])[:220]
            if text not in cache:
                root=self.norm(text)
                tokens=[v for v in root.split('_') if v]
                ids=[]
                if len(root)>=4 and (any(v.isdigit()for v in tokens) or len(tokens)>=2):
                    edition=re.search(r"\brev(?:ision)?[ _-]*([A-Z0-9]+)\b",text,re.I)
                    for doc,path,digest in self.catalog:
                        base=PurePosixPath(path).stem
                        stem=self.norm(base)
                        current=re.search(r"(?:^|[^a-z0-9])rev(?:ision)?[_ -]*([A-Z0-9]+)(?:[^a-z0-9]|$)",base,re.I)
                        if current and edition and current[1].casefold()!=edition[1].casefold():continue
                        n=0
                        for a,b in zip(tokens,stem.split('_')):
                            if a!=b:break
                            n+=1
                        if root==stem or n>=2 and any(c.isdigit() for c in ''.join(tokens[:n])) and len('_'.join(tokens[:n]))>=4:
                            if n<len(tokens) and tokens[n].isdigit() and not stem.startswith(root+'_'):continue
                            ids.append((n,doc))
                top=[item[1]for item in ids if item[0]==max(z[0] for z in ids)]
                cache[text]=top[0] if len(top)==1 else None
            doc=cache[text]
            if not doc:
                self.reasons["unresolved_document"]+=1;continue
            self.counts["document_clues"]+=1
            clause=str(r.get("clause",""))[:65]
            ref=name+"#data"+str(i)
            if len(self.notes)<6 and doc not in {v[0]for v in self.notes}:
                self.notes.append([doc,ref,"find "+clause])
            if r.get("value") is not None:
                self.reader.append((doc,ref,clause,r))
    def check_text(self,load):
        # A cited number may be in the source for a different reason. Restrict to
        # one explicit unit and a scope anchor. No unqualified compliance claims.
        from fractions import Fraction
        measure=re.compile(r"(?<![.\d,+\-])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(%|[Mm]Pa|kPa|psf|psi|ksi|kN|kW|kWh|kgal|gpm|mph|mm|ft|inches|m/s|L/s|days?|hours?|minutes?|[mM][wW]|[vV]|[aA])(?![\w/])")
        def quantities(s):
            return [(Fraction(m[1].replace(',','')),m[2],m[0])for m in measure.finditer(s[:1800]) if len(m[1])<28]
        skip=set('where minimum maximum design shall under after before apply current project conditions system section from the only than that with limits more less load used allowed must'.split())
        def anchors(s):return {a for a in re.findall(r"[a-z]{4,}",s.lower())if a not in skip}
        lookup={};spent=0;doc_map={doc:(p,h)for doc,p,h in self.catalog}
        for doc,dst,clause,row in self.reader:
            val=str(row['value'])[:250]
            units=str(row.get('unit') or row.get('units') or '')
            if re.fullmatch(r"[0-9,.]+",val) and units:val+=' '+units
            nums=quantities(val)
            if len(nums)!=1:continue
            y,u,shown=nums[0]
            focus=anchors(str(row.get("requirement") or "")+" "+val)
            if not focus:continue
            if doc not in lookup:
                path,h=doc_map[doc]
                if PurePosixPath(path).suffix.lower() not in ('.docx','.txt','.md','.pdf','.sec'):continue
                if spent>=7:
                    self.reasons["text_budget"]+=1;break
                spent+=1;lookup[doc]=[]
                try:
                    data=load(path,h)
                    for j,(a,s) in enumerate(lines(path,data)):
                        if j>3500:self.reasons["partial_text"]+=1;break
                        nums2=quantities(s)
                        if nums2:lookup[doc].append((a,anchors(s),nums2))
                    if path.lower().endswith(".pdf"):self.reasons["pdf_excerpt"]+=1
                except Exception:self.reasons["text_unavailable"]+=1
            options=[(len(tags&focus),loc,x,t) for loc,tags,qty in lookup[doc] if tags&focus for x,v,t in qty if v==u]
            if not options:continue
            mx=max(q[0] for q in options)
            hits=[q for q in options if q[0]==mx]
            if len(hits)!=1 or mx<2:
                self.reasons['unclear_context']+=1;continue
            _,loc,x,quoted=hits[0]
            self.emit("excerpt",doc+"#"+str(loc),dst,clause,"same-unit lead; verify edition, scope and exceptions",quoted,shown,
                "coincident" if x==y else "alternative")
    def result(self,offset):
        # Keep the wire small. Counts refer to observed comparisons, not requirements.
        self.events.sort(key=lambda x:({"difference":0,"alternative":1,"coincident":2}.get(x[-1],3),x[0],x[1],x[2]))
        chosen=self.events[offset:offset+8]
        return dict(counts=dict(self.counts),unknown=dict(self.reasons),documents=self.notes,
            events=chosen,total_examples=len(self.events),next=offset+len(chosen) if offset+len(chosen)<len(self.events) else None,
            comparison_digest=self.digest.hexdigest())
