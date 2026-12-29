"""Trace decisions back to issued records. Bounded, read-only. Never evaluates project expressions."""
import collections, datetime, hashlib, json, re
from fractions import Fraction

def clean(v):
    return " ".join(str(v).split()) if type(v) in (int,str) else ""

def token(s):
    return re.sub('[^a-z0-9]+','_',clean(s).casefold()).strip('_')

def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def day(s):
    return datetime.date.fromisoformat(s) if re.fullmatch(r'\d{4}-\d\d-\d\d',s) else None

def anchors(text):
    # Complete asset references only. Never match a numeric suffix, a date or a substring.
    return set(re.findall(r'(?<![\w.-])[A-Z][A-Z0-9]{0,14}(?:[-/][A-Z0-9]{1,14})*[-/]\d[\dA-Z]{0,12}(?![\w-])',text.upper()[:24000]))

def cutoff(text):
    dates=set()
    for x in re.findall(r'(?i)\b(?:as of|as at|stand at|cut[- ]?off(?: date)?|effective on)\s*[:=]?\s*(\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}/\d{4})\b',text):
        try:
            if '/' in x:
                m,d,y=map(int,x.split('/'))
                if m<=12 and d<=12 and m!=d:continue
                dates.add(datetime.date(y,m,d).isoformat())
            elif day(x):dates.add(x)
        except ValueError:continue
    return next(iter(dates)) if len(dates)==1 else ""

def polarity(s):
    s=s.casefold()
    if re.search(r'\b(?:pending|requested|proposal|awaiting|draft|not yet|not verified|incomplete|subject to|under review|conditional|unless|if|unconfirmed|requires?)\b',s):return 'conditional'
    if re.search(r'\b(?:not (?:authorized|approved|permitted|accepted|cleared)|denied|rejected|revoked|must not|do not|cannot|not allowed|on hold|withhold|not ready|prohibited|blocked|no approval)\b',s):return 'blocked'
    if re.search(r'\b(?:approved|authorized|accepted|permission granted|cleared|permitted|may proceed|released|closed|confirmed)\b',s):return 'affirmative'
    return ''

def document_hints(text,entries):
    ids=anchors(text)
    terms=set(re.findall(r"[a-z]{6,}",text.lower()))-set("project required package output documents decision return project directory records".split())
    rank=[]
    for s in entries:
        path=s.get('path','')
        if not s.get("sha256") or not re.fullmatch(r"S\d+",s.get("id","")):continue
        name=path.rsplit('/',1)[-1].replace('_',' ')
        direct=len(ids&anchors(name))
        clue=len(terms&set(re.findall('[a-z]{6,}',name.lower())))
        if direct or clue or re.search(r'(?i)permit|approval|condition|certificat|agreement|authori[sz]|revi[sz]|addendum|supersed',name):
            rank.append((-(8*direct+clue),s["id"],s))
    return [s for _,__,s in sorted(rank,key=lambda t:t[:2])]

