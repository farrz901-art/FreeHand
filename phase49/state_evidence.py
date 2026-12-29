"""Read only existing replies. No application calls, writes, cached raw data or feedback containing contact details."""
import re,json,hashlib,collections

def fingerprint(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def verb(tool):
    name=re.split(r'[.:/]',tool)[-1].casefold()
    return 'write' if re.search(r'(?:^|_)(?:send|put|add|assign|replace|remove|upload|delete|create|publish|update|patch|close|post|move|save|import|modify)(?:_|$)',name) else (
      'read' if re.search(r'(?:^|_)(?:list|get|fetch|search|show|read|find|inspect|describe|lookup|retrieve|view)(?:_|$)',name) else 'unknown')

def payload(result):
    obj=result.get("structuredContent")
    if not isinstance(obj,dict):
        chunks=result.get("content")
        if not isinstance(chunks,list) or len(chunks)!=1 or not isinstance(chunks[0],dict):return {}
        text=chunks[0].get("text")
        if not isinstance(text,str)or len(text)>40000:return {}
        def unique(pairs):
            item=dict(pairs)
            if len(item)!=len(pairs):raise ValueError()
            return item
        try:obj=json.loads(text,object_pairs_hook=unique)
        except (TypeError,ValueError,RecursionError):return {}
    for _ in range(3):
        if not isinstance(obj,dict) or obj.get('error') or obj.get('errors') or obj.get('success') is False or obj.get('ok') is False:return {}
        if any(k in obj for k in ('id','_type','object_type')):return obj
        groups=[obj[k] for k in ('data','result','record','workPackage','work_package','item','request','body','message') if isinstance(obj.get(k),dict)]
        if len(groups)!=1:break
        obj=groups[0]
    return obj if isinstance(obj,dict) else {}

def projection(obj):
    # Whitelist state, not message bodies, secrets, whole request objects or arbitrary metadata.
    if not isinstance(obj,dict):return {}
    mapped={}
    for name in ('subject','title','status','state','assignee','project','project_id','projectId','recipient','to','cc','attachments',
                 'attachment_ids','dueDate','due_date','description','author','owner','folder_id','parent_id','name','revision','version'):
        v=obj.get(name)
        if isinstance(v,dict)and isinstance(v.get('raw'),str):v=v['raw']
        if isinstance(v,dict)and 'id'in v:v=v['id']
        if v in (None,'',[],{}):continue
        if name in ('to','cc','attachments','attachment_ids') and isinstance(v,list):
            v=sorted(fingerprint(x)for x in v)
        mapped[name]=fingerprint(v)
    if isinstance(obj.get('_links'),dict):
        for key in ('project','status','assignee','type','parent','author'):
            ref=obj['_links'].get(key)
            if isinstance(ref,dict)and isinstance(ref.get('href'),str)and ref['href']:
                mapped['link_'+key]=fingerprint(ref['href'])
    return mapped

class Ledger:
    def __init__(self):
        self.rows=collections.deque(maxlen=80)
        self.total=0
        self.lost_write=False
    def record(self,n,service,name,read_only,args,result):
        action=verb(name)
        obj=payload(result)
        kind=obj.get("object_type") or obj.get('_type') or obj.get('type')
        uid=obj.get('id')
        typed_id=fingerprint([service,kind,uid]) if type(kind)==str and kind.strip() and type(uid) in (str,int)and uid!=''else None
        accepted=result.get("isError",False) is False and bool(obj)
        mode=('read' if action=='read' and read_only is True else 'write' if action=='write' and read_only is False else 'unclassified')
        if len(self.rows)==self.rows.maxlen and self.rows[0]['action']=='write':self.lost_write=True
        self.total+=1
        self.rows.append(dict(n=n,service=fingerprint(service),mode=mode,action=action,identity=typed_id,
                              ok=accepted,fields=projection(obj),intent=projection(payload({'structuredContent':args}))))
    def summary(self,uncertain):
        result=[];counts=collections.Counter()
        for w in self.rows:
            if w['action']!='write':continue
            relevant=[q for q in self.rows if q['n']>w['n'] and q['service']==w['service']]
            matches=[q for q in relevant if q['identity']==w['identity'] and q['mode']=='read']
            reads=matches[-1:] if w['identity'] else []
            r=reads[0] if reads else {}
            changed=[];missing=[];checked=[]
            if uncertain:status='uncertain'
            elif not w['ok'] or not w['identity'] or w['mode']!='write':status='unclassified'
            elif any(q['action']=='write'and q['identity']==w['identity']for q in relevant):status='superseded'
            elif not r or not r['ok']:status='readback_needed'
            elif any(q['n']>r['n']and q['mode']!='read'for q in relevant):status='stale'
            else:
                base={**w['fields'],**w['intent']}
                for k,v in sorted(base.items()):
                    if k not in r['fields']:missing.append(k)
                    elif v!=r['fields'][k]:changed.append(k)
                    else:checked.append(k)
                strong=any(k in checked for k in ('subject','title','description','status','state','name','recipient','to','link_status'))
                status='diverged' if changed else 'incomplete' if missing or not strong else 'selected_fields_seen'
            counts[status]+=1
            result.append(dict(write=w['n'],read=r.get('n'),state=status,checked=checked,changed=changed,unseen=missing))
        return dict(counts=dict(counts),entries=result[-6:],earlier_omitted=len(result)>6 or self.total>len(self.rows),
                    lost_write=self.lost_write,uncertain=bool(uncertain),scope='Selected fields only. Authority, downstream effect and causation unverified.')

def requirement(text):
    return bool(re.search(r'(?i)\b(?:create|open|file|assign|post|schedule|send|update|upload)\s+(?:one |an? |the |this |a new |new |single |exactly one ){0,3}(?:work package|issue|ticket|calendar event|task|email|message|appointment|event)\b',text))

def snapshot(m):
    return getattr(m,'state_log',Ledger()).summary(m.uncertain_writes)
