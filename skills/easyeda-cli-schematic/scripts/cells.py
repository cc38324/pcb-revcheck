"""Assemble circuits locally before placing them on paper."""
from collections import defaultdict
from dataclasses import dataclass
import re

from geometry import (Rect, blockers, bounds, intersects, move_unit, move_wire, obstruction, paths,
                      round_up, segments)


GROUND = {'GND':'Ground','AGND':'AnalogGround','PGND':'Ground','DGND':'Ground'}
SUPPLY = re.compile(r'(V(?:CC|DD|DDA|TT|REF)(?:_.*)?|\+?\d+V\d*(?:_VIN)?|[A-Z]+_\d+V\d*|VBUS_HOST)')
ACCESSORY = re.compile(r'(?:R|C|L|D|FB|F)\d+')


def flag_kind(net):
    return GROUND.get(net) or ('Power' if SUPPLY.fullmatch(net) else None)


def is_cap(unit):
    return bool(re.fullmatch(r'C\d+',unit['ref']))


def pin_key(unit,p): return unit['ref'],p['pin']


def stub(unit,p):
    return {'net':p['net'],'pin_ids':[list(pin_key(unit,p))],'points':[p['at'],p['end']],
            'label':p['text'],'size':p['size'],'rotation':90 if p['dir'][1] else 0}


def route(net,pins,parts,*,label=None,flag=None):
    parts=[[p for i,p in enumerate(path) if not i or p!=path[i-1]] for path in parts]
    parts=[p for p in parts if len(p)>1]
    w={'net':net,'pin_ids':[list(p) for p in pins],'points':parts[0],'label':label,'size':7,'rotation':0}
    if len(parts)>1: w['branches']=parts[1:]
    if flag is not None: w['flag']={'kind':flag_kind(net),'at':flag}
    return w


def polybar(xs,y):
    return [(x,y) for x in sorted(set(xs))]


def decor(w):
    if w.get('label') is not None:
        x,y=w['label']
        h=w['size']; t=max(h,len(w['net'])*h*.62)/2+1
        if w['rotation']%180:
            yield Rect(x-h-3,y-t,x+2,y+t)
        else:
            yield Rect(x-t,y-h-2,x+t,y+1)
    if 'flag' in w:
        x,y=w['flag']['at']
        if w['flag']['kind']=='Power':
            t=max(12,len(w['net'])*2.8+2)
            yield Rect(x-t,y-28,x+t,y)
        else:
            yield Rect(x-13,y,x+13,y+22)


@dataclass
class Cell:
    units: list
    wires: list
    mode: str = 'single'

    @property
    def box(self):
        boxes=[Rect(*u['ink']) for u in self.units]
        boxes.extend(r for w in self.wires for r in decor(w))
        coords=[p for r in boxes for p in [(r.x,r.y),(r.r,r.d)]]
        coords.extend(p for w in self.wires for branch in paths(w) for p in branch)
        return bounds(coords).pad(5)


def basic_cell(u,omit=()):
    return Cell([u],[stub(u,p) for p in u['pins'] if p['net'] and p['net'] not in omit])


def linear(u):
    p=u['pins']
    return (ACCESSORY.fullmatch(u['ref']) and len(p)==2 and all(s['net'] for s in p)
            and p[0]['net']!=p[1]['net'] and p[0]['dir']==tuple(-a for a in p[1]['dir'])
            and (p[0]['dir'][0] and p[0]['at'][1]==p[1]['at'][1]
                 or p[0]['dir'][1] and p[0]['at'][0]==p[1]['at'][0]))


def oriented(u, near, direction, measure):
    for rot in (0,90,180,270):
        v=measure(u,rot)
        a,b=sorted(v['pins'],key=lambda p:p['pin']!=near)
        if a['dir']==direction:
            return v,a,b
    raise ValueError(f"{u['ref']}.{near}: no orientation for {direction}")


