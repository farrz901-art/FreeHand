"""Send one JSON object on stdin. Screening only. Supply a consistent unit system.
{"mode":"assembly","counts":{"A":2},"rules":{"A":{"bolt":[3,"ea"]}},"actual":[["A","bolt",6,"ea"]]}
{"mode":"select","constraints":{"span":{"low":1,"high":4,"reserve":0.1,"unit":"m"}},"options":[{"id":"B","cost":3,"values":{"span":[2,"m"]}}]}
{"mode":"windows","step":24,"caps":[25,25],"unit":"L","events":[[23,25,40,"L"]]}
{"mode":"proximity","unit":"m","radius":2,"metric":"euclidean","refs":{"a":[0,0]},"boxes":[[[1,1],[2,2]]]}
Counts and rates multiply. Select minimizes supplied cost among feasible options.
Windows split uniform amounts in [start,end) from time 0. Box distance also supports axis (max norm).
"""
import math, json, sys
from collections import defaultdict

def need(ok, reason):
    if not ok:
        raise ValueError(reason)

def number(x):
    need(type(x) in (int,float) and math.isfinite(x), 'finite number required')
    return x

def name(x):
    need(isinstance(x,str) and x.strip(), 'missing label')
    return x

def assembly(x):
    # Rows deliberately keep the parent and unit in the matching key.
    counts, expected, found = {}, {}, defaultdict(float)
    for parent,n in x['counts'].items():
        need(number(n)>=0, 'negative count')
        counts[name(parent)] = n
    need(counts and counts.keys()==x['rules'].keys(), 'need rules for exactly the observed parents')
    for parent,items in x['rules'].items():
        need(items,'empty rule')
        for part,(rate,unit) in items.items():
            need(number(rate)>=0,'negative rate')
            expected[parent,name(part),name(unit)] = rate*counts[parent]
    for parent,part,n,unit in x['actual']:
        found[name(parent),name(part),name(unit)] += number(n)
    def variance(a,b):
        return [dict(key=k,expected=a.get(k),observed=b.get(k)) for k in sorted(a.keys()|b.keys())
                if k not in a or k not in b or not math.isclose(a[k],b[k],rel_tol=1e-10,abs_tol=1e-9)]
    def total(rows):
        out=defaultdict(float)
        for (_,part,u),v in rows.items():
            out[part,u]+=v
        return out
    return dict(by_parent=variance(expected,found),by_part=variance(total(expected),total(found)))

def select(x):
    need(x['constraints'] and x['options'],'empty search')
    viable, rejected=[],{}
    seen=set()
    for opt in x['options']:
        key=name(opt['id'])
        need(key not in seen,'duplicate option')
        seen.add(key)
        misses={}
        for var,bound in x['constraints'].items():
            val,unit=opt['values'][var]
            need(name(unit)==name(bound['unit']),'unit mismatch')
            margins=[]
            if 'low' in bound: margins.append(number(val)-number(bound['low']))
            if 'high' in bound: margins.append(number(bound['high'])-number(val))
            need(margins and number(bound.get('reserve',0))>=0,'invalid bound')
            margin=min(margins)-bound.get('reserve',0)
            if margin<0: misses[var]=margin
        if misses: rejected[key]=misses
        else: viable.append((number(opt['cost']),key))
    return dict(best=min(viable)[1] if viable else None,feasible=len(viable),shortfalls=rejected)

def windows(x):
    # Uniform draw over [a,b), no silent handling of impulses or unbounded windows.
    step=number(x['step'])
    need(step>0 and 0<len(x['caps'])<=10000,'invalid horizon')
    burn=[0.]*len(x['caps'])
    need(x['events'],'no observations')
    for a,b,v,u in x['events']:
        need(name(u)==name(x['unit']),'unit mismatch')
        need(0<=number(a)<number(b)<=step*len(burn),'event outside horizon')
        for i in range(int(a//step),min(len(burn),math.ceil(b/step))):
            burn[i]+=number(v)*(min(b,(i+1)*step)-max(a,i*step))/(b-a)
    need(math.isclose(math.fsum(burn),math.fsum(e[2] for e in x['events']),abs_tol=1e-7),'balance')
    return dict(usage=burn,over=[i for i,(v,c) in enumerate(zip(burn,x['caps'])) if v>number(c)+1e-8])

def proximity(x):
    name(x['unit'])
    r=number(x['radius'])
    need(r>=0 and x['boxes'] and x['refs'],'missing geometry')
    out={}
    for ref,p in x['refs'].items():
        need(len(p) in (2,3),'bad dimension')
        def dist(lo,hi):
            need(len(p)==len(lo)==len(hi) and all(number(a)<=number(b) for a,b in zip(lo,hi)),'invalid bounds')
            delta=[max(a-number(c),0,c-b) for a,b,c in zip(lo,hi,p)]
            return {'euclidean':math.hypot(*delta),'axis':max(delta)}[x.get('metric','euclidean')]
        d=min(dist(*box) for box in x['boxes'])
        out[name(ref)]=dict(distance=d,within=d<=r)
    tol=number(x.get('tolerance',0))
    need(tol>=0,'negative tolerance')
    return dict(nearest=out,reference_conflict=any(math.dist(p,q)>tol for p in x['refs'].values() for q in x['refs'].values()))

def review(x):
    return {'assembly':assembly,'select':select,'windows':windows,'proximity':proximity}[x['mode']](x)

if __name__=='__main__':
    if '--help' in sys.argv: print(__doc__)
    else:
        try: print(json.dumps(review(json.load(sys.stdin)),allow_nan=False))
        except (ValueError,KeyError,TypeError,AttributeError,ArithmeticError) as exc: sys.exit('invalid input '+str(exc))
