"""Scoped independent checks from explicit source values. No default project rules or pass certificate.
Run with a JSON array of rows [{id,kind,basis,...}], or --guide [KIND]. Supply engineering units as named.
Outputs include governing margins, issues and unsupported cases. Cross-check the assumptions against originals.
"""
import argparse
import datetime
import hashlib
import json
import math
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

def require(x):
    if not x:raise ValueError("invalid or incomplete input")

def real(x,minimum=None):
    require(type(x) in (int,float) and math.isfinite(x) and (minimum is None or x>=minimum))
    return x

def positive(x):
    require(real(x)>0)
    return x

def index(rows):
    require(type(rows)==list and rows)
    out={}
    for row in rows:
        k=row["id"]
        require(type(k)==str and k and k not in out)
        out[k]=row
    return out

class Audit:
    def __init__(self,row):
        self.x=row
        self.values={}
        self.problems=[]
        self.checks=0

    def test(self,key,ok,**detail):
        self.checks+=1
        if not ok:self.problems.append(dict(check=key,**detail))

    def margin(self,key,value):
        real(value)
        self.values[key]=value
        self.test(key,value>=0,margin=value)

    def hydraulic(self):
        """piping links [{id,from,to,length_m,diameter_m,darcy,k,flow_m3s}], routes [{id,links,static_m,available_m,min_velocity_m_s,discharge_m3s}]. Directed fixed-flow serial paths, static head signed. Optional nodes with specified net inflows external_m3s, tolerance_m3s."""
        x=self.x
        pipes=index(x["links"])
        losses={};speed={};balance={}
        for k,p in pipes.items():
            d=positive(p["diameter_m"])
            q=positive(p["flow_m3s"])
            v=speed[k]=4*q/(math.pi*d*d)
            losses[k]=(real(p["darcy"],0)*real(p["length_m"],0)/d+real(p["k"],0))*v*v/(2*9.80665)
            for node,flow in [(p["from"],-q),(p["to"],q)]:balance[node]=balance.get(node,0)+flow
        used=set()
        for key,r in index(x["routes"]).items():
            path=r["links"];require(path and len(set(path))==len(path))
            used.update(path)
            for a,b in zip(path,path[1:]):
                self.test(key+".continuity",pipes[a]["to"]==pipes[b]["from"],at=[a,b])
            self.margin(key+".head_m",real(r["available_m"])-real(r["static_m"])-math.fsum(losses[k] for k in path))
            self.margin(key+".speed_m_s",min(speed[k] for k in path)-real(r["min_velocity_m_s"],0))
            self.margin(key+".drain_m3s",real(r["discharge_m3s"],0)-pipes[path[-1]]["flow_m3s"])
        self.test("route_scope",used==set(pipes),missing=sorted(set(pipes)-used))
        self.values["node_continuity"]="checked_given_external_flows" if "external_m3s" in x else "unverified_no_external_flows"
        if "external_m3s" in x:
            for k in balance.keys()|x["external_m3s"].keys():
                self.margin(k+".balance",real(x["tolerance_m3s"],0)-abs(balance.get(k,0)+real(x["external_m3s"].get(k,0))))
        self.values["loss_m"]=losses

    def lifecycle(self):
        """capacity_kw per unit, units (integer), bins [{id,h,load_kw,online,kw_per_unit,aux_kw,evap_m3_h,drift_m3_h,cycles}], hours, water_limit_m3, kwh_rate, annual_kw_rate, annual_fixed, base_annual, capital, discount, years, min_npv. Equal machines at minimum dispatch count, supplied operating rates, end-year flat annual cash flows."""
        x=self.x
        capacity=positive(x["capacity_kw"])
        require(type(x["units"])==int and x["units"]>0)
        hours=water=kwh=peak=0
        for k,b in index(x["bins"]).items():
            h=positive(b["h"]);hours+=h
            n=math.ceil(real(b["load_kw"],0)/capacity)
            self.test(k+".dispatch",n==b["online"] and n<=x["units"],required=n)
            evap=real(b["evap_m3_h"],0);drift=real(b["drift_m3_h"],0)
            purge=max(0,evap/positive(real(b["cycles"])-1)-drift)
            water+=(evap+drift+purge)*h
            kw=n*real(b["kw_per_unit"],0)+real(b["aux_kw"],0)
            peak=max(peak,kw)
            kwh+=kw*h
        self.test("duration",math.isclose(hours,positive(x["hours"]),rel_tol=1e-10))
        self.margin("water_m3",real(x["water_limit_m3"],0)-water)
        annual=kwh*real(x["kwh_rate"],0)+peak*real(x["annual_kw_rate"],0)+real(x["annual_fixed"])
        years=x["years"];require(type(years)==int and 0<years<=300)
        r=real(x["discount"],0)
        npv=(real(x["base_annual"])-annual)*math.fsum((1+r)**-i for i in range(1,years+1))-real(x["capital"])
        self.margin("npv",npv-real(x["min_npv"]))
        self.values.update(usage_m3=water,kwh=kwh,peak_kw=peak,annual=annual,net_present=npv)

    def structure(self):
        """stages [{id,span_m,left_m,right_m,loads:[{id,kn,x_m}],cases:[{id,factors:{load_id:factor},reactions_kn:[L,R],capacity_kn,min_width_m,width_m}],tol_kn}]. Signed point loads on two simple supports with overhangs. Each case specifies every load, including zeros. Optional required_edges and edges as directed pairs, limit_pitch_m and pitch_m."""
        worst=None
        for k,s in index(self.x["stages"]).items():
            a,b=real(s["left_m"],0),real(s["right_m"],0)
            require(a<b<=positive(s["span_m"]))
            loads=index(s["loads"])
            for cid,c in index(s["cases"]).items():
                key=k+"."+cid
                require(set(c["factors"])==set(loads))
                forces=[(real(p["kn"])*real(c["factors"][i]),real(p["x_m"],0)) for i,p in loads.items()]
                require(all(v<=s["span_m"] for _,v in forces))
                right=math.fsum(w*(pos-a) for w,pos in forces)/(b-a)
                left=math.fsum(w for w,_ in forces)-right
                L,R=map(real,c["reactions_kn"])
                self.margin(key+".equilibrium_kn",real(s["tol_kn"],0)-max(abs(left-L),abs(right-R)))
                margin=real(c["capacity_kn"],0)-max(abs(left),abs(right))
                self.margin(key+".capacity_kn",margin)
                self.margin(key+".width_m",real(c["width_m"],0)-real(c["min_width_m"],0))
                if worst is None or margin<worst[0]:worst=[margin,key,left,right]
                if "limit_pitch_m" in c:self.margin(key+".spacing_m",positive(c["limit_pitch_m"])-positive(c["pitch_m"]))
            if "required_edges" in s:
                for edge in s["required_edges"]:self.test(k+".path",edge in s["edges"],edge=edge)
        self.values["controlling"]=worst

    def electrical(self):
        """current_a, length_km (one way), voltage_v (line), phases (1 or 3), pf (lagging), max_drop_pct, chosen, options [{id,r_ohm_km,x_ohm_km,ampacity_a,parallel,factors:[...],eligible,cost}]. Balanced circuits, same conductor in return, same material per option."""
        x=self.x
        i=positive(x["current_a"]);pf=real(x["pf"],0)
        require(0<pf<=1 and x["phases"] in (1,3))
        root=math.sqrt(3) if x["phases"]==3 else 2
        feasible={}
        for k,o in index(x["options"]).items():
            n=o["parallel"];require(type(n)==int and n>0 and o["factors"])
            amps=n*positive(o["ampacity_a"])*math.prod(positive(q) for q in o["factors"])
            z=real(o["r_ohm_km"],0)*pf+real(o["x_ohm_km"],0)*math.sqrt(1-pf**2)
            pct=100*root*z*i*real(x["length_km"],0)/n/positive(x["voltage_v"])
            m=real(x["max_drop_pct"],0)-pct
            self.values[k]=dict(amp_margin=amps-i,drop_margin_pct=m,eligible=o["eligible"])
            if amps>=i and m>=0 and o["eligible"] is True:feasible[k]=real(o["cost"],0)
        chosen=x["chosen"]
        self.test("qualification",chosen in feasible)
        if feasible:self.test("cost",feasible.get(chosen)==min(feasible.values()),min_cost=min(feasible.values()))

    def takeoff(self):
        """required and exported lists of {id,zone,installation,items:{part:count}}. catalogue {part:{allowed:[installation],requires:{accessory:count},tiers:[[minimum,price],...]}}. Per-item volume tiers, amount, rounding (part/line per part, entry per object-part, or total), decimals. Decimal prices, no tax."""
        x=self.x
        a=index(x["required"]);b=index(x["exported"])
        self.test("coverage",set(a)==set(b),difference=sorted(a.keys()^b.keys()))
        quantities={}
        for k,row in b.items():
            if k in a:
                for f in ("zone","installation","items"):self.test(k+"."+f,row[f]==a[k][f])
            extras={}
            require(row["items"])
            for part,n in row["items"].items():
                require(type(n)==int and n>0)
                item=x["catalogue"][part]
                self.test(k+".install",row["installation"] in item["allowed"],part=part)
                for acc,qty in item["requires"].items():extras[acc]=extras.get(acc,0)+n*positive(qty)
                quantities[part]=quantities.get(part,0)+n
            for acc,qty in extras.items():self.test(k+".accessory",row["items"].get(acc,0)>=qty,part=acc,required=qty)
        require(x["rounding"] in ("line","total","part","entry") and type(x["decimals"])==int and 0<=x["decimals"]<=6)
        unit=Decimal(1).scaleb(-x["decimals"])
        price=lambda v:Decimal(str(v).replace(",",""))
        rounded=lambda v:v.quantize(unit,rounding=ROUND_HALF_UP)
        amounts=[]; rates={}
        for part,n in quantities.items():
            tiers=x["catalogue"][part]["tiers"]
            require(len({t[0] for t in tiers})==len(tiers))
            _,p=max((real(i,0),price(v)) for i,v in tiers if i<=n)
            rates[part]=p;amounts.append(p*n)
        total=rounded(sum(amounts));lines=sum(map(rounded,amounts))
        entries=sum(rounded(rates[part]*n) for row in x["exported"] for part,n in row["items"].items())
        self.values.update(line=str(lines),part=str(lines),entry=str(entries),total=str(total),
                           rounding_scope="line/part per aggregated part, entry per exported object-part, total at end. Tiers on total quantities.")
        self.test("amount",price(x["amount"])=={"line":lines,"part":lines,"entry":entries,"total":total}[x["rounding"]])

    def records(self):
        """source and actual lists with stable id, arbitrary fields, optional nested conditions. fields ordered list of keys to compare; optional unique_sets lists of keys with order-insensitive values; timestamps use ISO timezone; seconds can compare duration units via prior normalization. Missing evidence remains unresolved. Optional rules [{id,when:{...},requires:{...}}], as_of and max_age_s for observed_at."""
        x=self.x
        src=index(x["source"]);out=index(x["actual"])
        keys=x["fields"];require(keys and len(keys)==len(set(keys)))
        self.test("coverage",out.keys()==src.keys(),difference=sorted(out.keys()^src.keys()))
        def time(value):
            t=datetime.datetime.fromisoformat(value)
            require(t.utcoffset() is not None)
            return t.timestamp()
        def typed(v):
            if isinstance(v,dict):return ("dict",tuple(sorted((k,typed(t)) for k,t in v.items())))
            if isinstance(v,list):return ("list",tuple(typed(t) for t in v))
            return ("bool" if type(v)==bool else "value",v)
        def normalize(key,value):
            if key in x.get("unique_sets",[]):
                require(isinstance(value,list) and len(set(value))==len(value))
                return sorted(value)
            if key in x.get("timestamps",[]):return time(value)
            if key in x.get("durations",[]):return real(value["value"],0)*{"s":1,"min":60,"h":3600}[value["unit"]]
            return value
        for k in sorted(src.keys()&out.keys()):
            a,b=src[k],out[k]
            for key in keys:
                self.test(k+"."+key,key in a and key in b and a[key] is not None and
                          typed(normalize(key,a[key]))==typed(normalize(key,b[key])))
            for rule in x.get("rules",[]):
                require(rule["when"] and rule["requires"])
                for f in rule["when"]:self.test(k+".applicability",f in a,field=f)
                if all(f in a and typed(a[f])==typed(v) for f,v in rule["when"].items()):
                    for f,v in rule["requires"].items():
                        self.test(k+"."+rule["id"],f in b and typed(b[f])==typed(v),field=f)
            if "max_age_s" in x:
                self.test(k+".fresh",0<=time(x["as_of"])-time(b["observed_at"])<=real(x["max_age_s"],0))

    def boundary(self):
        """polygon [[x,y],...] simple, objects [{id,points:[[x,y],...],min_distance, optional available_height,required_height}]. Check entire polyline, including crossings of concave edges. Use consistent local units. Polygon boundary touch allowed at zero clearance. Close footprints explicitly."""
        poly=self.x["polygon"];require(len(poly)>=3)
        edges=list(zip(poly,poly[1:]+poly[:1]))
        def sub(a,b):return (real(a[0])-real(b[0]),real(a[1])-real(b[1]))
        def cross(a,b):return a[0]*b[1]-a[1]*b[0]
        def dist(p,a,b):
            u=sub(b,a);v=sub(p,a)
            d=u[0]**2+u[1]**2
            t=max(0,min(1,(v[0]*u[0]+v[1]*u[1])/d)) if d else 0
            return math.hypot(v[0]-t*u[0],v[1]-t*u[1])
        def signed(p):
            d=min(dist(p,a,b) for a,b in edges)
            inside=sum((a[1]>p[1])!=(b[1]>p[1]) and p[0]<(b[0]-a[0])*(p[1]-a[1])/(b[1]-a[1])+a[0] for a,b in edges)%2
            return d if inside else -d
        for k,r in index(self.x["objects"]).items():
            points=r["points"];require(points)
            minimum=min(map(signed,points))
            length=0
            for a,b in zip(points,points[1:]):
                u=sub(b,a);splits={0,1}
                for c,d in edges:
                    v=sub(d,c);den=cross(u,v)
                    minimum=min(minimum,dist(c,a,b))
                    if den:
                        t=cross(sub(c,a),v)/den;w=cross(sub(c,a),u)/den
                        if 0<=t<=1 and 0<=w<=1:splits.add(t);minimum=min(minimum,0)
                ordered=sorted(splits)
                for l,h in zip(ordered,ordered[1:]):
                    p=[a[i]+u[i]*(l+h)/2 for i in (0,1)]
                    m=signed(p)
                    if m<0:length+=(h-l)*math.hypot(*u)
                    minimum=min(minimum,m)
            self.margin(k+".clearance",minimum-real(r["min_distance"],0))
            self.values[k+".outside_length"]=length
            if "required_height" in r:self.margin(k+".height",real(r["available_height"])-positive(r["required_height"]))

    def options(self):
        """candidates [{id,cost,margins:{name:number}}], controls [required names], chosen. All margins must be nonnegative, equivalent feasible minima permitted."""
        x=self.x;require(x["controls"])
        feasible={}
        for k,r in index(x["candidates"]).items():
            margins={n:real(r["margins"][n]) for n in x["controls"]}
            self.values[k]=min(margins,key=margins.get)
            if min(margins.values())>=0:feasible[k]=real(r["cost"])
        self.test("feasible",x["chosen"] in feasible)
        if feasible:self.test("ranking",feasible.get(x["chosen"])==min(feasible.values()),minimum=min(feasible.values()))

