"""Build a new client project from a Python plan and verify native pin readback."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import hashlib
import itertools
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from circuit_input import map_nets, read_json, symbol_pins
from geometry import Rect,blockers,intersects,obstruction,paths,plus,segments
from read_eda import api_point, attributes, documents, json_write, page_rows, pages
from symbol_ink import outline,pin_points


def stable_id(*items):
    return hashlib.sha256(json.dumps(items,ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def compact(obj): return json.dumps(obj,ensure_ascii=False,separators=(",",":"))


class PageSource:
    def __init__(self,uid,title,schematic,ts,*,z_index=1):
        self.lines=[]
        self.ticket=0
        self.put("DOCHEAD",None,{"docType":"SCH_PAGE","client":uid,"uuid":uid,
                 "version":str(ts),"updateTime":ts,"editVersion":"4.1.69","user":{}})
        self.put("META","META",{"title":title,"schematic":schematic,"source":"","zIndex":z_index})

    def put(self,kind,id_,data):
        self.ticket+=1
        self.lines.append(compact({"type":kind,"id":id_,"ticket":self.ticket} if id_ is not None else
                         {"type":kind})+"||"+compact(data)+"|\n")

    def attr(self,parent,key,value,*,at=(None,None),visible=False,size=None,align=None):
        self.put("ATTR",stable_id(parent,key),{"parentId":parent,"key":key,"value":value,
                 "x":at[0],"y":at[1],"rotation":0,"color":None,"fontFamily":None,"fontSize":size,
                 "fontWeight":None,"italic":None,"underline":None,"align":align,"keyVisible":False,
                 "valueVisible":visible,"fillColor":None,"locked":False,"zIndex":self.ticket,
                 "yAxisDirection":"up"})

    def text(self,id_,value,x,y,size):
        self.put("TEXT",id_,unit_note(value,x,y,size,self.ticket))

    def library(self,key,rows):
        ticket=0
        for k,i,b in rows:
            ticket+=1
            h={"type":k}
            if k=="DOCHEAD" and key!=b.get("uuid"):
                raise ValueError(f"unexpected library doc id {key}")
            if i: h.update({"id":i,"ticket":ticket})
            self.lines.append(compact(h)+"||"+compact(b)+"|\n")


PROJECT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def unit_note(value,x,y,size,z_index):
    return {"x":x,"y":y,"rotation":0,"color":"#263746","fontFamily":None,"fontSize":size,
            "fontWeight":False,"italic":None,"underline":None,"align":"LEFT_BOTTOM",
            "value":value,"fillColor":"#263746","zIndex":z_index,"yAxisDirection":"up"}


def write_seed(base,plan,cat,*,display_name=None):
    name=plan["project"]
    if base.exists() or base.name!=name or not PROJECT_NAME.fullmatch(name):
        raise ValueError("output must be a new ASCII directory named after the plan's project")
    lib=cat["documents"]
    pid,sid,bid=[stable_id(name,k) for k in ("project","schematic","board")]
    now=datetime.now(timezone.utc)
    ts=int(now.timestamp()*1000)
    dt=now.strftime("%Y-%m-%d %H:%M:%S")
    ver={"version":str(ts),"updateTime":ts,"source":""}
    ds={}
    layout=base/"sch"/"Schematic1"
    layout.mkdir(parents=True)
    for order,p in enumerate(plan["pages"],1):
        title=p["name"]
        uid=stable_id(pid,title)
        ds[uid]={"uuid":uid,"title":title,"schematic_uuid":sid,"zIndex":order,**ver}
        s=PageSource(uid,title,sid,ts)
        refs=set()
        h=p["height"]
        for b in p["blocks"]:
            for u in b["units"]:
                x,y=u["at"]
                cid=stable_id(uid,u["id"])
                refs.update(u[k] for k in ("symbol","device","footprint") if u.get(k))
                device=next((d.get("title") for k,_,d in lib[u["device"]]["rows"] if k=="META"),"")
                s.put("COMPONENT",cid,{"partId":u["unit"],"x":x,"y":h-y,"rotation":u.get("rotation",0),
                    "isMirror":u.get("mirror",False),"attrs":{"Footprints":"[]","Devices":"[]",
                    "DeviceName":compact({"uuid":u["device"],"name":device,"source":""}),
                    "FootprintName":None,"pinClass":{},"differentialPairClass":{},"Symbols":"[]"},
                    "zIndex":s.ticket,"yAxisDirection":"up"})
                s.attr(cid,"Symbol",u["symbol"])
                s.attr(cid,"Device",u["device"])
                if u.get("footprint"):s.attr(cid,"Footprint",u["footprint"])
                s.attr(cid,"Unique ID",stable_id(pid,u["ref"]))
                a,t,_,d=u["body"]
                tag_x,tag_y=u.get("tag_at",(a,t-7))
                val_x,val_y=u.get("value_at",(a,d+4))
                s.attr(cid,"Designator",u["ref"],at=(tag_x,h-tag_y),visible=True,size=8,align="LEFT_BOTTOM")
                if u["title"]!=u["ref"]:
                    # This is a per-drawing caption, not an inconsistent physical part attribute.
                    s.text(stable_id(cid,"unit-note"),u["title"].split(" / ",1)[-1],
                           tag_x+len(u["ref"])*6+7,h-tag_y,7)
                if u.get("caption"):
                    s.attr(cid,"Name",u["caption"],at=(val_x,h-val_y),visible=True,size=7,align="LEFT_TOP")
                for pin in u["pins"]:
                    if pin["nc"]:
                        px,py=pin["at"]
                        s.attr(f"{cid}-{pin['id']}","NO_CONNECT","yes",at=(px,h-py))
        for key in sorted(refs):s.library(key,lib[key]["rows"])
        (layout/(title+".esch2")).write_text("".join(s.lines),encoding="utf-8",newline="\n")
    index=base/(name+".eprj3")
    proj={"name":display_name or name,"owner_uuid":pid,"creator_uuid":pid,"created_at":dt,"updated_at":dt,
          "modifier_uuid":pid,"content":"","archive":False,"cbb_project":0,"thumb":"",
          "ticket":1,"g_ticket":1,"boards":[],"block_symbol_attrs_groups":{},"default_sheet":"",
          "branch_uuid":pid,"pcb_count":0,"format":"folder","config":{"defaultSheet":"","settings":{}},
          "profile":{"boards":{bid:{"uuid":bid,"title":"Board1","zIndex":1}},
            "schematics":{sid:{"uuid":sid,"name":"Schematic1","board":bid,**ver}},
            "sheets":ds,"pcbs":{},"panels":{},"blockSymbols":{},"owner":{"username":""},
            "simSchematics":{},"simulations":{}}}
    json_write(index,proj)
    return index


class Bridge:
    def __init__(self,exe,where):
        self.exe,self.where,self.seq=exe,where,itertools.count(1)
        self.session_id=None

    def call(self,*args,seconds=45):
        path=self.where/f"{next(self.seq):03d}-{args[0]}.jsonl"
        with path.open("wb") as f:
            p=subprocess.Popen([self.exe,*map(str,args)],stdout=f,stderr=subprocess.STDOUT)
            until=time.monotonic()+seconds
            while time.monotonic()<until:
                for row in reversed(path.read_text(encoding="utf-8-sig",errors="replace").splitlines()):
                    try: j=json.loads(row)
                    except ValueError: continue
                    if not isinstance(j,dict) or "ok" not in j:
                        continue
                    if not j["ok"]: raise RuntimeError(f"{path.name}: {j.get('error')}")
                    return j.get("value")
                if p.poll() is not None: break
                time.sleep(.18)
        raise RuntimeError(f"{args[0]} did not return JSON: {path}")

    @contextmanager
    def session(self,index):
        prior={s.get("sessionId") for s in (self.call("session","list") or [])}
        s=self.call("open","--headless","true","--path",index.as_posix(),seconds=55)
        sid=s.get("sessionId")
        if not sid or sid in prior or s.get("headless") is not True:
            raise RuntimeError("CLI did not open a new headless session")
        self.session_id=sid
        try:
            if str(s.get("path","")).replace("\\","/").casefold()!=index.as_posix().casefold():
                raise RuntimeError("unexpected project path")
            yield
        finally:
            result=self.call("session","close","--session",sid,"--destroy")
            self.session_id=None
            if result.get("status")!="closed":
                raise RuntimeError("own headless session did not close")

    def invoke(self,code,data,seconds=100):
        val=compact(data)
        if len(val.encode("utf-16-le"))>42000:
            raise ValueError("batch arguments too large for the Windows CLI")
        return self.call("invoke","--ext-uuid","eda","--session",self.session_id,
                         "--code",code,"--args",val,"--timeout",(seconds-4)*1000,seconds=seconds)

    def open_page(self,uuid,count,context=None):
        p=context
        limit=time.monotonic()+165
        while p is None:
            try:
                p=self.invoke("""
