"""Small declarative review protocol. IDs are resolved only by the sealed directory owner."""
import re,json,math
from review2 import need,protect,path_ok,encode

ROLES={"authority","mandatory","source","export","summary","register","service","links","limits","totals","assets","crossings"}
OUTPUTS={"export","summary","register","totals"}
MODES={"objects","requirements","balance","cases","network","windows","changes","route","passages"}
OPTIONS={"objects":{"fields","register_fields","inspect","aliases","crossings_from_dxf","layers"},
         "balance":{"axis","sign","origin"},"cases":{"axes"},"windows":{"require_mandatory"},
         "requirements":{"authority_fields","fields","as_of","numeric","register_fields","aliases"},
         "network":{"source_role","seeds","ends","require_edges","aliases"},"route":{"attributes","coordinates"},
         "changes":{"aliases"},"passages":{"passages"}}
TABLE={"exact","id","members","sheet","header","path","element","identity","columns","units","range",
       "native","page","where","handles","region","find","text","annotations"}
def short(s):
    return type(s)==str and 0<len(s.strip())<=120

def bounded(x,level=0):
    need(level<=9,"nested plan")
    if type(x)==dict:
        need(len(x)<=24 and all(short(k) for k in x),"mapping")
        for v in x.values():bounded(v,level+1)
    elif type(x)==list:
        need(0<len(x)<=48,"empty or oversized selection")
        for v in x:bounded(v,level+1)
    elif type(x) in (int,float):need(abs(x)<=1e15 and math.isfinite(x),"numeric bound")
    else:need(type(x)==bool or (type(x)==str and len(x)<=250),"scalar")

def validate(q):
    protect(encode(q))
    bounded(q)
    base={"id","page","find"}
    need(base<=q.keys() and type(q['id'])==str and type(q['find'])==str and len(q['find'])<=120
         and type(q['page'])==int and 0<=q['page']<=2000,"scope")
    s=q["id"]; file=bool(re.fullmatch(r"S[0-9]{1,3}|F[0-9]{1,2}",s))
    if "expand" in q:
        need(set(q)==base|{"expand"} and (file or s=="SALL") and q["expand"] is True
             and q["find"].strip() and (s!="SALL" or q["page"]==0),"expand scope")
        return
    need(file,"file only")
    if "native" in q:
        need(set(q)<=base|{"member","native","region","annotations"} and q["native"] is True,"native scope")
        table={k:v for k,v in q.items()if k!="member"}
        if 'member' in q:table["members"]=[q["member"]]
        validate_table(table)
        need(len(encode(q).encode())<=490,"short locator")
        return
    need(set(q)==base|{"proof"} and not q["page"] and not q["find"] and s.startswith("F"),"plan target")
    p=q["proof"]
    need(type(p)==dict and type(p.get("mode"))==str and p["mode"] in MODES,"mode")
    need(set(p)<={"mode","tables","abs_tol","alternative","precision"}|OPTIONS[p["mode"]],"unsupported option")
    tables=p.get("tables")
    need(type(tables)==dict and {"source","export"}<=set(tables)<=ROLES and len(tables)<=6,"bound tables")
    for k,t in tables.items():
        validate_table(t)
        if k in ("authority","mandatory"):
            need(t["id"].startswith("S") and p["mode"]=={"authority":"requirements","mandatory":"windows"}[k],"independent scope")
        if k in OUTPUTS:need(t["id"].startswith("F"),"saved output required")
    need(tables["export"]["id"]==s,"scope mismatch")
    for key in ("fields","authority_fields","register_fields","inspect","numeric","coordinates","attributes","seeds","ends","layers"):
        if key in p:need(type(p[key])==list and all(short(v)for v in p[key]),"field list")
    for key in ("require_edges","crossings_from_dxf","require_mandatory"):
        if key in p:need(type(p[key])==bool,"boolean")
    if "source_role" in p:need(p["source_role"] in ("assignment","edges"),"explicit source role")
    if "precision" in p:
        need(type(p["precision"])==dict,"comparison precision")
        for r in p["precision"].values():
            need(type(r)==dict and set(r)=={"value","unit","basis"} and type(r["value"]) in (int,float) and r["value"]>=0
                 and short(r["unit"]) and short(r["basis"]),"precision rule")
    if "abs_tol" in p:need(type(p['abs_tol']) in (int,float) and p["abs_tol"]>=0,"absolute tolerance")
    if 'alternative' in p:
        a=p['alternative']
        need(type(a)==dict and set(a)=={'id','field','value','reason'} and short(a["id"]) and
             a['field'] in ('intensity','factor','force','width','start','end','rate','capacity','demand','x','span') and
             type(a["value"]) in (float,int) and short(a['reason']) and len(a['reason'])>=8,'single sensitivity')
    need(len(encode(q).encode())<=3500,"plan byte limit")

def validate_table(t):
    need(type(t)==dict and set(t)<=TABLE and type(t.get("id"))==str and re.fullmatch(r"S[0-9]{1,3}|F[0-9]{1,2}",t["id"]),"ID, never a path")
    for field in ("exact","text","native","annotations"):
        if field in t:need(type(t[field])==bool,"switch")
    for field in ("find","where","region","annotations","handles"):
        if field in t:need(t.get("native"),"native filter only")
    need(not(t.get("text") and t.get("native")),"reader")
    if "members" in t:
        need(type(t["members"])==list and len(t["members"])<=2 and all(path_ok(m) and all(a and not a.startswith('.') for a in m.split('/'))for m in t["members"]),"archive member")
    if "range" in t:
        r=t["range"];need(type(r)==list and len(r)==2 and all(type(i)==int for i in r) and 1<=r[0]<=r[1]<=100000,"selected data rows")
    if "header" in t:need(type(t['header'])==int and 1<=t['header']<=2000,"header")
    if "page" in t:need(type(t['page'])==int and 0<=t['page']<=2000,"page")
    for key in ("units","where","columns"):
        if key in t:need(type(t[key])==dict,"mapping")
    if 'columns' in t:need(all(short(v)for v in t['columns'].values()),"column")
    if 'region' in t:
        r=t['region'];need(type(r)==list and len(r)==4 and all(type(x)in(int,float)and 0<=x<=1 for x in r)
                and r[2]*r[3]>0 and r[0]+r[2]<=1 and r[1]+r[3]<=1,"region")
    if 'path' in t:need(type(t['path'])==list and all(short(k) or type(k)==int and k>=0 for k in t['path']),"JSON keys")