class DecisionBook:
    def __init__(self,context):
        self.context=context
        self.inp=[];self.out=[];self.excerpts=[];self.audit=[]
        self.count=collections.Counter()
        self.keys=set()
        self.total=0
    def report(self,status,ref,dst,obj,field,detail):
        self.count[status]+=1
        key=(status,ref.split('#')[0],field)
        if len(self.audit)<120 and key not in self.keys:
            self.keys.add(key)
            self.audit.append([status,ref[:95],dst[:105],obj[:46],field[:54],str(detail)[:130]])
    def table(self,where,rows,output):
        if not rows or len(rows)>3000 or not isinstance(rows[0],dict):return
        names=[token(x) for x in rows[0]]
        if not set(names)&{"asset_id","object_id","record_id","item_id","case_id","circuit","asset","object","equipment_id","tag","site_id","device_id"}:return
        if len(names)>72 or not all(names) or len(names)!=len(set(names)):return
        if not output and not ({"field","operator","value"}<=set(names) or {"field","limit"}<=set(names)):return
        for i,r in enumerate(rows,1):
            if self.total>=6500:self.count['partial']+=1;break
            self.total+=1
            record={token(k):clean(v) for k,v in r.items()}
            (self.out if output else self.inp).append((where+"#data"+str(i),record))
    @staticmethod
    def number(x):
        if not re.fullmatch(r'[+-]?(?:\d{1,20}(?:\.\d{1,24})?|\.\d{1,24})',x):raise ValueError()
        return Fraction(x)
    def rules(self):
        # Applicability is controlled by original conditions, never an export's own waiver.
        ids=('asset_id','object_id','record_id','item_id','case_id','circuit','asset','object','equipment_id','tag','site_id','device_id')
        index=collections.defaultdict(list)
        for dst,r in self.out:
            for idkey in ids:
                if r.get(idkey):index[idkey,r[idkey]].append((dst,r))
        groups=collections.defaultdict(list)
        for loc,r in self.inp:
            key=next((k for k in ids if r.get(k)),None)
            field=token(r.get('field'))
            if not key or not field:continue
            group=(key,r[key],field,tuple((k,r[k])for k in ('scope','site','phase','stage','case','zone','package','scenario')if r.get(k)))
            groups[group].append((loc,r))
        remaining=9000
        for (key,obj,field,scope),items in groups.items():
            def note(status,detail,dest=''):
                self.report(status,loc,dest,obj,field,detail)
            eligible=[];uncertain=False
            for loc,r in items:
                status=token(r.get('status'))
                if status in ('withdrawn','revoked','superseded','draft','cancelled','obsolete'):
                    note("inactive",status);continue
                try:
                    if status and status not in ('issued','approved','current','active','effective','signed','final'):raise ValueError()
                    if any(r.get(c) for c in ('unless','except','exclusion','exception','condition','waiver','when','if','applies_to','expires','superseded_by')):raise ValueError()
                    if r.get('applies','true').lower() not in ('true','yes','1'):raise ValueError()
                    if r.get('required_authority') and r['required_authority']!=r.get('issuer'):
                        raise ValueError()
                    if r.get('prerequisite') and token(r.get('prerequisite_status')) not in ('passed','closed','accepted','verified'):raise ValueError()
                    if r.get('effective_from') or r.get('effective_to') or r.get('valid_from') or r.get('valid_to'):
                        date=day(self.context.get('as_of',''))
                        if not date:raise ValueError()
                        a,b=r.get('effective_from') or r.get('valid_from'),r.get('effective_to') or r.get('valid_to')
                        if a and not day(a) or b and not day(b) or a and b and day(a)>day(b):raise ValueError()
                        if a and date<day(a) or b and date>day(b):
                            note('outside_period','verify effective date');continue
                    eligible.append((loc,r))
                except (ValueError,TypeError):
                    note('undetermined','resolve authority, condition, date or exception');uncertain=True
            if uncertain or not eligible:continue
            if len(eligible)>1:
                # Require explicit, unique, same-authority supersession, never filename order.
                byrev={r.get('revision'):(a,r)for a,r in eligible}
                removed=[r['supersedes']for a,r in eligible if r.get('supersedes')]
                final=set(byrev)-set(removed)
                if (not all(byrev) or len(byrev)!=len(eligible) or len(final)!=1 or not set(removed)<=set(byrev)
                    or len({r.get('issuer')for a,r in eligible})!=1 or not eligible[0][1].get('issuer')):
                    note('ambiguous','competing issues');continue
                version=next(iter(final));visited=set();u=version
                while u and u not in visited:
                    visited.add(u);u=byrev[u][1].get('supersedes')
                if u or visited!=set(byrev):note('ambiguous','broken or circular supersession');continue
                loc,r=byrev[version]
            else:loc,r=eligible[0]
            pool=index.get((key,obj),[])
            remaining-=len(pool)
            if remaining<0:self.count['partial']+=1;break
            choices=[(d,y)for d,y in pool if all(y.get(k)==v for k,v in scope)
                     and (field in y or token(y.get('field'))==field and 'value'in y)]
            if len(choices)!=1:
                note('ambiguous' if choices else 'unlocated','object, scope or field needs independent mapping');continue
            dst,y=choices[0]
            if any(y.get(k) and not r.get(k) for k in ('scope','site','phase','stage','case','zone','package','scenario')):
                note('undetermined','unverified target scope',dst);continue
            if r.get('revision') and (y.get('basis_revision') or y.get('source_revision'))!=r['revision']:
                note('revision_gap','verify governing issue '+r["revision"],dst);continue
            wanted=r.get('value',r.get('limit',''));actual=y.get(field,y.get('value',''))
            op=r.get('operator','');unit=r.get('unit','')
            if not actual or not wanted or y.get('unit','')!=unit or not op:
                note('undetermined','missing operand, unit mismatch or unspecified operator',dst);continue
            try:
                if op in ('equals','is'):ok=actual==wanted
                else:
                    u,v=self.number(actual),self.number(wanted)
                    ok={'<=':u<=v,'<':u<v,'>=':u>=v,'>':u>v,'=':u==v,'==':u==v}[op]
                note('disagreement' if not ok else 'consistent',actual+' vs '+op+' '+wanted+' '+unit,dst)
            except (ValueError,KeyError):
                note('undetermined','operator or measured value not supported',dst)

    def prose(self,documents):
        # co-occurrence only. Never confer an approval from prose.
        focus=set(self.context.get('ids',[]))
        original=[];written=[]
        for src,where,line,output in documents:
            words=clean(line)[:600]
            ids=anchors(words)
            pol=polarity(words)
            if not words:continue
            flags=[k for k,rx in (
                ('condition',r'\b(?:except|unless|provided that|only if|subject to|prior to|conditional|contingent|until)\b'),
                ('authority',r'\b(?:signed|issued|approv\w*|permit|certif\w*|authori[sz]\w*|notice|waiver|endorse\w*)\b'),
                ('revision',r'\b(?:revi\w*|supersed\w*|executed|amended|effective|expires?|withdrawn|void)\b'),
                ('evidence',r'\b(?:attachment|exhibit|evidence|inspection|calibration|test report|measurement|pending|outstanding)\b'))if re.search(rx,words,re.I)]
            if not (flags or pol or ids&focus):continue
            if output:
                written.append((src+"#"+str(where),ids,pol,words,flags))
            else:
                rank=len(ids&focus)*12+len(flags)+int(pol in ('conditional','blocked'))*2
                original.append((rank,src+"#"+str(where),ids,pol,words,flags))
        original.sort(key=lambda r:-r[0])
        self.count['cited_candidates']=len(original);self.count['written_candidates']=len(written)
        picked=collections.Counter()
        for score,ref,ids,p,words,flags in original[:200]:
            doc=ref.split('#')[0]
            common=[(d,i,q,w,f)for d,i,q,w,f in written[:150]if i&ids]
            if common:
                self.count['same_identifier']+=1
                if p in ('blocked','conditional'):
                    for d,i,q,w,f in common:
                        if q=='affirmative':
                            self.report('status_tension',ref,d,sorted(ids&i)[0],'same identifier; verify stage and decision date',p+' / '+q)
                            break
            if picked[doc]<2 and len(self.excerpts)<24:
                picked[doc]+=1
                self.excerpts.append([ref[:72],sorted(ids)[:3],p,flags,words[:170]])
        if focus and written:
            written_ids=set().union(*(i for d,i,q,w,f in written))
            orig_ids=set().union(*(i for score,d,i,q,w,f in original))
            for obj in sorted((focus&orig_ids)-written_ids)[:3]:
                self.report('identifier_unlocated','project evidence','saved text',obj,'coverage','verify aliases or legitimate exclusion')
    def finish(self,offset):
        self.audit.sort(key=lambda row:({'disagreement':0,'revision_gap':1,'status_tension':2,'undetermined':3}.get(row[0],4)))
        records=self.audit+self.excerpts
        return dict(counts=dict(self.count),records=records[offset:offset+5],next=offset+5 if offset+5<len(records) else None)
