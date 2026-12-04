"""Refresh embedded symbol artwork and re-place P05 through the official CLI."""

import argparse
from hashlib import sha256
import json
import os
import shutil
import subprocess
import sys
import time

from chipboard import HARDWARE, PROJECT, ROOT, TITLE, checked_run, circuit, layout_board, read
from native import Bridge, compact, paint_schematic_page, verify_project
from read_eda import attributes, documents, json_write, page_rows, pages, project_index


def glyph_refresh(raw,catalog):
    """Change only generated symbol artwork. Never rewrite sheet primitives."""
    ref_art={}
    for uid,doc in catalog.items():
        if doc["type"]!="SYMBOL":
            continue
        # Recognize the old generator's stroke by exact unit and endpoints.
        # Match the whole set before editing to preserve independently edited libraries.
        poly={}
        for kind,id_,body in doc["rows"]:
            if kind!="POLY" or len(body.get("points",()))!=2:
                continue
            a,b=body["points"]
            poly[(body["partId"],a["x"],a["y"],b["x"],b["y"])]=(id_,body)
        if poly:
            ref_art[uid]=poly
    lines=raw.decode("utf-8").splitlines(keepends=True)
    active=None
    start=0
    changes={}
    covered=set()
    count=0
    for i,s in enumerate(lines):
        if not s.strip():
            continue
        a,b=s.split("||",1)
        h=json.loads(a)
        if h["type"]=="DOCHEAD":
            if active and covered and covered!=ref_art[active].keys():
                raise ValueError(f"{active}: original artwork was partly edited")
            body=json.loads(b.rstrip().removesuffix("|"))
            active=body["uuid"] if body["docType"]=="SYMBOL" and body["uuid"] in ref_art else None
            start=i
            covered=set()
        if not active or h["type"]!="LINE":
            continue
        body=json.loads(b.rstrip().removesuffix("|") or "null")
        if body is None:
            continue  # A previous editor save can retain a deletion tombstone.
        key=tuple(body[k] for k in ("partId","startX","startY","endX","endY"))
        if key not in ref_art[active] or key in covered:
            raise ValueError(f"{active}: unrecognized or repeated symbol segment")
        id_,ink=ref_art[active][key]
        changes[i]=compact({**h,"type":"POLY","id":id_})+"||"+compact(ink)+"|\n"
        covered.add(key)
        count+=1
        # Increment the library revision, so a reopened client invalidates the old ink.
        if start not in changes:
            pre,record=lines[start].split("||",1)
            d=json.loads(record.rstrip().removesuffix("|"))
            version=max(int(d["version"])+1,int(time.time()*1000))
            changes[start]=pre+"||"+compact({**d,"version":str(version),"updateTime":version})+"|\n"
    if active and covered and covered!=ref_art[active].keys():
        raise ValueError(f"{active}: original artwork was partly edited")
    return "".join(changes.get(i,s) for i,s in enumerate(lines)).encode("utf-8"),count


def refresh_in_place(docs,catalog):
    by_file={}
    for title,_,file in docs:
        raw=file.read_bytes()
        new,n=glyph_refresh(raw,catalog)
        if n:
            by_file[file]=raw,new,n
    for file,(raw,_,_) in by_file.items():
        if file.read_bytes()!=raw:
            raise ValueError(f"{file.name} was edited while preparing the symbol refresh")
    done={}
    for file,(raw,new,n) in by_file.items():
        if file.read_bytes()!=raw:
            raise ValueError(f"{file.name} was edited during the symbol refresh")
        tmp=file.with_name(file.name+".symbols.tmp")
        with tmp.open("xb") as f:
            f.write(new)
        os.replace(tmp,file)
        done[file.stem]={"changed_symbol_strokes":n,"before":sha256(raw).hexdigest(),"after":sha256(new).hexdigest()}
    return done


def inventory_for_edit(pg,file):
    rows=page_rows(documents(file))
    attrs=attributes(rows)
    typed={"wires":[],"flags":[],"boxes":[],"text":[]}
    points={}
    for kind,id_,body in rows:
        if kind=="WIRE":
            typed["wires"].append(id_)
        elif kind=="RECT":
            typed["boxes"].append(id_)
        elif kind=="TEXT":
            typed["text"].append(id_)
        elif kind=="COMPONENT":
            at=attrs[id_]
            ref=at.get("Designator",{}).get("value")
            if ref:
                if ref in points:
                    raise ValueError(f"P05 duplicate component {ref}")
                points[ref]=(id_,body,at)
            elif at.get("Global Net Name",{}).get("value"):
                typed["flags"].append(id_)
            else:
                raise ValueError("unrecognized component on P05")
    h=pg["height"]
    targets=[]
    for block in pg["blocks"]:
        for u in block["units"]:
            cid,old,at=points.pop(u["ref"])
            if old["partId"]!=u["unit"] or at["Symbol"]["value"]!=u["symbol"] or at["Device"]["value"]!=u["device"]:
                raise ValueError(f"{u['ref']} differs from the existing component")
            targets.append({"id":cid,"ref":u["ref"],"x":u["at"][0],"y":h-u["at"][1],"rotation":u["rotation"],
                            "mirror":u["mirror"],"tag":[u["tag_at"][0],h-u["tag_at"][1]],
                            "value":[u["value_at"][0],h-u["value_at"][1]]})
    if points:
        raise ValueError(f"P05 has extra parts {sorted(points)}")
    return typed,targets