METHODS={k:v for k,v in vars(Audit).items() if not k.startswith("_") and k not in ("margin","test")}
def run(rows):
    checks=[]
    for k,r in index(rows).items():
        a=Audit(r)
        try:
            require(isinstance(r["basis"],str) and r["basis"].strip())
            METHODS[r["kind"]](a)
            require(a.checks)
            status="review" if a.problems else "consistent_in_scope"
        except (KeyError,TypeError,ValueError,ArithmeticError,IndexError,AttributeError) as exc:
            status="incomplete"
            a.problems.append({"unsupported":type(exc).__name__})
        checks.append(dict(id=k,status=status,tests=a.checks,issues=a.problems[:20],issue_count=len(a.problems),values=a.values))
    return checks

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--guide",nargs="?",const="all",choices=["all",*METHODS])
    p.add_argument("file",nargs="?",type=Path)
    args=p.parse_args()
    if args.guide:
        for k,m in METHODS.items():
            if args.guide in (k,"all"):print(k,m.__doc__)
    elif args.file:
        raw=args.file.read_bytes()
        print(json.dumps(dict(input_sha256=hashlib.sha256(raw).hexdigest(),
            scope="supplied values only, verify source applicability and actual file independently",
            checks=run(json.loads(raw))),ensure_ascii=False,allow_nan=False))
    else:p.print_help()
