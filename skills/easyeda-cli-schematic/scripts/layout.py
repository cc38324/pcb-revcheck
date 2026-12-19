"""Deterministic layout from a pin netlist, symbol library and functional groups."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from fnmatch import fnmatchcase
import math
from pathlib import Path
import re

from circuit_input import read_json, symbol_pins
from cells import GROUND, assemble
from geometry import (Rect, blockers, bounds, intersects, move_unit, move_wire, obstruction, paths,
                      plus, round_up, segments, simple_path)
from read_eda import json_write
from symbol_ink import OUT,outline,pin_points


PAPER = {"A4": (1170,825), "A3": (1655,1170)}
POWER = re.compile(r"^(GND|AGND|DGND|PGND|VCC.*|VSS.*|\+?\d+V\d*|VDD.*|VDDA.*|VTT_.*|VREF_.*|.*_GND|.*_VIN)$", re.I)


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
        checked_keys(g,("id","title","anchors","members","unit_members","net_patterns","new_page","note","supply_nets"),"functional group")
        key=g["id"]
        anchors=g.get("anchors",[])
        domain=g.get("net_patterns",[])
        if not key or key=="unassigned" or key in names or not g["title"] or not (
                anchors or domain or g.get("unit_members")):
            raise ValueError(f"invalid group {key!r}")
        names[key]=g["title"]
        patterns[key]=domain
        for ref in [*anchors,*g.get("members",[])]:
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


def describe(part,unit,docs,opt,rotation=0,mirror=False):
    rows=docs[unit["symbol"]]["rows"]
    pp=symbol_pins(rows,unit["unit"])
    glyph=outline(rows,unit['unit'],rotation,mirror)
    hull=[(glyph[0],glyph[1]),(glyph[2],glyph[3])] if glyph else []
    pins=[]
    safe_title=part["ref"]+(" / "+unit["unit"].rsplit(".",1)[-1] if len(part["units"])>1 else "")
    caption=(part["value"] or part["mpn"])[:42]
    for no,(pid,b) in sorted(pp.items()):
        try: tip,side,stem=pin_points(b,rotation,mirror)
        except ValueError as exc: raise ValueError(f"{part['ref']}.{no}: {exc}") from exc
        hull.extend((tip,stem))
        pins.append({"pin":no,"id":pid,"at":tip,"stem":stem,"dir":side,"net":part["nets"].get(no),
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
    tx=body.r+5 if rotation%180 else body.x
    ym=(body.y+body.d)/2
    t0=(tx,ym-6) if rotation%180 else (tx,body.y-7)
    t1=(tx,ym+5) if rotation%180 else (tx,body.d+4)
    ink=bounds([(body.x,body.y),(body.r,body.d),(tx,t0[1]-8),
                (tx+max(len(safe_title),len(caption))*5,t1[1]+9)])
    frame.extend([(ink.x,ink.y),(ink.r,ink.d)])
    area=bounds(frame).pad(opt["clearance"])
    return {**unit,"ref":part["ref"],"id":part["ref"]+"/"+unit["unit"],"rotation":rotation,"mirror":mirror,"glyph":glyph,
            "caption":caption,"title":safe_title,"pins":pins,"body":body.arr(),"tag_at":t0,"value_at":t1,
            "ink":ink.arr(),"reserved":area.arr()}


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
    # Opportunistic clean joins only after real local circuits are already placed.
    by=defaultdict(list)
    routes=[]
    bodies=[]
    keepout=list(blockers(u for b in page['blocks'] for u in b['units']))
    for block in page["blocks"]:
        for ids,rect,wires,mode in block.pop("_cells"):
            bodies.append((ids,Rect(*rect)))
            for wire in wires:
                entry=(ids,block["group"],wire)
                if mode=="single" and len(wire["pin_ids"])==1 and not wire.get("flag") and len(wire["points"])==2:
                    by[wire["net"]].append(entry)
                routes.append(entry)
    used=set()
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
                  and any(t["id"] in a for t in bl["units"]))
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
                    if any(intersects(x,y,c,d,1) for c,d in segments(w)):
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
            points=tidy([wa["points"][0],*mid,wb["points"][0]])
            contacts=set(map(tuple,wa['pin_ids']+wb['pin_ids']))
            if not simple_path(points) or any(obstruction(x,y,contacts,keepout) for x,y in zip(points,points[1:])):
                continue
            joined={"net":net,"pin_ids":wa["pin_ids"]+wb["pin_ids"],
                    "points":points,"label":None,
                    "size":wa["size"],"rotation":0}
            routes.append((a,ns[0][1],joined))
            used.update((id(wa),id(wb)))
            break
    page["wires"]=[w for _,_,w in routes if id(w) not in used]
    page["local_wires"]=sum(len(w["pin_ids"])>1 for w in page["wires"])
    page["visible_labels"]=sum(w["label"] is not None for w in page["wires"])
    page["power_flags"]=sum("flag" in w for w in page["wires"])


def pack_function_rows(page, spec, opt):
    """Position complete groups in named rows. Never split or discard a circuit."""
    checked_keys(spec, ("rows", "widths", "top"), "sheet rows")
    rows=spec.get("rows")
    if not isinstance(rows,list) or not rows or not all(isinstance(row,list) and row for row in rows):
        raise ValueError(f"{page['name']}: expected nonempty rows of group IDs")
    groups={b["group"]:b for b in page["blocks"]}
    keys=[key for row in rows for key in row]
    if len(groups)!=len(page["blocks"]) or len(keys)!=len(set(keys)) or set(keys)!=set(groups):
        raise ValueError(f"{page['name']}: list each function group exactly once")
    widths=spec.get("widths",{})
    checked_keys(widths,groups,"column widths")
    gap=opt["grid"]
    margin=round_up(opt["margin"],gap)
    top=spec.get("top",margin)
    if any(not isinstance(n,(int,float)) or not math.isfinite(n) or n<=0 for n in [top,*widths.values()]):
        raise ValueError("row and column dimensions must be positive")
    for row in rows:
        left=margin
        bottom=top
        for key in row:
            block=groups[key]
            limit=widths.get(key,page["width"]-left-margin)
            x,y,height=left+15,top+30,0
            cells=[]
            offsets={}
            right=left
            for ids,box,ws,mode in block["_cells"]:
                rect=Rect(*box)
                if x>left+15 and x+rect.w>left+limit-10:
                    x,y,height=left+15,y+height+10,0
                shift=tuple(round(value/gap)*gap for value in (x-rect.x,y-rect.y))
                cells.append((ids,rect.at(shift).arr(),[move_wire(w,shift) for w in ws],mode))
                offsets.update((tag,shift) for tag in ids)
                x+=round_up(math.floor(rect.w),gap)+10
                right=max(right,x)
                height=max(height,round_up(math.floor(rect.h),gap))
            block["units"]=[move_unit(u,offsets[u["id"]]) for u in block["units"]]
            block["_cells"]=cells
            edge=y+height+10
            if right>min(left+limit,page["width"]-8) or edge>page["height"]-8:
                raise ValueError(f"{page['name']}: block {key} exceeds row width or paper")
            if right>page["width"]-445 and edge>page["height"]-104:
                raise ValueError(f"{page['name']}: block {key} overlaps title panel")
            block["frame"]=[left,top,right,edge]
            left=right+15
            bottom=max(bottom,edge)
        top=bottom+10


def plan(data,catalog,rules):
    validate(data,catalog)
    checked_keys(rules,("paper","groups","margin","grid","clearance","gap","stub","label_size","local_limit","page_rows"),"layout rules")
    opt={"paper":"A3","margin":28,"grid":5,"clearance":10,"gap":12,"stub":28,"label_size":7,"local_limit":250,**rules}
    if opt["paper"] not in PAPER:
        raise ValueError("paper must be A3 or A4")
    w,h=PAPER[opt["paper"]]
    row_specs=opt.get("page_rows")
    if row_specs is not None and (not isinstance(row_specs,list) or not row_specs):
        raise ValueError("page_rows must describe each page separated by new_page")
    if any(not isinstance(opt[k],(int,float)) or not math.isfinite(opt[k]) or opt[k]<=0
           for k in ("margin","grid","clearance","gap","stub","label_size","local_limit")):
        raise ValueError("layout spacing must be positive and finite")
    m=opt["margin"]
    usable=w-2*m-24
    spacing=opt["gap"]+opt["grid"]
    orders,owner=functional_groups(data["parts"],opt.get("groups",[]))
    group_opts={g["id"]:g for g in opt.get("groups",[])}
    unit_ids={f"{p['ref']}/{u['unit']}" for p in data["parts"] for u in p["units"]}
    unit_owner={}
    for g in opt.get("groups",[]):
        if "note" in g and (not isinstance(g["note"],str) or "\n" in g["note"]):
            raise ValueError(f"{g['id']}: expected a one-line sheet note")
        for name in g.get("unit_members",[]):
            if name not in unit_ids or name in unit_owner:
                raise ValueError(f"unknown or repeated unit assignment {name}")
            unit_owner[name]=g["id"]
    grouped=defaultdict(list)
    global_pins=defaultdict(list)
    part_map={p["ref"]:p for p in data["parts"]}
    ds=catalog["documents"]
    variants={}
    def measure(unit,rot,mirror=False):
        key=unit["id"],rot,mirror
        if key not in variants:
            part=part_map[unit["ref"]]
            raw=next(q for q in part["units"] if q["unit"]==unit["unit"])
            variants[key]=describe(part,raw,ds,opt,rot,mirror)
        return variants[key]
    for comp in data["parts"]:
        for unit in comp["units"]:
            d=describe(comp,unit,ds,opt)
            grouped[unit_owner.get(d["id"],owner[comp["ref"]])].append(d)
            variants[d["id"],0,False]=d
            for pin in d["pins"]:
                if pin["net"]: global_pins[pin["net"]].append((d["id"],pin["pin"]))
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
        if page["blocks"] and group_opts.get(key,{}).get("new_page"):
            page=new()
            y=m
        rows=[]
        max_h=h-m-(50 if row_specs else 159)
        # A cell must still fit after reserving whole grid units on the sheet.
        grid=opt["grid"]
        supplies=group_opts.get(key,{}).get("supply_nets",[])
        nets={p["net"] for u in grouped[key] for p in u["pins"] if p["net"]}
        if not isinstance(supplies,list) or any(not isinstance(n,str) or n not in nets or n in GROUND for n in supplies):
            raise ValueError(f"{key}: supply_nets must name non-ground networks in this group")
        pieces=assemble(grouped[key],global_pins,measure,(math.floor(usable/grid)*grid,math.floor(max_h/grid)*grid),
                        supply_nets=supplies)
        pieces=[(c.box,c) for c in pieces]
        for box,c in sorted(pieces,key=lambda a:(-a[0].h,-a[0].w,a[1].units[0]["id"])):
            ww,hh=round_up(box.w,opt["grid"]),round_up(box.h,opt["grid"])
            if ww>usable or hh>max_h:
                raise ValueError(f"{c.units[0]['id']} circuit does not fit {opt['paper']}")
            for row in rows:
                if row[1]+spacing+ww <= usable:
                    row[0].append((box,c,ww))
                    row[1]+=spacing+ww
                    break
            else: rows.append([[(box,c,ww)],ww,hh])
        pos=0
        while pos<len(rows):
            if not row_specs and y+42+rows[pos][2]>h-109:
                page=new()
                y=m
            block={"group":key,"title":title+("（续）" if pos else ""),"units":[],"_cells":[],"circuits":[]}
            if group_opts.get(key,{}).get("note"):
                block["note"]=group_opts[key]["note"]
            start=y
            y+=30
            used_w=0
            while pos<len(rows):
                row,width,height=rows[pos]
                if not row_specs and y+height+12>h-109:break
                x=m+12
                for box,c,ww in row:
                    p=(round_up(x-box.x,opt["grid"]),round_up(y-box.y,opt["grid"]))
                    block["units"].extend(move_unit(u,p) for u in c.units)
                    ids=tuple(u["id"] for u in c.units)
                    block["_cells"].append((ids,box.at(p).arr(),[move_wire(w,p) for w in c.wires],c.mode))
                    if c.mode!="single":
                        block["circuits"].append({"type":c.mode,"instances":ids})
                    x+=ww+spacing
                used_w=max(used_w,x-spacing)
                y+=height+spacing
                pos+=1
            if not block["units"]:raise ValueError("row does not fit page")
            block["frame"]=[m,start,min(w-m,max(m+200,used_w+8)),y-opt["gap"]+9]
            page["blocks"].append(block)
            y+=14
    if row_specs:
        if len(pages)!=len(row_specs):
            raise ValueError("page_rows count differs from the number of planned sheets")
        for page,spec in zip(pages,row_specs):
            pack_function_rows(page,spec,opt)
    all_pins={}
    for page in pages:
        stitch(page,networks,opt)
        cells=[(u["id"],Rect(*u["ink"])) for b in page["blocks"] for u in b["units"]]
        for i,(left,a) in enumerate(cells):
            for right,b in cells[i+1:]:
                if a.overlaps(b):
                    raise ValueError(f"{page['name']}: overlapping symbol reservations: {left}, {right}")
        for block in page["blocks"]:
            enclosure=Rect(*block["frame"])
            if enclosure.r>w-m+1 or enclosure.d>h-(m if row_specs and enclosure.r<=w-445 else 80):
                raise ValueError(f"{page['name']}: outside the drawing area")
            for u in block["units"]:
                box=Rect(*u["ink"])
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
            "local_wires":sum(p["local_wires"] for p in pages),
            "visible_labels":sum(p["visible_labels"] for p in pages),
            "power_flags":sum(p["power_flags"] for p in pages)}


def audit_routes(page):
    units=[u for b in page['blocks'] for u in b['units']]
    keepout=list(blockers(units))
    terminals=[((u["ref"],p["pin"]),p["at"],p["net"]) for u in units for p in u["pins"]]
    pin_sites={k:tuple(at) for k,at,net in terminals if net}
    occupied=[]
    for wire in page["wires"]:
        contacts=set(map(tuple,wire['pin_ids']))
        ends={tuple(p) for path in paths(wire) for p in path}
        graph=defaultdict(set)
        for key in wire["pin_ids"]:
            if pin_sites[tuple(key)] not in ends:
                raise ValueError(f"{page['name']}: wire endpoint does not reach {'.'.join(key)}")
        if wire.get("flag") and tuple(wire["flag"]["at"]) not in ends:
            raise ValueError(f"{page['name']}: floating power flag")
        if not wire.get('branches') and not simple_path(wire['points']):
            raise ValueError(f"{page['name']}: {wire['net']} retraces or crosses itself")
        for a,b in segments(wire):
            if a==b or (a[0]!=b[0] and a[1]!=b[1]):
                raise ValueError(f"{page['name']}: invalid orthogonal segment {a}, {b}")
            graph[tuple(a)].add(tuple(b)); graph[tuple(b)].add(tuple(a))
            bad=obstruction(a,b,contacts,keepout)
            if bad:
                raise ValueError(f"{page['name']}: {wire['net']} crosses a symbol or pin ({bad}): {a}, {b}")
            for name,c,d in occupied:
                if name!=wire["net"] and intersects(a,b,c,d):
                    raise ValueError(f"{page['name']}: paths collide ({name}, {wire['net']}) at {a}, {b}")
            for k,pt,net in terminals:
                if net!=wire['net'] and intersects(a,b,pt,pt):
                    raise ValueError(f"{page['name']}: {wire['net']} touches a different terminal {'.'.join(k)}")
            occupied.append((wire["net"],a,b))
        visited=set(); todo=[tuple(wire['points'][0])]
        while todo:
            p=todo.pop()
            if p in visited:continue
            visited.add(p)
            todo.extend(graph[p]-visited)
        if visited!=ends:
            raise ValueError(f"{page['name']}: {wire['net']} has a disconnected branch or a missing junction")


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