const a=__CLI__.args;
const p=await eda.dmt_Project.getCurrentProjectInfo();
if(!p?.uuid) return null;
const rows=await eda.dmt_Schematic.getAllSchematicPagesInfo();
if(rows.length!==a.count || !rows.some(r=>r.uuid===a.uuid)) return null;
return {project:p.uuid,version:eda.sys_Environment.getEditorCurrentVersion()};
""",{"uuid":uuid,"count":count},seconds=55)
            except RuntimeError as exc:
                if "REQUEST_TIMEOUT" not in str(exc) or time.monotonic()>=limit:
                    raise
            if p is None:
                if time.monotonic()>=limit:
                    raise RuntimeError("project or schematic page is not ready")
                time.sleep(.55)
        a={"project":p["project"],"page":uuid}
        self.invoke("""
const a=__CLI__.args;
if((await eda.dmt_Project.getCurrentProjectInfo())?.uuid!==a.project)throw Error('wrong project');
const t=await eda.dmt_EditorControl.openDocument(a.page);
if(!t) throw Error('openDocument failed');
await new Promise(r=>setTimeout(r,1800));
if((await eda.dmt_Schematic.getCurrentSchematicPageInfo())?.uuid!==a.page)throw Error('wrong page');
return true;
""",a)
        return p

    def on(self,context,uuid,code,data=None):
        return self.invoke("""
