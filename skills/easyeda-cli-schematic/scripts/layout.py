"""Deterministic layout from a pin netlist, symbol library and functional groups."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from fnmatch import fnmatchcase
import math
from pathlib import Path
import re

from circuit_input import read_json, symbol_pins
from read_eda import api_point, json_write


PAPER = {"A4": (1170,825), "A3": (1655,1170)}
OUT = {0:(-1,0), 90:(0,1), 180:(1,0), 270:(0,-1)}
POWER = re.compile(r"^(GND|AGND|DGND|PGND|VCC|VSS|3V3|5V|1V8|VDD.*|.*_GND|.*_VIN)$", re.I)


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    r: float
    d: float

    @property
    def w(self): return self.r-self.x

    @property
    def h(self): return self.d-self.y

    def pad(self,pad):
        return Rect(self.x-pad,self.y-pad,self.r+pad,self.d+pad)

    def at(self,point):
        x,y=point
        return Rect(self.x+x,self.y+y,self.r+x,self.d+y)

    def arr(self): return [self.x,self.y,self.r,self.d]

    def overlaps(self,r):
        return self.x<r.r and r.x<self.r and self.y<r.d and r.y<self.d

    def contains(self,p):
        return self.x<=p[0]<=self.r and self.y<=p[1]<=self.d


def bounds(points):
    return Rect(min(x for x,_ in points),min(y for _,y in points),
                max(x for x,_ in points),max(y for _,y in points))


def plus(a,b): return a[0]+b[0],a[1]+b[1]


def down(body,x="x",y="y"):
    a,b=api_point(body,x,y)
    return a,-b


def checked_keys(m, expected, label):
    if set(m)-set(expected):
        raise ValueError(f"{label}: unknown fields {sorted(set(m)-set(expected))}")


def validate(data,catalog):
    checked_keys(data,("schema","project","parts"),"circuit")
    if data.get("schema")!=1 or catalog.get("schema")!=1 or not data.get("parts"):
        raise ValueError("unsupported or empty input schema")
    ds=catalog["documents"]
    refs=set()
    cases={}
    for part in data["parts"]:
        checked_keys(part,("ref","mpn","value","units","nets","nc"),"part")
        ref=part["ref"]
        if not ref or ref in refs or not part["units"]:
            raise ValueError(f"{ref}: missing or repeated component/unit")
        refs.add(ref)
        counts=Counter()
        for u in part["units"]:
            checked_keys(u,("device","symbol","footprint","unit"),f"{ref} unit")
            for key,typ in (("symbol","SYMBOL"),("device","DEVICE"),("footprint","FOOTPRINT")):
                v=u.get(key)
                if (v or key!="footprint") and (v not in ds or ds[v]["type"]!=typ):
                    raise ValueError(f"{ref}: invalid {key} document")
            rows=ds[u["symbol"]]["rows"]
            if not any(k=="PART" and i==u["unit"] for k,i,_ in rows):
                raise ValueError(f"{ref}: symbol unit {u['unit']} does not exist")
            counts.update(symbol_pins(rows,u["unit"]).keys())
        nets=part["nets"]
        nc=part["nc"]
        if len(set(nc))!=len(nc) or set(nets)&set(nc):
            raise ValueError(f"{ref}: duplicate NC or connected NC")
        for pin in set(nets)|set(nc):
            if counts[pin]!=1:
                raise ValueError(f"{ref}.{pin}: expected one symbol terminal, got {counts[pin]}")
        for n in set(nets.values()):
            if not isinstance(n,str) or not n.strip() or n != n.strip():
                raise ValueError(f"{ref}: invalid net name {n!r}")
            v=cases.setdefault(n.casefold(),n)
            if v!=n:
                raise ValueError(f"distinct nets differ only by case: {v!r}, {n!r}")


def functional_groups(parts,spec):
    """User picks functional anchors, non-anchor parts follow the signal graph."""
    refs={p["ref"] for p in parts}
    names={}
    owner={}
    patterns={}
    net_refs=defaultdict(set)
    for p in parts:
        for net in set(p["nets"].values()):
            net_refs[net].add(p["ref"])
    for g in spec:
        checked_keys(g,("id","title","anchors","net_patterns"),"functional group")
        key=g["id"]
        anchors=g.get("anchors",[])
        domain=g.get("net_patterns",[])
        if not key or key=="unassigned" or key in names or not g["title"] or not (anchors or domain):
            raise ValueError(f"invalid group {key!r}")
        names[key]=g["title"]
        patterns[key]=domain
        for ref in anchors:
            if ref in owner or ref not in refs:
                raise ValueError(f"unknown or repeated anchor {ref}")
            owner[ref]=key
    graph=defaultdict(Counter)
    for net,ends in sorted(net_refs.items()):
        if len(ends) not in range(2,13) or POWER.fullmatch(net):
            continue
        for a in sorted(ends):
            for b in sorted(ends-{a}):
                graph[a][b]+=1/(len(ends)-1)
    for _ in range(len(refs)):
        updates={}
        for r in sorted(refs-owner.keys()):
            votes=Counter()
            for b,w in graph[r].items():
                if b in owner: votes[owner[b]]+=w
            if votes:
                updates[r]=min(votes,key=lambda g:(-votes[g],g))
        if not updates: break
        owner.update(updates)
    for part in parts:
        if part["ref"] in owner:
            continue
        hits={key for key,rules in patterns.items() for net in part["nets"].values()
              if any(fnmatchcase(net, p) for p in rules)}
        if len(hits)==1:
            owner[part["ref"]]=hits.pop()
    if refs-owner.keys():
        names["unassigned"]="共享电源及未归类器件 / Shared rails and unassigned"
        owner.update((r,"unassigned") for r in refs-owner.keys())
    return names,owner


def round_up(x,grid):
    return math.ceil(x/grid)*grid


def describe(part,unit,docs,opt):
    rows=docs[unit["symbol"]]["rows"]
    pp=symbol_pins(rows,unit["unit"])
    dims=next(b.get("BBOX") for k,i,b in rows if k=="PART" and i==unit["unit"])
    hull=[]
    if dims and len(dims)==4:
        hull.extend([(dims[0],-dims[1]),(dims[2],-dims[3])])
    pins=[]
    safe_title=part["ref"]+(" / "+unit["unit"].rsplit(".",1)[-1] if len(part["units"])>1 else "")
    caption=(part["value"] or part["mpn"])[:42]
    for no,(pid,b) in sorted(pp.items()):
        x,y=down(b)
        o=OUT.get(int(b.get("rotation") or 0)%360)
        if o is None: raise ValueError(f"{part['ref']}.{no}: non-orthogonal symbol pin")
        hull.append((x,y))
        pins.append({"pin":no,"id":pid,"at":(x,y),"dir":o,"net":part["nets"].get(no),
                     "nc":no in part["nc"]})
    body=bounds(hull or [(-12,-7),(12,7)]).pad(2)
    # For fine-pitch pins fit labels in the actual gap rather than hiding touches.
    pitch=opt["label_size"]
    for o in OUT.values():
        values=sorted({p["at"][1 if o[0] else 0] for p in pins if p["dir"]==o and p["net"]})
        for x,y in zip(values,values[1:]):
            pitch=min(pitch,max(3,y-x-1.4))
    frame=list(hull or [(-12,-7),(12,7)])
    for p in pins:
        o=p["dir"]
        if p["net"]:
            size=round_up(max(opt["stub"],(len(p["net"])*.66*pitch+9)),opt["grid"])
            end=plus(p["at"],(o[0]*size,o[1]*size))
            p["end"]=end
            size2=max(3,pitch)
            p["text"]=[(p["at"][0]+end[0])/2,(p["at"][1]+end[1])/2]
            p["size"]=size2
            frame.append(end)
        if p["nc"]:frame.append(plus(p["at"],(o[0]*4,o[1]*4)))
    frame.extend([(body.x,body.y-15),(body.x+max(len(safe_title),len(caption))*5,body.d+13)])
    area=bounds(frame).pad(opt["clearance"])
    return {**unit,"ref":part["ref"],"caption":caption,"title":safe_title,"pins":pins,"body":body.arr(),
            "reserved":area.arr(),"width":round_up(area.w,opt["grid"]),"height":round_up(area.h,opt["grid"])}


def intersects(a,b,c,d,pad=0.):
    return (min(a[0],b[0])-pad<=max(c[0],d[0]) and min(c[0],d[0])-pad<=max(a[0],b[0])
            and min(a[1],b[1])-pad<=max(c[1],d[1]) and min(c[1],d[1])-pad<=max(a[1],b[1]))


def pair_paths(a,b,step):
    ax,ay=a
    bx,by=b
    yield [a,(bx,ay),b]
    yield [a,(ax,by),b]
    for s in (step,step*2,step*4,step*8):
        for x in (min(ax,bx)-s, max(ax,bx)+s, (ax+bx)/2):
            yield [a,(x,ay),(x,by),b]
        for y in (min(ay,by)-s, max(ay,by)+s, (ay+by)/2):
            yield [a,(ax,y),(bx,y),b]


def tidy(points):
    r=[]
    for p in points:
        if r and r[-1]==p:continue
        if len(r)>1 and (r[-2][0]==r[-1][0]==p[0] or r[-2][1]==r[-1][1]==p[1]):
            x,y=r[-2],r[-1]
            if ((x[0]-y[0])*(p[0]-y[0])+(x[1]-y[1])*(p[1]-y[1]))<=0:
                r.pop()
        r.append(p)
    return r


def stitch(page,counts,opt):
    # Directly connect short private two-terminal nets where a clear path exists.
    by=defaultdict(list)
    routes=[]
    bodies=[]
    for block in page["blocks"]:
        for a in block["units"]:
            rect=Rect(*a["reserved"])
            bodies.append((a["id"],rect))
            for p in a["pins"]:
                if p.get("net"):
                    wire={"net":p["net"],"pin_ids":[[a["ref"],p["pin"]]],"points":[p["at"],p["end"]],
                          "label":p["text"],"size":p["size"],"rotation":90 if p["dir"][1] else 0}
                    body=(a["id"],block["group"],wire)
                    by[p["net"]].append(body)
                    routes.append(body)
    used=set()
    count=0
    for net, ns in sorted(by.items()):
        if counts[net]!=2 or len(ns)!=2 or POWER.fullmatch(net) or ns[0][1]!=ns[1][1]:
            continue
        (a,_,wa),(b,_,wb)=ns
        if a==b:
            continue
        # The guides start at distinct pin-stub tails.
        p,q=wa["points"][-1],wb["points"][-1]
        if sum(abs(p[i]-q[i]) for i in (0,1))>opt["local_limit"]:
            continue
        hull=next(Rect(*bl["frame"]).pad(-2) for bl in page["blocks"] if bl["group"]==ns[0][1]
                  and any(t["id"]==a for t in bl["units"]))
        if not hull.contains(q):
            continue
        def clear(r):
            for x,y in zip(r,r[1:]):
                if not hull.contains(x) or not hull.contains(y):
                    return False
                for i,rect in bodies:
                    if i in (a,b):continue
                    if intersects(x,y,(rect.x,rect.y),(rect.r,rect.d)):
                        return False
                for i,_,w in routes:
                    if w is wa or w is wb or id(w) in used:
                        continue
                    if any(intersects(x,y,c,d,1) for c,d in zip(w["points"],w["points"][1:])):
                        return False
            return True
        for guide in pair_paths(p,q,opt["grid"]):
            mid=tidy(guide)
            if len(mid)<2: continue
            # Do not turn back into either device's reserved cell.
            da=(mid[1][0]-p[0],mid[1][1]-p[1])
            db=(mid[-2][0]-q[0],mid[-2][1]-q[1])
            na=(p[0]-wa["points"][0][0],p[1]-wa["points"][0][1])
            nb=(q[0]-wb["points"][0][0],q[1]-wb["points"][0][1])
            if sum(i*j for i,j in zip(da,na))<0 or sum(i*j for i,j in zip(db,nb))<0:continue
            if not clear(mid):continue
            joined={"net":net,"pin_ids":wa["pin_ids"]+wb["pin_ids"],
                    "points":tidy([wa["points"][0],*mid,wb["points"][0]]),"label":None,
                    "size":wa["size"],"rotation":0}
            routes.append((a,ns[0][1],joined))
            used.update((id(wa),id(wb)))
            count+=1
            break
    page["wires"]=[w for _,_,w in routes if id(w) not in used]
    page["local_wires"]=count


def plan(data,catalog,rules):
    validate(data,catalog)
    checked_keys(rules,("paper","groups","margin","grid","clearance","gap","stub","label_size","local_limit"),"layout rules")
    opt={"paper":"A3","margin":28,"grid":5,"clearance":10,"gap":12,"stub":28,"label_size":7,"local_limit":250,**rules}
    if opt["paper"] not in PAPER:
        raise ValueError("paper must be A3 or A4")
    w,h=PAPER[opt["paper"]]
    if any(not isinstance(opt[k],(int,float)) or not math.isfinite(opt[k]) or opt[k]<=0
           for k in ("margin","grid","clearance","gap","stub","label_size","local_limit")):
        raise ValueError("layout spacing must be positive and finite")
    m=opt["margin"]
    usable=w-2*m-24
    spacing=opt["gap"]+opt["grid"]
    orders,owner=functional_groups(data["parts"],opt.get("groups",[]))
    grouped=defaultdict(list)
    ds=catalog["documents"]
    for comp in data["parts"]:
        for unit in comp["units"]:
            d=describe(comp,unit,ds,opt)
            grouped[owner[comp["ref"]]].append(d)
    grouped = {k:v for k,v in grouped.items() if v}
    networks=Counter(n for c in data["parts"] for n in c["nets"].values())
    pages=[]
    def new():
        p={"name":f"P{len(pages)+1:02d}","blocks":[],"width":w,"height":h}
        pages.append(p)
        return p
    page=new()
    y=m
    for key,title in orders.items():
        if key not in grouped:continue
        rows=[]
        for d in sorted(grouped[key],key=lambda a:(-a["height"],-a["width"],a["ref"],a["unit"])):
            if d["width"]>usable or d["height"]>h-2*m-115:
                raise ValueError(f"{d['ref']} / {d['unit']} will not fit {opt['paper']}")
            for row in rows:
                if row[1]+spacing+d["width"] <= usable:
                    row[0].append(d)
                    row[1]+=spacing+d["width"]
                    break
            else: rows.append([[d],d["width"],d["height"]])
        pos=0
        while pos<len(rows):
            if y+42+rows[pos][2]>h-109:
                page=new()
                y=m
            block={"group":key,"title":title+("（续）" if pos else ""),"units":[]}
            start=y
            y+=30
            used_w=0
            while pos<len(rows):
                row,width,height=rows[pos]
                if y+height+12>h-109:break
                x=m+12
                for unit in row:
                    lr=Rect(*unit["reserved"])
                    p=(round_up(x-lr.x,opt["grid"]),round_up(y-lr.y,opt["grid"]))
                    unit["at"]=list(p)
                    for k in ("body","reserved"):unit[k]=Rect(*unit[k]).at(p).arr()
                    unit["id"]=unit["ref"]+"/"+unit["unit"]
                    for pin in unit["pins"]:
                        pin["at"]=plus(pin["at"],p)
                        if pin["net"]:
                            pin["end"]=plus(pin["end"],p)
                            pin["text"]=plus(pin["text"],p)
                    block["units"].append(unit)
                    x+=unit["width"]+spacing
                used_w=max(used_w,x-spacing)
                y+=height+spacing
                pos+=1
            if not block["units"]:raise ValueError("row does not fit page")
            block["frame"]=[m,start,min(w-m,max(m+200,used_w+8)),y-opt["gap"]+9]
            page["blocks"].append(block)
            y+=14
    all_pins={}
    for page in pages:
        stitch(page,networks,opt)
        cells=[Rect(*u["reserved"]) for b in page["blocks"] for u in b["units"]]
        if any(a.overlaps(b) for i,a in enumerate(cells) for b in cells[i+1:]):
            raise ValueError(f"{page['name']}: overlapping symbol reservations")
        for block in page["blocks"]:
            enclosure=Rect(*block["frame"])
            if enclosure.r>w-m+1 or enclosure.d>h-80:
                raise ValueError(f"{page['name']}: outside the drawing area")
            for u in block["units"]:
                box=Rect(*u["reserved"])
                if not enclosure.contains((box.x,box.y)) or not enclosure.contains((box.r,box.d)):
                    raise ValueError(f"{u['ref']} outside its functional frame")
        audit_routes(page)
        for wire in page["wires"]:
            for ref,pin in wire["pin_ids"]:
                key=ref,pin
                if key in all_pins:
                    raise ValueError(f"multiple routes for {ref}.{pin}")
                all_pins[key]=wire["net"]
    expected={(p["ref"],i):n for p in data["parts"] for i,n in p["nets"].items()}
    if all_pins!=expected:
        raise ValueError("planned pin assignments do not match electrical input")
    return {"schema":1,"project":data["project"],"paper":opt["paper"],"pages":pages,
            "parts":len(data["parts"]),"connected_pins":len(expected),
            "local_wires":sum(p["local_wires"] for p in pages)}


def audit_routes(page):
    pin_sites={(u["ref"],p["pin"]):p["at"] for b in page["blocks"]
               for u in b["units"] for p in u["pins"] if p["net"]}
    segments=[]
    for wire in page["wires"]:
        path=wire["points"]
        for key in wire["pin_ids"]:
            if pin_sites[tuple(key)] not in (path[0],path[-1]):
                raise ValueError(f"{page['name']}: wire endpoint does not reach {'.'.join(key)}")
        for a,b in zip(path,path[1:]):
            if a==b or (a[0]!=b[0] and a[1]!=b[1]):
                raise ValueError(f"{page['name']}: invalid orthogonal segment {a}, {b}")
            for name,c,d in segments:
                if name!=wire["net"] and intersects(a,b,c,d):
                    raise ValueError(f"{page['name']}: paths collide ({name}, {wire['net']}) at {a}, {b}")
            segments.append((wire["net"],a,b))


def main():
    p=argparse.ArgumentParser(description="只读电气清单、库和功能分组规则，独立计算原理图版面")
    p.add_argument("circuit",type=Path)
    p.add_argument("--catalog",type=Path,required=True)
    p.add_argument("--rules",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    result=plan(read_json(a.circuit),read_json(a.catalog),read_json(a.rules))
    a.out.parent.mkdir(parents=True,exist_ok=True)
    json_write(a.out,result)
    print(f"{len(result['pages'])} 页，{result['parts']} 个器件，{result['connected_pins']} 个引脚，{result['local_wires']} 条块内直连")


if __name__=="__main__":
    main()