def branch_cell(chain, side, measure):
    """One serial branch, facing the chip; the near terminal is at (0, 0)."""
    units=[]; wires=[]; last=None
    for u,near in chain:
        v,a,b=oriented(u,near,(-side,0),measure)
        x=0 if last is None else last[1]['at'][0]+side*22
        placed=move_unit(v,(x-a['at'][0],-a['at'][1]))
        aa,bb=sorted(placed['pins'],key=lambda p:p['pin']!=near)
        if last is not None:
            c,p=last
            wires.append(route(aa['net'],[pin_key(c,p),pin_key(placed,aa)],[[p['at'],aa['at']]]))
        units.append(placed)
        last=placed,bb
    u,p=last
    x,y=p['at']; net=p['net']; n=flag_kind(net)
    if n:
        x2=x+side*22
        y2=y+15 if n!='Power' else y-15
        wires.append(route(net,[pin_key(u,p)],[[p['at'],(x2,y),(x2,y2)]],flag=(x2,y2)))
    else:
        wires.append(stub(u,p))
    return Cell(units,wires,'chain')


def cap_bank(items, net, side, measure):
    """Parallel passives are one circuit, with one upper rail and one ground rail."""
    units=[]; upper=[]; lower=[]
    left=18
    h=0
    for u,near in items:
        v,a,b=oriented(u,near,(0,-1),measure)
        ink=Rect(*v['ink'])
        x=left-min(ink.x,a['at'][0]) if side==1 else -left-max(ink.r,a['at'][0])
        # Leave space for the supply flag and the capacitor value.
        y=22-a['at'][1]
        q=move_unit(v,(x,y))
        aa,bb=sorted(q['pins'],key=lambda p:p['pin']!=near)
        h=max(h,bb['at'][1]+20)
        units.append(q); upper.append(aa); lower.append(bb)
        left+=ink.w+20
    hi=[p['at'][0] for p in upper]; lo=[p['at'][0] for p in lower]
    power=flag_kind(net)
    upper_paths=[polybar([0,*hi],0),*[[p['at'],(p['at'][0],0)] for p in upper]]
    xg=(min(lo) if side==-1 else max(lo))+side*18
    ground=lower[0]['net']
    wires=[route(ground,[pin_key(u,p) for u,p in zip(units,lower)],
                 [polybar([xg,*lo],h),*[[p['at'],(p['at'][0],h)] for p in lower]],flag=(xg,h))]
    return Cell(units,wires,'decoupling'),upper_paths,[pin_key(u,p) for u,p in zip(units,upper)],power


def free_bank(items,net,measure,*,supply=False):
    cell,paths,pins,power=cap_bank(items,net,1,measure)
    power=power or supply
    label=None
    if not power:
        paths[0].insert(0,(-max(25,len(net)*5),0))
        label=(0,0)
    upper=route(net,pins,paths,label=label,flag=(0,0) if power else None)
    if supply:
        upper['flag']['kind']='Power'
    cell.wires.insert(0,upper)
    return cell


def side_rows(anchor,pin,rows,edge,start,stations,counts):
    """Make a clean orthogonal fan-out from one pin to its rows as a single net."""
    net=pin['net']; p=pin['at']; ys=sorted(set([p[1],*stations]))
    legs=[[(start,ys[i]),(start,ys[i+1])] for i in range(len(ys)-1)]
    legs.insert(0,[p,(start,p[1])]); users=[pin_key(anchor,pin)]
    peripherals=[]; tail=[]
    for (cell,branches,ends),y in zip(rows,stations):
        q=(edge,y)
        peripherals.extend(move_unit(u,q) for u in cell.units)
        tail.extend(move_wire(w,q) for w in cell.wires)
        legs.append([(start,y),q])
        legs.extend([[(edge+a,y+b) for a,b in branch] for branch in branches])
        users.extend(ends)
    count=counts[net]
    label=((p[0]+start)/2,p[1]) if count>len(users) or flag_kind(net) else None
    return route(net,users,legs,label=label),peripherals,tail


