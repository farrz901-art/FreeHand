"""Self-contained read-only evidence collection for the task container, no model calls."""
def summarize(data,name):
    import ast, io, zipfile, json, hashlib, re
    import xml.etree.ElementTree as ET
    ext=name.lower().rsplit('.',1)[-1]
    out={'sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data)}
    if ext in ('zip','docx','xlsx'):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names=z.infolist()
            out['members']=len(names)
            out['empty']=sum(not n.file_size and not n.is_dir() for n in names)
            if ext=='zip':
                out['names']=[x.filename[:120] for x in names[:22]]
                # A cheap directory signal only. Never treat equal size/CRC as content identity.
                sizes=[(x.file_size,x.CRC) for x in names if not x.is_dir() and x.file_size]
                if not sizes:out['content_cue']='archive without nonempty members'
                elif len(sizes)>1 and len(set(sizes))==1:
                    out['content_cue']='all nonempty archive members share size and CRC'
            elif ext=='docx':
                part=z.getinfo('word/document.xml')
                if part.file_size<2000000:
                    raw=z.read(part)
                    if b'<!' not in raw and b'\0' not in raw:
                        doc=ET.fromstring(raw)
                        # Element.iter accepts exact tags. Namespace wildcards belong to findall/iterfind.
                        t=' '.join(x.text or '' for x in doc.iterfind('.//{*}t'))
                        if len(''.join(t.split()))<=16 and not any(
                                x.tag.rsplit('}',1)[-1] in ('drawing','object','pict','altChunk') for x in doc.iter()):
                            out['content_cue']='very short document body, inspect the issued scope'
                        out['sample']=t if len(t)<900 else t[:430]+' [...] '+t[-430:]
            elif ext=='xlsx':
                out['sheets']=sum(x.filename.startswith('xl/worksheets/sheet') and x.filename.endswith('.xml') for x in names)
    elif ext=='py' and len(data)<1000000:
        tree=ast.parse(data)
        if not any(isinstance(n,(ast.Call,ast.Import,ast.ImportFrom,ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))
                   for n in ast.walk(tree)):
            out['content_cue']='no apparent generator call, definition or import'
        out['functions']=[n.name[:60] for n in ast.walk(tree) if isinstance(n,ast.FunctionDef)][:25]
        out['assertions']=sum(isinstance(n,ast.Assert) for n in ast.walk(tree))
    elif ext=='pdf':
        if not re.search(rb'\b\d+\s+\d+\s+obj\b',data):out['content_cue']='no PDF indirect object marker'
    elif ext=='ifc':
        declarations=re.finditer(rb'#\d+\s*=\s*IFC[A-Z0-9_]+\s*\(',data,re.I)
        if next(declarations,None) is None or next(declarations,None) is None:
            out['content_cue']='fewer than two IFC entity declarations'
    elif ext in ('txt','md','csv','json','ics'):
        text=data.decode("utf-8-sig")
        out['sample']=text if len(text)<=1200 else text[:570]+' [...] '+text[-570:]
    if "audited_parts" in globals():
        try:
            checks=audited_parts(name,data)
            out["parts_examined"]=len(checks)
            out["flagged_parts"]=sum(bool(r["flags"]) for r in checks.values())
            out["examples"]=[[k[:88],r["flags"]] for k,r in checks.items() if r["flags"]][:4]
            books=[r["calculation"] for r in checks.values() if "calculation" in r]
            if books:
                out["workbooks"]=dict(formulas=sum(r["formula_count"] for r in books),recalculated=sum(r["recalculated"] for r in books),
                    unresolved=sum(sum(r["unresolved"].values()) for r in books),
                    cache_conflicts=sum(r["mismatches"] for r in books))
        except Exception:out["parts_examined"]="unsupported"
    return out

def snapshot(read, target):
    import os,json
    result={}
    if not target or not path_ok(target):return result
    try:
        try:
            data=read(target)
        except FileNotFoundError:
            return {target:{"state":"missing"}}
        out=summarize(data,target)
        protect(encode(out))
        result[target]=out
    except Exception:
        result[target]={'state':'unavailable_or_unsupported'}
    return result
