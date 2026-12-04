"""Turn locked evidence into an EasyEDA library draft and verify native readback."""

from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ..eda import InputError
from ..geometry import MILS
from .evidence import BGA_ROWS, QFN_UNITS, audit, ball_index, demand, json_read, json_write, qfn_index
from .stencil import native_bounds, verify_windows, windows


def safe_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def tool_path(explicit=None):
    requested = explicit or os.environ.get("EASYEDATOOL") or "easyedatool"
    resolved = shutil.which(str(requested))
    demand(resolved is not None, "找不到 EasyEdaTool，使用 --tool 或 EASYEDATOOL 指定路径")
    return resolved


def invoke(exe, *args, logfile=None, ok=(0,)):
    p = subprocess.run([str(exe), *map(str,args)], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=False)
    if logfile:
        safe_write(logfile, p.stdout+p.stderr)
    demand(p.returncode in ok, f"EasyEdaTool {args[0]} 退出 {p.returncode}：{(p.stderr or p.stdout).strip()[-1600:]}")
    return p


def raw_records(doc):
    out={}
    for line in doc:
        h,s,b=line.partition("||")
        demand(bool(s), "库文档记录缺分隔")
        h=json.loads(h)
        b=b.strip().removesuffix("|")
        b=json.loads(b) if b else None
        k=h.get("id")
        if k is None:
            continue
        demand(isinstance(k,str) and type(h.get("ticket")) is int,"库记录 id 或 ticket 无法定位")
        if k not in out or out[k][0]["ticket"] < h["ticket"]:
            out[k]=h,b
        elif out[k][0]["ticket"] == h["ticket"]:
            demand(out[k] == (h,b),f"库记录 {k} 同票冲突")
    return [(h,b) for h,b in out.values() if b is not None]


def read_symbol(data):
    pins=set()
    attrs={}
    for h,b in raw_records(data["symbolDoc"]):
        if h["type"]=="PIN":
            pins.add(h["id"])
        if h["type"]=="ATTR" and b.get("key") in ("Pin Number","Pin Name","Pin Type"):
            d=attrs.setdefault(b["parentId"],{})
            demand(b["key"] not in d, f"符号脚 {b['parentId']} 同属性重复")
            d[b["key"]]=b["value"]
    demand(set(attrs)==pins,"库符号脚与引脚属性不完整")
    by_number={x["Pin Number"]:{"label":x["Pin Name"],"type":x["Pin Type"]} for x in attrs.values()}
    demand(len(by_number)==len(pins),"库符号脚号重复")
    return by_number


def read_pads(data):
    result={}
    for h,b in raw_records(data["footprintDoc"]):
        if h["type"]=="PAD":
            n=b["num"]
            demand(n not in result and b.get("layerId")==1 and not b.get("hole"), f"{n} 不是唯一的顶面表贴铜盘")
            result[n]=b
    demand(bool(result),"库封装无可核对铜盘")
    return result


def _origin(data):
    canvases=[b for h,b in raw_records(data["footprintDoc"]) if h["type"]=="CANVAS"]
    demand(len(canvases)==1, "封装原点未唯一定位")
    return tuple(canvases[0].get(k,0.0)*MILS for k in ("originX","originY"))


def _center(p, origin):
    return p["centerX"]*MILS-origin[0], p["centerY"]*MILS-origin[1]