DROP_AND_GUARD="""
const codes=a.old;
const toIds=items=>items.map(c=>c.getState_PrimitiveId()).sort();
const equal=(a,b)=>JSON.stringify([...a].sort())===JSON.stringify([...b].sort());
const comps=await eda.sch_PrimitiveComponent.getAll();
const boxes=await eda.sch_PrimitiveRectangle.getAll();
const texts=await eda.sch_PrimitiveText.getAll();
const wires=await eda.sch_PrimitiveWire.getAll();
if(!equal(toIds(comps),[...a.parts,...codes.flags]) || !equal(toIds(boxes),codes.boxes) ||
   !equal(toIds(texts),codes.text) || !equal(toIds(wires),codes.wires))
  throw Error('live P05 differs from the preflight inventory; nothing removed');
for(const [key,api] of [['wires',eda.sch_PrimitiveWire],['flags',eda.sch_PrimitiveComponent],
                        ['boxes',eda.sch_PrimitiveRectangle]]) {
    if(codes[key].length && !await api.delete(codes[key])) throw Error('cannot remove old '+key);
}
for(const id of codes.text)
    if(!await eda.sch_PrimitiveText.delete(id)) throw Error('cannot remove prior text '+id);
const left=toIds(await eda.sch_PrimitiveText.getAll());
if(codes.text.some(id=>left.includes(id)))throw Error('old annotations were not removed');
return Object.fromEntries(Object.entries(codes).map(([k,v])=>[k,v.length]));
"""


PLACE="""
const edits=[];
for(const u of a.parts){
  const q=await eda.sch_PrimitiveComponent.modify(u.id,{x:u.x,y:u.y,rotation:u.rotation,mirror:u.mirror});
  if(!q)throw Error('cannot place '+u.ref);
  const ids=await eda.sch_PrimitiveAttribute.getAllPrimitiveId(u.id);
  const attrs=await eda.sch_PrimitiveAttribute.get(ids);
  for(const p of attrs){
    const k=p.getState_Key();
    const target=k==='Designator'?u.tag:(k==='Name'?u.value:null);
    if(target && !await eda.sch_PrimitiveAttribute.modify(p.getState_PrimitiveId(),{
        x:target[0],y:target[1],rotation:0,valueVisible:true,
    })) throw Error('cannot annotate '+u.ref+' '+k);
  }
  edits.push({ref:u.ref,id:u.id,position:[u.x,u.y],rotation:u.rotation});
}
return edits;
"""


REMOVE_STALE_TEXT=r"""
const f=eda.sys_FileManager;
const src=await f.getDocumentSource();
let n=0;
const rows=src.split('\n').filter(line=>{
    if(!line.trim())return true;
    const h=JSON.parse(line.split('||')[0]);
    if(h.type==='TEXT'&&a.ids.includes(h.id)){n++;return false;}
    return true;
});
if(n!==a.ids.length)throw Error('unexpected outdated annotation inventory');
if(!await f.setDocumentSource(rows.join('\n')))throw Error('editor rejected text cleanup');
await eda.sch_Document.save();
await pause(2500);
return n;
"""


def obsolete_texts(file, ids):
    return {i for k,i,_ in page_rows(documents(file)) if k=="TEXT" and i in ids}


def repair(plan,data,catalog,index,bridge):
    docs=pages(index)
    pg=plan["pages"][4]
    title,uid,file=docs[4]
    if title!=pg["name"] or title!="P05":
        raise ValueError("This repair is for the original P05")
    codes,targets=inventory_for_edit(pg,file)
    glyphs=refresh_in_place(docs,catalog)
    json_write(bridge.where/"symbol-library-refresh.json",glyphs)
    with bridge.session(index):
        ctx=bridge.open_page(uid,len(docs))
        removed=bridge.on(ctx,uid,DROP_AND_GUARD,{"parts":[u["id"] for u in targets],"old":codes})
        placed=[]
        for n in range(0,len(targets),20):
            placed.extend(bridge.on(ctx,uid,PLACE,{"parts":targets[n:n+20]}))
        if len(placed)!=len(targets):
            raise RuntimeError("Not all original parts were re-placed")
        w=paint_schematic_page(pg,bridge,ctx,uid,len(docs),plan["paper"],PROJECT,TITLE)
    # 4.1.69 can remove TEXT from the canvas without persisting its deletion.
    # Clean only those old IDs through the editor, never the new annotations.
    stale=obsolete_texts(file,codes["text"])
    cleaned=0
    if stale:
        with bridge.session(index):
            ctx=bridge.open_page(uid,len(docs))
            cleaned=bridge.on(ctx,uid,REMOVE_STALE_TEXT,{"ids":sorted(stale)})
        if obsolete_texts(file,codes["text"]):
            raise RuntimeError("the old text did not disappear from the saved P05")
    json_write(bridge.where/"cli-p05-placement.json",
               {"removed":removed,"placed":placed,"native_wire_groups":w,"stale_text_records_cleaned":cleaned})
    report={"ok":False}
    try:
        verify_project(plan,data,index,bridge,report,contest_title=TITLE,erc=True)
    finally:
        json_write(bridge.where/"verification.json",report)
    if not report["ok"]:
        raise RuntimeError("Native re-open verification failed")


def main():
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--run",required=True)
    a=arg.parse_args()
    branch=subprocess.check_output(["git","branch","--show-current"],cwd=ROOT,text=True).strip()
    check=subprocess.check_output(["git","status","--porcelain","--",HARDWARE.relative_to(ROOT).as_posix()],
                                  cwd=ROOT,text=True).strip()
    if branch!="main" or check:
        raise SystemExit("Use the sample in a clean main-branch project before rewriting P05")
    folder=checked_run(a.run)
    cli=shutil.which("lceda-pro")
    if not cli:
        raise SystemExit("找不到嘉立创官方 lceda-pro")
    data,catalog,rules,_=circuit(read())
    plan=layout_board(data,catalog,rules)
    json_write(folder/"layout.json",plan)
    bridge=Bridge(cli,folder)
    repair(plan,data,catalog["documents"],project_index(HARDWARE),bridge)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