def chip_side(anchor, by_pin, side, static, counts, measure):
    if not by_pin: return [],[]
    pins={p['pin']:p for p in anchor['pins']}
    xp=(min if side==-1 else max)(p['at'][0] for p in pins.values() if p['dir']==(side,0))
    label_column=max(35,max((abs(p['end'][0]-p['at'][0]) for p in pins.values()
                            if p['net'] and p['dir']==(side,0)), default=0))
    rows=[]
    for k,branches in sorted(by_pin.items(),key=lambda kv:(pins[kv[0]]['at'][1],kv[0])):
        p=pins[k]; net=p['net']
        caps=defaultdict(list); things=[]
        for chain in branches:
            u,near=chain[0]
            far=next(e['net'] for e in u['pins'] if e['pin']!=near)
            if len(chain)==1 and is_cap(u) and far in GROUND and flag_kind(net)=='Power':
                caps[far].append((u,near))
            else:
                c=branch_cell(chain,side,measure)
                things.append((c,[],[pin_key(u,next(s for s in u['pins'] if s['pin']==near))]))
        for entries in caps.values():
            for j in range(0,len(entries),6):
                c,branch,keys,_=cap_bank(entries[j:j+6],net,side,measure)
                things.append((c,branch,keys))
        rows.extend((k,c,b,e) for c,b,e in things)
    boxes=[]
    for _,cell,branch,_ in rows:
        c=cell.box
        if branch: c=bounds([(c.x,c.y),(c.r,c.d),*(p for b in branch for p in b)]).pad(4)
        boxes.append(c)
    desired=[pins[k]['at'][1] for k,*_ in rows]
    body=Rect(*anchor['ink'])
    tries=[]
    for split in range(len(rows)+1):
        if 0<split<len(rows) and rows[split-1][0]==rows[split][0]: continue
        yy=desired.copy()
        for j in range(split-2,-1,-1):
            yy[j]=min(yy[j],yy[j+1]-round_up(boxes[j].d-boxes[j+1].y+10,5))
        for j in range(split+1,len(rows)):
            yy[j]=max(yy[j],yy[j-1]+round_up(boxes[j-1].d-boxes[j].y+10,5))
        if 0<split<len(rows):
            extra=round_up(max(0, yy[split-1]+boxes[split-1].d+10-yy[split]-boxes[split].y),5)
            up=round_up(extra/2,5)
            yy=[y-up if i<split else y+extra-up for i,y in enumerate(yy)]
        if any(yy[i]+boxes[i].d+8>yy[i+1]+boxes[i+1].y for i in range(len(rows)-1)):
            continue
        # Two different pins cannot share the same row as they pass through the fan-out.
        for delta in (0,5,-5,10,-10,15,-15):
            v=[a+delta for a in yy]
            top=min(body.y,*(a+b.y for a,b in zip(v,boxes)))
            bottom=max(body.d,*(a+b.d for a,b in zip(v,boxes)))
            offset=abs(top+bottom-body.y-body.d)
            tries.append((bottom-top,offset,sum(abs(a-b) for a,b in zip(v,desired)),v))
    pin_groups=list(dict.fromkeys(k for k,*_ in rows))
    keep=[seg for w in static for seg in segments(w)]
    for _,_,_,ys in sorted(tries):
        todo=[]
        for k in pin_groups:
            z=[i for i,r in enumerate(rows) if r[0]==k]; p=pins[k]; py=p['at'][1]
            dest=[ys[i] for i in z]
            pr=(0,-py) if max(dest)>py else (1,py)
            todo.append((pr,k,z,dest))
        lanes=[]; wires=[]; parts=[]; occupied=keep.copy()
        edge=xp+side*(label_column+10*(len(todo)+3))
        for _,k,z,dest in sorted(todo):
            spec=[rows[row][1:] for row in z]
            for l in range(1,len(todo)+3):
                if l in lanes: continue
                x=xp+side*(label_column+10*l)
                w,extra,tails=side_rows(anchor,pins[k],spec,edge,x,dest,counts)
                incoming=list(segments(w)); local=[s for wire in tails for s in segments(wire)]
                if any(intersects(a,b,c,d) for a,b in incoming for c,d in occupied): continue
                if any(intersects(a,b,c,d) for a,b in incoming for c,d in local): continue
                occupied.extend(incoming+local)
                lanes.append(l); wires.extend([w,*tails]); parts.extend(extra)
                break
            else:
                break
        else:
            return parts,wires
    return None