const a=__CLI__.args;
const pause=ms=>new Promise(r=>setTimeout(r,ms));
if((await eda.dmt_Project.getCurrentProjectInfo())?.uuid!==a.project)throw Error('wrong project');
if((await eda.dmt_Schematic.getCurrentSchematicPageInfo())?.uuid!==a.page)throw Error('wrong sheet');
"""+code,{"project":context["project"],"page":uuid,**(data or {})})


DRAW_WIRES="""
const out=[];
for(const w of a.wires){
  const q=await eda.sch_PrimitiveWire.create(w.line,w.net);
  if(!q)throw Error('wire not drawn: '+w.net+' '+JSON.stringify(w.line));
  out.push(q.getState_PrimitiveId());
}
return out;
"""

DRAW_FLAGS="""
for(const f of a.flags){
  const c=await eda.sch_PrimitiveComponent.createNetFlag(f.kind,f.net,f.x,f.y,0,false);
  if(!c || c.getState_Net()!==f.net)throw Error('net flag not drawn: '+f.net);
}
return a.flags.length;
"""

ANNOTATE="""
for(const b of a.boxes){
  const r=await eda.sch_PrimitiveRectangle.create(...b,0,0,'#72889f','none',1);
  if(!r)throw Error('functional frame was not drawn');
}
for(const t of a.titles){
  const r=await eda.sch_PrimitiveText.create(t.x,t.y,t.text,0,'#263746',null,t.size,true);
  if(!r)throw Error('title was not drawn');
}
await eda.sch_Document.save();
await pause(1100);
return true;
"""

NETLIST="""
const f=await eda.sch_ManufactureData.getNetlistFile('python-layout','JLCEDA');
if(!f)throw Error('native netlist export failed');
const n=JSON.parse(await f.text());
const p=Object.values(n.components||{}).filter(c=>c.props.Designator);
return {parts:p.map(c=>c.props.Designator),pins:p.flatMap(c=>Object.entries(c.pinInfoMap||{}).
        filter(([k,v])=>v.net).map(([k,v])=>[c.props.Designator,k,v.net]))};