def _pattern(spec,data,balls):
    pads=read_pads(data)
    demand(set(pads)==set(balls), "库铜盘集合与数据手册不同")
    pitch=spec["package"]["pitch_mm"]
    origin=_origin(data)
    errors=[]
    if spec["layout"]=="bga-dual":
        for b,p in pads.items():
            r,c=ball_index(b)
            x,y=_center(p,origin)
            shape=p["defaultPad"]
            land=spec["package"]["catalog_land_mm"]
            demand(shape["padType"] in ("ELLIPSE","ROUND") and
                   all(abs(shape[k]*MILS-land)<.002 for k in ("width","height")),
                   f"{b} 的铜盘直径或形状与对照不符")
            errors.append(max(abs(x-(c-16.5)*pitch),abs(y-(16.5-r)*pitch)))
        report={"alignment":"A1 upper-left, top view", "ball_count":len(pads)}
    else:
        for i in range(68):
            x,y=_center(pads[str(i+1)],origin)
            t=(i%17-8)*pitch
            a,sign=((-x,-1),( -y,1),(x,1),(y,-1))[i//17]
            tang=y if i//17 in (0,2) else x
            demand(3.0<a<3.7,f"QFN{i+1} 不在正确的边")
            errors.append(abs(tang-sign*t))
        ep=pads[spec["package"]["ep_pad"]]
        demand(max(abs(v) for v in _center(ep,origin))<.002, "QFN EP 铜盘未居中")
        demand(ep["defaultPad"]["padType"]=="RECT" and abs(ep.get("padAngle",0))<.001, "EP 铜盘不是可验证的正交矩形")
        sz=[ep["defaultPad"][k]*MILS for k in ("width","height")]
        demand(all(abs(v-spec["package"]["catalog_land_mm"])<.005 for v in sz),"EP 铜盘尺寸与锁定库规格不同")
        report={"alignment":"pin 1 upper-left, top view","lead_count":68,"ep_pad":"69","ep_copper_mm":sz}
    report["max_center_or_pitch_deviation_mm"]=max(errors)
    demand(max(errors)<.002, "焊盘中心、间距或方向不符")
    return report


def _record(h,b):
    compact={"ensure_ascii":False,"separators":(",",":")}
    return json.dumps(h,**compact)+"||"+json.dumps(b,**compact)+"|"


def _ep_stencil(spec, data, name, geom):
    origin = _origin(data)
    demand(max(map(abs,origin))<.001,"钢网生成需要已核对的封装原点")
    padnum=spec["package"]["ep_pad"]
    w,height=geom["ep_copper_mm"]
    plan, report=windows(w,height,spec["trial_stencil"])
    doc=data["footprintDoc"]
    active=raw_records(doc)
    paste=[(h,b) for h,b in active if h["type"]=="FILL" and b.get("layerId")==7]
    def central(b):
        x,y,r,t=native_bounds(b)
        return x > -w/2 and r < w/2 and y > -height/2 and t < height/2
    old=[(h,b) for h,b in paste if central(b)]
    demand(len(paste)==69 and len(old)==1, "原厂库没有可唯一替换的 EP 整窗或周边钢网开口")
    oa,ob=old[0]
    x,y,r,t=native_bounds(ob)
    report["catalog_ep_area_fraction"]=(r-x)*(t-y)/(w*height)
    # Keep the catalog geometry, replacing only the central stencil graphic.
    # Suppress pad-generated paste as well or the exported large aperture fills the gaps.
    new_id=hashlib.sha256((data["footprintUuid"]+"|"+name).encode()).hexdigest()[:16]
    result=[]
    max_ticket=max(h["ticket"] for h,b in active)
    for line in doc:
        h, _, s=line.partition("||")
        h=json.loads(h); b=json.loads(s.removesuffix("|"))
        if h.get("id")==oa["id"]:
            continue
        if h["type"]=="DOCHEAD":
            b["uuid"]=new_id
        if h["type"]=="META" and "title" in b:
            b["title"]=name
        if h["type"]=="PAD" and b["num"]==padnum:
            b["topPasteExpansion"]=b["bottomPasteExpansion"]=-1000.0
        result.append(_record(h,b))
    for i,p in enumerate(plan,1):
        uid=hashlib.sha256(f"{new_id}/paste/{i}".encode()).hexdigest()[:16]
        h={"type":"FILL","ticket":max_ticket+i,"id":uid}
        result.append(_record(h,{**ob,"path":p.path(),"zIndex":max_ticket+i}))
    output={k:v for k,v in data.items() if k!="model3d"}
    output.update({"footprintUuid":new_id,"name":name,"description":"目录铜盘，EP 分窗工艺验证草稿","footprintDoc":result})
    after=[b for h,b in raw_records(result) if h["type"]=="FILL" and b.get("layerId")==7 and central(b)]
    verify_windows(after,plan,"库封装")
    before_pads, after_pads=read_pads(data),read_pads(output)
    def no_paste_override(p):
        return {k:v for k,v in p.items() if k not in ("topPasteExpansion","bottomPasteExpansion")}
    demand(set(before_pads)==set(after_pads) and
           all(no_paste_override(before_pads[k])==no_paste_override(after_pads[k]) for k in before_pads)
           and after_pads[padnum]["topPasteExpansion"]==after_pads[padnum]["bottomPasteExpansion"]==-1000.0,
           "钢网改动意外影响铜盘集合或没有关闭自动 EP 开窗")
    report.update({"lead_apertures_preserved":len(paste)-1,"native_ep_apertures":len(after),"native_ep_pad_auto_paste":False})
    return output,report


def _bga_definition(spec, map_, title):
    p=spec["package"]
    absent=[f"{b}{c}" for b in BGA_ROWS for c in range(1,35) if f"{b}{c}" not in map_]
    data={"name":title,"package":"bga","description":"球图与尺寸核验草稿","designator":"U?","collapsing":True,
          "source":p["dimension_source"],"pins":1088,"pitch":p["pitch_mm"],"rows":34,"columns":34,"missing":absent,
          "ball":p["ball_mm"],"body_length":p["body_x_mm"],"body_width":p["body_y_mm"],"height":p["height_mm"],
          "standoff":p["standoff_mm"],"land":p["catalog_land_mm"]}
    return "\n".join(f"{k} = {json.dumps(v,ensure_ascii=False)}" for k,v in data.items())+"\n"


def _definitions(dir, spec, name, evidence):
    pins = evidence["pins"]
    keys = {(v["group"],v["unit_chunk"]) for v in pins.values()}
    def order(k):
        return (QFN_UNITS.index(k[0]),k[1]) if spec["layout"]=="qfn-lead" else (k[0],k[1])
    groups = {k:f"U{n:02d}" for n,k in enumerate(sorted(keys,key=order),1)}
    rows = []
    for k,unit in groups.items():
        values=[(p,v) for p,v in pins.items() if (v["group"],v["unit_chunk"])==k]
        for i,(pin,v) in enumerate(values):
            rows.append((pin,v["display"],v["erc_candidate"] or "passive",unit,
                         "left" if i%2==0 else "right",
                         f"Datasheet PDF p{v['evidence']['page']} row {v['evidence']['row']}; "
                         + ("ERC draft" if v["erc_candidate"] else "UNVERIFIED TYPE")))
    symbols = dir/"symbols"
    symbols.mkdir()
    with (symbols/f"{name}.pins.csv").open("w",encoding="utf-8",newline="") as f:
        w=csv.writer(f)
        w.writerow(("number","name","type","unit","side","description"))
        w.writerows(rows)
    config=f'name = "{name}"\ndesignator = "U?"\ndescription = "Datasheet evidence draft – no manufacturing release"\n'
    for (g,i),unit in groups.items():
        title=g if len([k for k in groups if k[0]==g])==1 else f"{g} {i}"
        config+=f'\n[[unit]]\nname = "{unit}"\ntitle = {json.dumps(title,ensure_ascii=False)}\n'
    safe_write(symbols/f"{name}.toml",config)
    safe_write(dir/"parts"/"_draft"/name/"part.toml",
               f'name = "{name}"\ndescription = "Validation draft; not for fabrication"\ncategory = "IC"\n'
               f'symbol = "{name}"\nfootprint = "{name}"\nstatus = "draft"\n\n[[mpn]]\n'
               f'manufacturer = {json.dumps(spec["maker"])}\npart = "{spec["mpn"].upper()}"\n')
    return {u:{"function":g,"chunk":i,"pins":[x[0] for x in rows if x[3]==u]} for (g,i),u in groups.items()}


def build(spec, sources_dir, catalog_dir, dest, exe):
    dest=dest.resolve()
    demand(not dest.exists(),f"输出已存在，不覆盖 {dest}")
    dest.parent.mkdir(parents=True,exist_ok=True)
    ev=audit(spec,sources_dir)
    cat=spec["catalog"]
    original=json_read(catalog_dir/"footprints"/(cat["footprint"]+".json"))
    cs=read_symbol(json_read(catalog_dir/"symbols"/(cat["symbol"]+".json")))
    demand(set(cs)==set(ev["pins"]),"供货库符号焊盘集合与数据手册不同")
    ev["catalog"]=cat
    ev["catalog_types"]=Counter(v["type"] for v in cs.values())
    ev["catalog_label_conflicts"]={b:[cs[b]["label"], p["evidence"]["label"]]
                                  for b,p in ev["pins"].items() if cs[b]["label"]!=p["evidence"]["label"]}
    ev["catalog_geometry"]=_pattern(spec,original,ev["pins"])
    ev["release"]={"allowed":False,"reasons":["器件库和工艺为验证草稿，未发布量产","实际板厂阻焊及贴装工艺尚未确认"]}
    if ev["electrical_review"] or ev["source_label_conflicts"] or ev["mode_index_conflicts"]:
        ev["release"]["reasons"].append("来源分歧和待定电气类型需要复核")
    if ev.get("unused",{}).get("duplicate_balls") or ev.get("unused",{}).get("missing_balls"):
        ev["release"]["reasons"].append("未用脚处理表有重复或缺漏")
    name=spec["id"].upper()+"_FACTORY_DRAFT"
    with TemporaryDirectory(dir=dest.parent,prefix=".factory-") as tmp:
        stage=Path(tmp)/dest.name
        lib=stage/"library"
        fpd=lib/"footprints"
        fpd.mkdir(parents=True)
        ev["unit_map"]=_definitions(lib,spec,name,ev)
        if spec["layout"]=="bga-dual":
            safe_write(fpd/f"{name}.toml",_bga_definition(spec,ev["pins"],name))
        else:
            fp,ev["stencil_trial"]=_ep_stencil(spec, original, name, ev["catalog_geometry"])
            json_write(fpd/f"{name}.json",fp)
        invoke(exe,"lib","build","--lib",lib,name,"--no-preview",logfile=stage/"native-build.log")
        own=json_read(fpd/f"{name}.json")
        sym=read_symbol(json_read(lib/"symbols"/(name+".json")))
        demand({p:v["label"] for p,v in sym.items()}=={p:v["display"] for p,v in ev["pins"].items()},
               "原生符号读回的脚号和显示名称不符")
        ev["generated_geometry"]=_pattern(spec,own,ev["pins"])
        ev["draft_part"]=name
        ev["generated_pin_types"]=Counter(x["type"] for x in sym.values())
        ev["pin_count"]=len(sym)
        json_write(stage/"evidence.json",ev)
        stage.rename(dest)
    return {"draft_part":name,"pins":ev["pin_count"],"units":len(ev["unit_map"]),
            "stencil_windows":ev.get("stencil_trial",{}).get("native_ep_apertures"),
            "production_release_allowed":False}