def chip_cell(anchor, attachments, counts, measure):
    handled={k for k,_ in attachments}
    sides={s:defaultdict(list) for s in (-1,1)}
    static=[stub(anchor,p) for p in anchor['pins'] if p['net'] and p['pin'] not in handled]
    def side(k): return next(p['dir'][0] for p in anchor['pins'] if p['pin']==k)
    for k,chain in attachments:
        sides[side(k)][k].append(chain)
    parts=[anchor]; wires=static.copy()
    for s,chosen in sides.items():
        drawing=chip_side(anchor,chosen,s,static,counts,measure)
        if drawing is None: return None
        more,added=drawing
        parts.extend(more); wires.extend(added)
    return Cell(parts,wires,'chip')


def supply_runs(cell):
    """Replace three or more immediately adjacent rail stubs with one shared bar."""
    if cell.mode in ('chain','decoupling'): return
    wires=cell.wires
    for u in cell.units[:1]:
        by_pin={tuple(w['pin_ids'][0]):w for w in wires
                if w['label'] is not None and len(w['pin_ids'])==1 and len(w['points'])==2}
        for side in (-1,1):
            pp=sorted((p for p in u['pins'] if p['dir']==(side,0)),key=lambda p:(p['at'][1],p['pin']))
            groups=[]
            for p in pp:
                net=p['net']
                if not net or not flag_kind(net) or pin_key(u,p) not in by_pin:
                    groups.append([])
                    continue
                if groups and groups[-1]:
                    q=groups[-1][-1]
                    if q['net']==net and q['at'][0]==p['at'][0] and 0<p['at'][1]-q['at'][1]<=10:
                        groups[-1].append(p)
                        continue
                groups.append([p])
            for g in groups:
                if len(g)<3: continue
                keys=[pin_key(u,p) for p in g]; used=[by_pin[k] for k in keys]
                ex=min(abs(p['end'][0]-p['at'][0]) for p in g)
                x=g[0]['at'][0]+side*round_up(max(12,ex-6),5)
                ys=[p['at'][1] for p in g]; net=g[0]['net']; power=flag_kind(net)=='Power'
                # The run stays within the old stub column. The label names the whole bar once.
                y=ys[0] if power else ys[-1]
                m=route(net,keys,[[(x,a) for a in ys],*[[p['at'],(x,p['at'][1])] for p in g]],
                        label=((x+g[0]['at'][0])/2,y))
                keep=[w for w in wires if w not in used]
                if any(intersects(a,b,c,d) for a,b in segments(m) for w in keep for c,d in segments(w)):
                    continue
                wires[:]=[*keep,m]