"""

ERC="""
if (typeof eda.sch_Drc?.check !== 'function') return {available:false};
const raw = await eda.sch_Drc.check(true,false,true);
if (typeof raw === 'boolean') return {available:true,passed:raw,mode:'boolean'};
if (!Array.isArray(raw)) return {available:true,passed:null,mode:'unrecognized'};
const counts={}, rules={}, examples={};
for(const x of raw) {
  const type=String(x.type ?? x.errorType ?? 'unclassified');
  const rule=String(x.rule ?? x.ruleName ?? x.code ?? x.errorCode ?? 'unclassified');
  counts[type]=(counts[type] ?? 0)+1;
  rules[rule]=(rules[rule] ?? 0)+1;
  const selected=examples[rule] ?? (examples[rule]=[]);
  if(selected.length<(type==='warn' ? 1 : 5)) selected.push(x);
}
return {available:true,passed:raw.length===0,mode:'details',count:raw.length,counts,rules,examples};
"""

STYLE="""
const map=new Map(a.styles.map(x=>[x.id,x]));
const found=new Set();
for(const [id,p] of map) {
   const ids=await eda.sch_PrimitiveAttribute.getAllPrimitiveId(id);
   const attrs=ids.length ? await eda.sch_PrimitiveAttribute.get(ids) : [];
   const labels=attrs.filter(x=>['Name','NET'].includes(x.getState_Key()));
   if(!labels.length) throw Error('wire has no NET property: '+id);
   for(const label of labels) {
      const opts={};
      if(label.getState_Value()!==p.net) opts.value=p.net;
      if(p.label) {
         [opts.x,opts.y]=p.label;
         // The caller converts document size to the editor API units.
         opts.fontSize=p.size;
         opts.valueVisible=true;
         opts.rotation=p.rotation;
         opts.alignMode=6; // center-bottom on the wire
      }else{
         opts.valueVisible=false;
      }
      await eda.sch_PrimitiveAttribute.modify(label.getState_PrimitiveId(),opts);
   }
   found.add(id);
}
return found.size;
"""


def wires_input(p):
    h=p["height"]
    def line(w):
        chains=[[z for x,y in b for z in (x,h-y)] for b in paths(w)]
        return chains if len(chains)>1 else chains[0]
    return [{"net":w["net"],"line":line(w)} for w in p["wires"]]


def saved_inventory(docs):
    placements=Counter()
    nc=Counter()
    for title,_,path in docs:
        lib=documents(path)
        rows=page_rows(lib)
        aa=attributes(rows)
        for kind,cid,body in rows:
            if kind!="COMPONENT":
                continue
            a=aa[cid]
            def val(name): return a.get(name,{}).get("value")
            if val("Global Net Name"):continue
            ref,unit,sym=val("Designator"),body.get("partId"),val("Symbol")
            x,y=api_point(body)
            placements[title,ref,unit,sym,val("Device"),val("Footprint"),x,y,body.get("rotation") or 0,
                       bool(body.get('isMirror'))]+=1
            if sym not in lib:
                raise ValueError(f"{title}: {ref} has no embedded symbol {sym}")
            for pin,(pid,_) in symbol_pins(lib[sym][1],unit).items():
                marker=aa.get(f"{cid}-{pid}",{}).get("NO_CONNECT",{})
                if marker.get("value") in (True,"yes","true","1"):
                    nc[ref,pin]+=1
    return placements,nc


def saved_keepout(docs,rows,attrs,height):
    units=[]
    for kind,id_,body in rows:
        if kind!='COMPONENT':continue
        properties=attrs[id_]
        ref=properties.get('Designator',{}).get('value')
        if not ref or properties.get('Global Net Name'):continue
        symbol=properties.get('Symbol',{}).get('value')
        unit=body['partId']
        lib=docs[symbol][1]
        rot=(body.get('rotation') or 0)%360
        mirror=bool(body.get('isMirror'))
        x,y=api_point(body); origin=(x,height-y)
        box=outline(lib,unit,rot,mirror)
        pins=[]
        for pin,(_,definition) in symbol_pins(lib,unit).items():
            tip,_,stem=pin_points(definition,rot,mirror)
            pins.append({'pin':pin,'at':plus(tip,origin),'stem':plus(stem,origin)})
        units.append({'ref':ref,'glyph':Rect(*box).at(origin).arr() if box else None,'pins':pins})
    return list(blockers(units))


def saved_drawing(pg,path):
    """Check native wire geometry independently of netlists that can pass via labels."""
    docs=documents(path)
    rows=page_rows(docs)
    aa=attributes(rows)
    h=pg['height']
    expected_flags=Counter((w['net'],w['flag']['at'][0],h-w['flag']['at'][1])
                           for w in pg['wires'] if 'flag' in w)
    actual_flags=Counter((aa[i]['Global Net Name']['value'],*api_point(b)) for k,i,b in rows
                         if k=='COMPONENT' and aa[i].get('Global Net Name'))
    actual={}
    native_groups={}
    for k,_,b in rows:
        if k!='LINE' or not b.get('lineGroup'):continue
        wid=b['lineGroup']
        net=aa[wid].get('NET',{}).get('value')
        if net:
            a=api_point(b,'startX','startY'); z=api_point(b,'endX','endY')
            segment=tuple(sorted((a,z)))
            actual.setdefault(net,set()).add(segment)
            native_groups.setdefault(net,{}).setdefault(wid,set()).add(segment)
    visible=[b for k,_,b in rows if k=='ATTR' and b.get('key')=='NET' and b.get('valueVisible') is True]
    named=len(visible)
    sizes={}
    for wire in pg['wires']:
        if wire.get('label') is not None and 'size' in wire:
            sizes.setdefault(wire['net'],set()).add(wire['size'])
    wrong_sizes=[(b.get('value'),b.get('fontSize')) for b in visible
                 if b.get('value') in sizes and b.get('fontSize') not in sizes[b.get('value')]]
    def intervals(lines):
        dims={}
        for a,b in lines:
            if a[0]==b[0]: key=(0,a[0]); pair=sorted([a[1],b[1]])
            elif a[1]==b[1]: key=(1,a[1]); pair=sorted([a[0],b[0]])
            else: raise ValueError(f"{path.name}: native wire is not orthogonal")
            dims.setdefault(key,[]).append(pair)
        for key,value in dims.items():
            merged=[]
            for lo,hi in sorted(value):
                if merged and lo<=merged[-1][1]: merged[-1][1]=max(hi,merged[-1][1])
                else: merged.append([lo,hi])
            dims[key]=merged
        return dims
    wanted={}
    for w in pg['wires']:
        wanted.setdefault(w['net'],[]).extend(((a[0],h-a[1]),(b[0],h-b[1])) for a,b in segments(w))
    different=[net for net in sorted(wanted.keys()|actual.keys())
               if intervals(wanted.get(net,[])) != intervals(actual.get(net,[]))]
    def islands(lines):
        neighbors={}
        for a,b in lines:
            neighbors.setdefault(a,set()).add(b)
            neighbors.setdefault(b,set()).add(a)
        unvisited=set(neighbors)
        while unvisited:
            found=set(); stack=[unvisited.pop()]
            while stack:
                q=stack.pop()
                if q in found:continue
                found.add(q)
                stack.extend(neighbors[q]-found)
            unvisited.difference_update(found)
            yield [(a,b) for a,b in lines if a in found]
    components={net:[component for lines in groups.values() for component in islands(lines)]
                for net,groups in native_groups.items()}
    terminals={(u['ref'],s['pin']):(s['at'][0],h-s['at'][1]) for block in pg['blocks']
               for u in block['units'] for s in u['pins']}
    disconnected=[]
    for w in pg['wires']:
        if len(w['pin_ids'])<2 and 'flag' not in w:continue
        sites=[terminals[tuple(pin)] for pin in w['pin_ids']]
        if 'flag' in w:
            x,y=w['flag']['at']; sites.append((x,h-y))
        if not any(all(any(intersects(a,b,p,p) for a,b in island) for p in sites)
                   for island in components.get(w['net'],[])):
            disconnected.append({'net':w['net'],'pins':w['pin_ids']})
    keepout=saved_keepout(docs,rows,aa,h)
    through=[]
    contacts={}
    for w in pg['wires']:contacts.setdefault(w['net'],set()).update(map(tuple,w['pin_ids']))
    for net,lines in sorted(actual.items()):
        for (x,y),(r,d) in sorted(lines):
            a,b=(x,h-y),(r,h-d)
            bad=obstruction(a,b,contacts.get(net,()),keepout)
            if bad:through.append({'net':net,'hits':bad,'line':[a,b]})
    return {'wire_shapes_match':not different,'wire_shape_differences':different,
            'local_circuits_match':not disconnected,'local_circuit_differences':disconnected,
            'symbol_clearance_match':not through,'wires_through_symbols':through,
            'flags_match':expected_flags==actual_flags,'power_flags':sum(actual_flags.values()),
            'visible_net_labels':named,'label_size_match':not wrong_sizes,'wrong_label_sizes':wrong_sizes,'native_wires':sum(k=='WIRE' for k,_,_ in rows)}


def planned_inventory(plan,data):
    placed=Counter((p['name'],u['ref'],u['unit'],u['symbol'],u['device'],u.get('footprint'),
                    u['at'][0],p['height']-u['at'][1],u.get('rotation',0),bool(u.get('mirror'))) for p in plan['pages']
                   for b in p['blocks'] for u in b['units'])
    nc=Counter((p['ref'],i) for p in data['parts'] for i in p['nc'])
    return placed,nc


def drawing_ok(p):
    return p.get('label_size_match',True) and all(p[k] for k in ('wire_shapes_match','flags_match','local_circuits_match','symbol_clearance_match'))


def unfinished_pages(plan,data,docs,contest_title):
    """Resume only with the original symbols and only on undrawn pages."""
    if planned_inventory(plan,data)!=saved_inventory(docs):
        raise ValueError("the saved symbol placement or NC differs from the original seed")
    result=[]
    for pg,(title,uid,file) in zip(plan['pages'],docs,strict=True):
        if pg['name']!=title:
            raise ValueError(f"wrong saved page: {title}")
        rows=page_rows(documents(file))
        text={b.get('value',b.get('text')) for k,_,b in rows if k=='TEXT'}
        frame=any(k=='RECT' for k,_,_ in rows)
        stamped=set(contest_lines(contest_title))<=text if contest_title else frame
        if stamped and drawing_ok(saved_drawing(pg,file)):
            continue
        if frame or any(k in {'WIRE','LINE'} for k,_,_ in rows):
            raise ValueError(f"{title} is partly drawn or edited; inspect it before resuming")
        result.append((pg,(title,uid,file)))
    return result


def select_schematic(plan, data, docs):
    """Project a combined layout onto one schematic, preserving its native page order."""
    titles = [t for t, _, _ in docs]
    by_name = {pg["name"]: pg for pg in plan["pages"]}
    if len(by_name) != len(plan["pages"]) or len(set(titles)) != len(titles):
        raise ValueError("ambiguous page names, use one plan per schematic")
    missing = set(titles) - by_name.keys()
    if missing:
        raise ValueError(f"missing pages in plan: {sorted(missing)}")
    chosen = [by_name[t] for t in titles]
    def refs(group):
        return {u["ref"] for pg in group for b in pg["blocks"] for u in b["units"]}
    used = refs(chosen)
    rest = refs(pg for pg in plan["pages"] if pg["name"] not in titles)
    if used & rest:
        raise ValueError(f"shared designators across schematics: {sorted(used & rest)}")
    all_refs = [p["ref"] for p in data["parts"]]
    if len(set(all_refs)) != len(all_refs) or set(all_refs) != used | rest:
        raise ValueError("circuit and plan designators differ")
    parts = [p for p in data["parts"] if p["ref"] in used]
    subset = dict(plan, pages=chosen, parts=len(parts),
                  connected_pins=sum(len(p["nets"]) for p in parts))
    for field in ("local_wires", "visible_labels", "power_flags"):
        subset[field] = sum(pg.get(field, 0) for pg in chosen)
    return subset, dict(data, parts=parts)


def verify_project(plan,data,index,bridge,report,*,contest_title=None,erc=False,schematic=None):
    docs=pages(index,schematic)
    total_pages=len(read_json(index)["profile"]["sheets"])
    if schematic is not None:
        plan,data=select_schematic(plan,data,docs)
        report.update(schematic=schematic,parts=plan["parts"],pins=plan["connected_pins"])
    report["project_page_count"]=total_pages
    report['pages']=[]
    for pg,(title,_,file) in zip(plan['pages'],docs,strict=True):
        if title!=pg['name']:raise ValueError(f'wrong saved page: {title}, expected {pg["name"]}')
        result={'page':title,'direct_block_wires':pg['local_wires'],**saved_drawing(pg,file)}
        if contest_title:
            rows=page_rows(documents(file))
            found={b.get("value",b.get("text")) for k,_,b in rows if k=="TEXT"}
            result["contest_title_match"]=set(contest_lines(contest_title))<=found
        report['pages'].append(result)
    with bridge.session(index):
        ctx=bridge.open_page(docs[0][1],total_pages)
        report['editor']=ctx['version']
        actual=bridge.on(ctx,docs[0][1],NETLIST)
        if erc:
            try:
                report["native_erc"]=bridge.on(ctx,docs[0][1],ERC)
            except RuntimeError as exc:
                report["native_erc"]={"available":False,"error":str(exc)}
    json_write(bridge.where/'native-netlist.json',actual)
    expected={(r['ref'],p):n for r in data['parts'] for p,n in r['nets'].items()}
    pin=map_nets(actual)
    d=[[r,p,expected.get((r,p)),pin.get((r,p))] for r,p in sorted(expected.keys()|pin.keys())
       if expected.get((r,p))!=pin.get((r,p))]
    actual_locations,actual_nc=saved_inventory(docs)
    planned_locations,planned_nc=planned_inventory(plan,data)
    report.update({
        'expected_nc':sum(planned_nc.values()),'actual_nc':sum(actual_nc.values()),
        'missing_nc':sorted((planned_nc-actual_nc).elements()),'extra_nc':sorted((actual_nc-planned_nc).elements()),
        'placement_match':actual_locations==planned_locations,'symbols_readback':sum(actual_locations.values()),
        'same_parts':sorted(r['ref'] for r in data['parts'])==sorted(actual['parts']),
        'connected_pins_readback':len(pin),'exact_pin_net_match':not d,'differences':d,
        'native_drawing_match':all(map(drawing_ok,report['pages'])), 'project':index.name})
    report['ok']=(report['same_parts'] and not d and actual_nc==planned_nc
                  and report['placement_match'] and report['native_drawing_match']
                  and all(p.get("contest_title_match",True) for p in report["pages"]))
    print(f'原生读回 {len(pin)} 个接网引脚，差异 {len(d)} 处',flush=True)


def contest_lines(name):
    return ["项目名称 "+name,"嘉立创AI驱动硬件开发","工具生态热身赛。参赛人 陈晶"]


def attribute_size(size,version):
    """4.1.69 multiplies NET attribute font sizes by 100. 4.1.128 takes document units."""
    return size if str(version).split("-")[0]=="4.1.128" else size/100


def paint_schematic_page(pg,bridge,ctx,uuid,page_count,paper,project,contest_title):
    """Draw the wires, flags and annotations through the official editor CLI."""
    simple=wires_input(pg)
    ids=[]
    for i in range(0,len(simple),48):
        ids+=bridge.on(ctx,uuid,DRAW_WIRES,{"wires":simple[i:i+48]})
    if len(ids)!=len(simple):raise RuntimeError("not all wires were drawn")
    canonical={}
    for id_,w in zip(ids,pg["wires"],strict=True):
        p=dict(w)
        old=canonical.setdefault(id_,p)
        if old["net"]!=w["net"]:raise RuntimeError(f"CLI merged different nets on {pg['name']}")
        if old.get("label") is None and w.get("label") is not None:
            canonical[id_]=p
    display=[]
    h=pg["height"]
    for id_,w in canonical.items():
        show=w.get("label")
        display.append(dict(id=id_,net=w["net"],label=[show[0],h-show[1]] if show else None,
                            rotation=w["rotation"],size=attribute_size(w["size"],ctx["version"])))
    for i in range(0,len(display),44):
        bridge.on(ctx,uuid,STYLE,{"styles":display[i:i+44]})
    flags=[{'kind':w['flag']['kind'],'net':w['net'],'x':w['flag']['at'][0],'y':h-w['flag']['at'][1]}
           for w in pg['wires'] if 'flag' in w]
    for i in range(0,len(flags),44):
        bridge.on(ctx,uuid,DRAW_FLAGS,{"flags":flags[i:i+44]})
    rbox=[[8,h-8,pg["width"]-16,h-16]]
    headings=[]
    for b in pg["blocks"]:
        x,y,r,d=b["frame"]
        rbox.append([x,h-y,r-x,d-y])
        headings.append({"x":x+10,"y":h-y-15,"text":b["title"],"size":11})
    for block in pg["blocks"]:
        headings.extend({**a,"y":h-a["y"]} for a in block.get("captions",()))
    for k,note in enumerate(dict.fromkeys(b["note"] for b in pg["blocks"] if b.get("note"))):
        headings.append({"x":33,"y":82-18*k,"text":note,"size":9})
    if contest_title:
        rbox.append([pg["width"]-445,104,417,78])
        x=pg["width"]-433
        for j,txt in enumerate([*contest_lines(contest_title),f"{pg['name']} / {page_count}    {paper}"]):
            headings.append({"x":x,"y":88-17*j,"text":txt,"size":12 if j==0 else 9})
    else:
        rbox.append([pg["width"]-330,87,302,57])
        headings.append({"x":pg["width"]-319,"y":69,"text":project,"size":12})
        headings.append({"x":pg["width"]-319,"y":49,"text":f"{pg['name']} / {page_count}    {paper}","size":9})
    bridge.on(ctx,uuid,ANNOTATE,{"boxes":rbox,"titles":headings})
    return len(ids)


def draw_layout(plan,data,catalog,base,cli,*,audit_dir=None,contest_title=None,erc=False,resume=False):
    if contest_title and (len(contest_title)>35 or any(c in contest_title for c in "\r\n")):
        raise ValueError("contest title must be a short single-line project name")
    index=base/(plan['project']+'.eprj3') if resume else write_seed(base,plan,catalog,display_name=contest_title)
    tmp=audit_dir or base/"cli-audit"
    tmp.mkdir(parents=True)
    bridge=Bridge(cli,tmp)
    docs=pages(index)
    out={"parts":plan["parts"],"pins":plan["connected_pins"],"pages":[]}
    try:
        pending=unfinished_pages(plan,data,docs,contest_title) if resume else list(zip(plan['pages'],docs,strict=True))
        with (bridge.session(index) if pending else nullcontext()):
            ctx=None
            for pg,(title,uuid,file) in pending:
                if pg["name"]!=title:
                    raise ValueError(f'wrong sheet order: {title}, expected {pg["name"]}')
                ctx=bridge.open_page(uuid,len(docs),ctx)
                out["editor"]=ctx["version"]
                count=paint_schematic_page(pg,bridge,ctx,uuid,len(docs),plan["paper"],plan["project"],contest_title)
                if not file.is_file():raise RuntimeError(f"page was not persisted: {file}")
                print(f"{title} 保存，{count} 组导线",flush=True)
        verify_project(plan,data,index,bridge,out,contest_title=contest_title,erc=erc)
    except Exception as e:
        out["ok"]=False
        out["error"]=str(e)
        raise
    finally:
        json_write(tmp/"verification.json",out)
    return out["ok"]


def main():
    p=argparse.ArgumentParser(description="建立独立的项目骨架，用嘉立创 CLI 画线和保存，重开逐脚验收")
    p.add_argument("plan",type=Path)
    p.add_argument("--circuit",type=Path,required=True)
    p.add_argument("--catalog",type=Path)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--cli",default="lceda-pro")
    p.add_argument("--audit-dir",type=Path,help="单独保存给定此次运行的 CLI 验收目录")
    p.add_argument("--contest-title",help="为每页生成并验证比赛图签的实际项目名称")
    p.add_argument("--erc",action="store_true",help="同时记录官方客户端 ERC 能力及结果")
    p.add_argument("--schematic",help="仅验收指定原理图，按原理图名称或 UUID 选择")
    p.add_argument("--verify-only",action="store_true",help="重开已有的 --out 工程验收，不重新画图")
    a=p.parse_args()
    if a.schematic and not a.verify_only:p.error("--schematic requires --verify-only")
    if not a.verify_only and a.catalog is None:p.error("画图需要 --catalog")
    exe=shutil.which(a.cli)
    if not exe:p.error("找不到 lceda-pro")
    try:
        plan,data,base=read_json(a.plan),read_json(a.circuit),a.out.resolve()
        if a.verify_only:
            if not PROJECT_NAME.fullmatch(plan['project']) or base.name!=plan['project']:
                raise ValueError('待验收目录名须和计划中的项目名一致')
            index=base/(plan['project']+'.eprj3')
            if not index.is_file():raise ValueError(f"找不到待验收的工程 {index}")
            log=a.audit_dir.resolve() if a.audit_dir else Path(tempfile.mkdtemp(prefix='cli-recheck-',dir=base))
            if a.audit_dir:log.mkdir(parents=True,exist_ok=False)
            out={'ok':False,'parts':plan['parts'],'pins':plan['connected_pins']}
            try:
                verify_project(plan,data,index,Bridge(exe,log),out,contest_title=a.contest_title,erc=a.erc,schematic=a.schematic)
            finally:
                json_write(log/'verification.json',out)
                print(f"验收报告 {log/'verification.json'}")
            sys.exit(0 if out['ok'] else 1)
        sys.exit(0 if draw_layout(plan,data,read_json(a.catalog),base,exe,audit_dir=a.audit_dir,
                                  contest_title=a.contest_title,erc=a.erc) else 1)
    except (RuntimeError,ValueError,OSError) as e:
        print(str(e),file=sys.stderr)
        sys.exit(2)


if __name__=="__main__":
    main()