def interface_cell(connector,ic,nets,measure):
    """Face the connector and IC together when multiple private signals share a port side."""
    def ports(u):return {p['net']:p for p in u['pins'] if p['net'] in nets}
    ic_side={p['dir'] for p in ports(ic).values()}
    if len(ic_side)!=1:return None
    side,vertical=next(iter(ic_side))
    if vertical:return None
    left=ports(connector); right=ports(ic)
    order=sorted(nets,key=lambda n:(right[n]['at'][1],n))
    if sorted(nets,key=lambda n:(left[n]['at'][1],n))!=order:return None
    directions={p['dir'] for p in left.values()}
    if len(directions)!=1 or next(iter(directions))[1]:return None
    if directions!={(-side,0)}:
        connector=measure(connector,0,True)
        left=ports(connector)
    a,b=basic_cell(connector,nets),basic_cell(ic,nets)
    ab,bb=a.box,b.box
    # Make the gap wider than either side's labelled stub column. Keep the pair together on the page.
    gap=max(30,12+6*len(nets))
    x=(bb.r+gap-ab.x) if side>0 else (bb.x-gap-ab.r)
    x=side*round_up(side*x,5)
    center=round(sum(right[n]['at'][1]-left[n]['at'][1] for n in order)/len(nets)/5)*5
    for dy in (0,5,-5,10,-10):
        pos=(x,center+dy)
        c=move_unit(connector,pos)
        units=[c,ic]
        pins=ports(c)
        wires=[*(move_wire(w,pos) for w in a.wires),*b.wires]
        occupied=[s for w in wires for s in segments(w)]
        zones=list(blockers(units))
        for i,n in enumerate(order):
            f,t=pins[n],right[n]; py,qy=f['at'][1],t['at'][1]
            lane=(bb.r if side>0 else bb.x)+side*(10+6*i)
            w=route(n,[pin_key(c,f),pin_key(ic,t)],[[f['at'],(lane,py),(lane,qy),t['at']]])
            ss=list(segments(w)); contacts=set(map(tuple,w['pin_ids']))
            if any(obstruction(p,q,contacts,zones) or any(intersects(p,q,r,s) for r,s in occupied) for p,q in ss):
                break
            occupied.extend(ss)
            wires.append(w)
        else:
            return Cell(units,wires,'interface')
    return None


def aligned_bus(left,right,nets):
    """Join a matched high-density pin bank without covering either symbol."""
    def facing(u,dir_):
        land={p['net']:p for p in u['pins'] if p['net'] in nets and p['dir']==dir_}
        return sorted(land.values(),key=lambda p:p['at'][1]) if land.keys()==nets else []
    a,b=facing(left,(1,0)),facing(right,(-1,0))
    if not a or not b or [p['net'] for p in a]!=[p['net'] for p in b]:
        return None
    ys={p['at'][1]-q['at'][1] for p,q in zip(a,b)}
    if len(ys)!=1:
        return None
    ac,bc=basic_cell(left,nets),basic_cell(right,nets)
    dx=round_up(ac.box.r-bc.box.x+68,5)
    pos=(dx,ys.pop())
    r=move_unit(right,pos)
    units=[left,r]
    wires=[*ac.wires,*(move_wire(w,pos) for w in bc.wires)]
    occupied=[s for w in wires for s in segments(w)]
    zones=list(blockers(units))
    for p,q in zip(a,b):
        start,end=p['at'],(q['at'][0]+dx,q['at'][1]+pos[1])
        contacts=[pin_key(left,p),pin_key(r,q)]
        if start[0]>=end[0] or obstruction(start,end,set(contacts),zones) or any(
                intersects(start,end,x,y) for x,y in occupied):
            return None
        wires.append(route(p['net'],contacts,[[start,end]]))
        occupied.append((start,end))
    return Cell(units,wires,'aligned-bus')


def assemble(units, global_pins, measure, limits, *, supply_nets=()):
    """Infer attachment from unique local pin ownership, never from old XY positions."""
    counts={net:len(pins) for net,pins in global_pins.items()}
    units=sorted(units,key=lambda q:(q['ref'],q['unit']))
    by_id={u['id']:u for u in units}
    buses=defaultdict(set)
    for n,ends in global_pins.items():
        if len(ends)!=2 or flag_kind(n):continue
        a,b=sorted(i for i,_ in ends)
        if a in by_id and b in by_id and a!=b and a.startswith('U') and b.startswith('U'):
            buses[a,b].add(n)
    accepted=set()
    cells=[]
    for (a,b),nets in sorted(buses.items(),key=lambda row:(-len(row[1]),row[0])):
        if len(nets)<8 or a in accepted or b in accepted:continue
        c=aligned_bus(by_id[a],by_id[b],nets) or aligned_bus(by_id[b],by_id[a],nets)
        if c and c.box.w<=limits[0] and c.box.h<=limits[1]:
            cells.append(c)
            accepted.update((a,b))
    linear_ids={u['id'] for u in units if linear(u)}
    anchors=defaultdict(list)
    for u in units:
        if len(u['pins'])<3 or u['id'] in accepted: continue
        for p in sorted(u['pins'],key=lambda k:(k['at'][1],k['pin'])):
            if p['net'] and p['net'] not in GROUND and p['dir'][0]:
                anchors[p['net']].append((u['id'],p['pin']))
    proposed=[]
    for id_ in sorted(linear_ids):
        u=by_id[id_]
        possible=[]
        for p in u['pins']:
            n=p['net']; linked=anchors[n]
            # When multiple units could own a rail, the drawing has no basis for guessing.
            if not linked or len({a for a,_ in linked})!=1: continue
            if flag_kind(n) and not is_cap(u): continue
            possible.append((flag_kind(n) is not None,counts[n],p['pin'],linked[0]))
        if possible:
            rail,_,pin,(anchor,k)=min(possible)
            proposed.append((rail,anchor,k,id_,pin))
    obligations={id_:rail for rail,_,_,id_,_ in proposed}
    reserved=set(); by_chip=defaultdict(list)
    for rail,chip,k,id_,near in sorted(proposed):
        if id_ in reserved: continue
        chain=[(by_id[id_],near)]; reserved.add(id_)
        while not rail and len(chain)<3:
            u,entry=chain[-1]
            far=next(p for p in u['pins'] if p['pin']!=entry)
            other=[(i,p) for i,p in global_pins[far['net']] if i!=u['id']]
            if len(other)!=1 or flag_kind(far['net']): break
            i,p=other[0]
            if i not in linear_ids or i in reserved or obligations.get(i) is False: break
            chain.append((by_id[i],p)); reserved.add(i)
        by_chip[chip].append((rail,k,chain))
    for u in units:
        if u['id'] not in by_chip: continue
        choices=by_chip[u['id']]
        while choices:
            # Retain primary signals if a tall bank will not fit. Only drop entire branches.
            cell=chip_cell(u,[(k,c) for _,k,c in choices],counts,measure)
            if cell is not None and cell.box.w<=limits[0] and cell.box.h<=limits[1]:
                cells.append(cell)
                accepted.update(p['id'] for p in cell.units)
                break
            rail=next((k for k in range(len(choices)-1,-1,-1) if choices[k][0]),len(choices)-1)
            choices=choices[:rail]+choices[rail+1:]
    private_links=defaultdict(set)
    for net,ends in global_pins.items():
        if len(ends)!=2 or flag_kind(net):continue
        a,b=sorted(i for i,_ in ends)
        if a!=b and a in by_id and b in by_id and a.startswith('J') and b.startswith('U'):
            private_links[a,b].add(net)
    for (a,b),nets in sorted(private_links.items(),key=lambda q:(-len(q[1]),q[0])):
        if len(nets)<2 or a in accepted or b in accepted:continue
        cell=interface_cell(by_id[a],by_id[b],nets,measure)
        if cell and cell.box.w<=limits[0] and cell.box.h<=limits[1]:
            cells.append(cell)
            accepted.update((a,b))
    banks=defaultdict(list)
    for u in units:
        if u['id'] in accepted or u['id'] not in linear_ids or not is_cap(u): continue
        if sum(p['net'] in GROUND for p in u['pins'])!=1: continue
        a,b=sorted(u['pins'],key=lambda p:p['net'] in GROUND)
        if a['net'] in supply_nets or flag_kind(a['net'])=='Power' or any(fn in a['net'] for fn in ('_1V8','_3V3','_5V')):
            banks[a['net'],b['net']].append((u,a['pin']))
    for (net,_),parts in sorted(banks.items()):
        if len(parts)<2 and net not in supply_nets: continue
        for i in range(0,len(parts),6):
            if len(parts[i:i+6])<2 and net not in supply_nets: continue
            cell=free_bank(parts[i:i+6],net,measure,supply=net in supply_nets)
            if cell.box.w<=limits[0] and cell.box.h<=limits[1]:
                cells.append(cell)
                accepted.update(p['id'] for p in cell.units)
    cells.extend(basic_cell(u) for u in units if u['id'] not in accepted)
    for c in cells: supply_runs(c)
    return cells
