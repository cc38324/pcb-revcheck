"""Package reviewed circuit slices and compose independent EasyEDA projects.

A routed slice is deliberately narrower than a whole-board importer. Copy
only complete named traces inside the reviewed region; read back the layout
and do not let the native writer silently drop or alter the selected copper.
"""

from collections import Counter, defaultdict
from copy import deepcopy
from math import dist
from pathlib import Path
import re

from ..board import read_geometry
from ..eda import component_attributes, locate_pcb, read_documents, read_pcb
from ..factory.evidence import demand
from ..geometry import MILS, Shape, closed_rings, number
from .common import address, digest, read_data, relative_source, signature


REF = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}\Z")
INSTANCE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}\Z")
COPPER_LAYERS = {1, 2, *range(15, 47)}
EPS_MM = 0.002
PORT_ROLES = {"in", "out", "io", "supply", "return", "passive"}


def _words(items, name):
    demand(isinstance(items, list) and all(isinstance(x, str) and x.strip() == x and x for x in items),
           f"{name} 须是非空文字的列表")
    demand(len(items) == len(set(items)), f"{name} 中有重复项")
    return items


def _part_map(design):
    items = design.get("parts", [])
    demand(isinstance(items, list), "parts 不是数组")
    out = {}
    for item in items:
        ref = item["ref"]
        demand(isinstance(ref, str) and REF.fullmatch(ref) and ref not in out, f"无效或重复位号 {ref}")
        nets = item.get("nets", {})
        demand(isinstance(nets, dict) and all(
            isinstance(k, str) and k and isinstance(v, str) and v and v.strip() == v for k, v in nets.items()
        ), f"{ref} 的 nets 必须逐脚写明确的非空网名，未接脚不放在 nets")
        out[ref] = item
    return out


def _binding(parts, refs):
    return {(r, p): n for r in refs for p, n in parts[r].get("nets", {}).items()}


def _board(path, name=None):
    pcb, index = locate_pcb(Path(path), name)
    pcb = pcb.resolve()
    doc, _ = read_documents(pcb.read_text(encoding="utf-8-sig"), pcb)
    return pcb, index.resolve() if index else None, doc


def stackup(doc):
    # LAYER_PHYS contains physical thickness/material/Dk/loss, not UI colors.
    values = sorted((r.id, {k:v for k,v in r.body.items() if k!="isKeepIsland"}) for r in doc.active("LAYER_PHYS"))
    demand(any(row.get("thickness",0)>0 and row.get("material") and row.get("permittivity") for _,row in values),
           "PCB 没有可读的物理叠层，不复制走线")
    return values


def _point(body, x, y):
    return (number(body[x], x) * MILS, number(body[y], y) * MILS)


def _entry(row):
    b = row.body
    if row.kind == "LINE" and b.get("layerId") in COPPER_LAYERS:
        p = _point(b, "startX", "startY")
        q = _point(b, "endX", "endY")
        w = number(b["width"], "线宽") * MILS
        demand(w > 0 and dist(p,q)>0, f"无效走线 {row.id}")
        return {"kind": "LINE", "layer": b["layerId"], "net": b["netName"],
                "points": sorted((p, q)), "size": [w]}
    if row.kind == "VIA":
        demand(b.get("viaType") == "NORMAL" and not b.get("unusedInnerLayers")
               and all(b.get(k) is None for k in ("topSolderExpansion", "bottomSolderExpansion")),
               f"{row.id} 有盲埋/特殊过孔或盖油属性，不降级复用")
        p = _point(b, "centerX", "centerY")
        d, drill = (number(b[k]) * MILS for k in ("viaDiameter", "holeDiameter"))
        demand(d > drill > 0, f"无效过孔 {row.id}")
        return {"kind": "VIA", "layer": None, "net": b["netName"],
                "points": [p], "size": [d, drill]}
    return None


def _route_inventory(doc, allowed):
    unsupported = {"ARC", "CARC", "POUR", "POURED", "FILL", "PLANE", "POLY", "PAD", "TEARDROP", "TRACK"}
    got = []
    for r in doc.active():
        b = r.body
        n = b.get("netName")
        if not isinstance(n, str) or n not in allowed:
            continue
        if r.kind in ("LINE", "VIA"):
            item = _entry(r)
            if item is not None:
                got.append(item)
        elif r.kind in unsupported and (r.kind in ("POURED", "PAD", "PLANE") or b.get("layerId") in COPPER_LAYERS):
            raise ValueError(f"{n} 包含未支持的 {r.kind} {r.id}，当前不能完整复用此网铜")
    return got


def _rect(value):
    demand(isinstance(value, list) and len(value) == 4, "window_mm 必须为 x0,y0,x1,y1")
    x0,y0,x1,y1 = (number(v,"window_mm") for v in value)
    demand(x0 < x1 and y0 < y1, "复用区域无效")
    return [x0,y0,x1,y1]


def _inside(point, region):
    x, y = point
    return region[0]-1e-8 <= x <= region[2]+1e-8 and region[1]-1e-8 <= y <= region[3]+1e-8


def _within(shape, region):
    x0, y0, x1, y1 = shape.bounds()
    return _inside((x0, y0), region) and _inside((x1, y1), region)


def _copper_shape(a):
    return Shape(tuple(a["points"]), a["size"][0] / 2)


def _require_connected(board, refs, inventory, allowed):
    """All selected net copper and pads must be in one physical component per net."""
    shapes = defaultdict(list)
    pads = Counter()
    for c in board.components:
        if c.ref in refs:
            for p in c.pads:
                if p.net in allowed:
                    demand(p.copper is not None and (p.layer in COPPER_LAYERS or
                           (p.layer == 12 and p.drill is not None and p.drill.kind == "PTH")),
                           f"{c.ref}.{p.number} 铜层或孔型不可验证")
                    layers = COPPER_LAYERS if p.layer == 12 else {p.layer}
                    shapes[p.net].append((p.copper, layers))
                    pads[p.net] += 1
    for a in inventory:
        shapes[a["net"]].append((_copper_shape(a), COPPER_LAYERS if a["kind"]=="VIA" else {a["layer"]}))
    for n in sorted(allowed):
        demand(pads[n] >= 2, f"{n} 的模块内可验证端点不足两个")
        group = sorted(((s.bounds(), s, layers) for s, layers in shapes[n]), key=lambda v:v[0][0])
        parent = list(range(len(group)))
        def root(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for i, ((_, y0, x1, y1), shape, layers) in enumerate(group):
            for j in range(i+1, len(group)):
                (u0, v0, _, v1), other, other_layers = group[j]
                if u0 > x1 + EPS_MM:
                    break
                if y0 <= v1 + EPS_MM and v0 <= y1 + EPS_MM and layers & other_layers and shape.gap(other) < EPS_MM:
                    parent[root(j)] = root(i)
        demand(len({root(i) for i in range(len(group))}) == 1,
               f"{n} 存在开路或浮铜，不能作为完整走线复用")


def _definition_subset(design, parts, plural, key):
    items = {item["name"]: item for item in design.get(plural, [])}
    demand(len(items) == len(design.get(plural, [])), f"{plural} 名称重复")
    wanted = {p.get(key) for p in parts}
    return [items[name] for name in sorted(n for n in wanted if n in items)]


def _part_geometry(board, refs, *, allow_void=False):
    out = {}
    for c in board.components:
        if c.ref not in refs:
            continue
        pads = {}
        for p in c.pads:
            key = p.number or p.label
            demand(key not in pads and (allow_void or p.number and p.copper is not None),
                   f"{c.ref}.{key} 是重复、缺号或无铜焊盘")
            drill = None if p.drill is None else [p.drill.kind, p.drill.width,
                         p.drill.opening.bounds()]
            # The bounding box alone cannot distinguish a rectangular land and a rounded one.
            pads[key] = {"center": p.center, "radius": p.copper.radius if p.copper else None,
                         "points": sorted(p.copper.points) if p.copper else [], "layer": p.layer, "drill": drill}
        demand(allow_void or pads, f"{c.ref} 没有可验证焊盘")
        out[c.ref] = {"center": c.center, "side": c.side, "angle": c.angle, "pads": pads, "body": c.body}
    demand(set(out) == set(refs), f"PCB 物理器件不全 {sorted(set(refs)-out.keys())}")
    return out


def inspect_source(project, name, refs):
    pcb,_,doc=_board(project, name)
    matched=set(component_attributes(doc,pcb,"Designator").values())
    _words(refs,"选中位号")
    demand(set(refs)<=matched,"未找到位号 " + ", ".join(sorted(set(refs)-matched)))
    selected=set(refs) or matched
    nets=defaultdict(dict)
    for (ref,pin),net in read_pcb(pcb).nets.items():
        nets[ref][pin]=net
    inner={v for ref in selected for v in nets[ref].values()}
    outer={v for ref in matched-selected for v in nets[ref].values()}
    return {"source":str(pcb),"board_sha256":digest(pcb),
            "parts":[{"ref":ref,"nets":nets[ref]} for ref in sorted(selected)],
            "crossing_nets":sorted(inner&outer),
            "note":"PCB 证据不含原理图意图或已确认的 NC。对照实际原理图、网表和符号库后再打包。"}


def pack(project, design_file, spec_file, output):
    design = read_data(design_file)
    spec = read_data(spec_file)
    demand(spec.get("schema")==1 and INSTANCE.fullmatch(spec["module"]), "模块名或 schema 错误")
    demand(isinstance(spec.get("provenance"), str) and spec["provenance"].strip(), "缺少参考来源")
    refs = _words(spec["refs"], "模块位号")
    parts = _part_map(design)
    demand(bool(refs) and set(refs) <= parts.keys(), "模块必须从有设计定义的元件中选择")
    pcb, index, doc = _board(project, spec.get("board"))
    source = read_pcb(pcb)
    geometry = read_geometry(pcb)
    selected = _binding(parts, refs)
    actual = {p:n for p,n in source.nets.items() if p[0] in refs}
    demand(selected and actual == selected, "源设计文件与 PCB 逐脚网表不等，或模块无已知网络")
    possible = set(selected.values())
    crossings = set(n for (r,_), n in source.nets.items() if r not in refs) & possible
    ports = spec["ports"]
    demand(isinstance(ports, dict) and all(role in PORT_ROLES for role in ports.values())
           and crossings <= ports.keys() <= possible,
           f"模块的跨边界网必须声明为端口，未声明 {sorted(crossings-set(ports))}")
    rows = [deepcopy(parts[r]) for r in refs]
    for part in rows:
        for k in ("pcb","angle","group","thermal_pads","inductor_opposite_keepout"):
            # Instance-specific process policy does not travel automatically with a part.
            part.pop(k, None)
    result = {
        "schema":1, "module":spec["module"], "provenance":spec["provenance"],
        "source_identity":{"name":source.name, "board_sha256":digest(pcb), "recipe_sha256":digest(design_file)},
        "source_board":relative_source(pcb,output.parent),
        "ports":ports, "refs":refs, "parts":rows,
        "symbols":_definition_subset(design, rows, "symbols","sym"),
        "footprints":_definition_subset(design, rows, "footprints","fp"),
        "boundaries":{n:{r:sorted(p for (rr,p),x in selected.items() if rr==r and x==n)
                         for r in refs if any(rr==r and x==n for (rr,_),x in selected.items())} for n in ports},
    }
    if "routed" in spec:
        cfg=spec["routed"]
        window=_rect(cfg["window_mm"])
        approved=set(_words(cfg["nets"], "复用走线网"))
        demand(approved and approved <= possible and not approved & crossings,
               "整网走线复用不得涉及连到源模块外元件的网络")
        inventory=_route_inventory(doc, approved)
        demand({r["net"] for r in inventory if r["kind"] == "LINE"} == approved,
               "所选网络并非都已有可复用走线")
        demand(all(_within(_copper_shape(a),window) for a in inventory),
               "有走线或过孔跨越模块窗口，不自动裁出半段")
        result["source_placements"] = _part_geometry(geometry, refs)
        demand(not any(p.row.body.get("specialPad") for c in geometry.components if c.ref in refs for p in c.pads),
               "含分层 padstack 的器件需保留在原生模块，不自动复制")
        for c in result["source_placements"].values():
            demand(all(_within(Shape(tuple(b["points"]),b["radius"]),window) for b in c["pads"].values()),
                   "模块窗口没有完整包含所选器件焊盘")
        used_nets=set(r["net"] for r in inventory)
        other_pads=[p for c in geometry.components if c.ref not in refs for p in c.pads
                    if p.net in used_nets and _inside(p.center,window)]
        demand(not other_pads, "窗口内还有未选中的同网焊盘")
        _require_connected(geometry, refs, inventory, approved)
        result["routed"]={"window_mm":window,"nets":sorted(approved),"inventory":inventory,
                          "stackup_sha256":_semantic_sha(stackup(doc))}
    return result


def _semantic_sha(data):
    from hashlib import sha256
    return sha256(signature(data).encode("utf-8")).hexdigest()


def _merge_named(target, names, kind):
    by_name = {x["name"]: x for x in target}
    demand(len(by_name)==len(target), f"输出 {kind} 名称重复")
    for x in names:
        n = x["name"]
        if n in by_name:
            demand(signature(by_name[n])==signature(x),f"{kind} 的同名定义 {n} 不同")
        else:
            target.append(x)
            by_name[n] = x


def _namespace(name, n):
    return f"{name}__{n}"


def compose(plan_file):
    plan=read_data(plan_file)
    root=Path(plan_file).resolve().parent
    demand(plan.get("schema")==1 and isinstance(plan.get("brief"),str) and plan["brief"].strip(),
           "项目计划需说明需求 brief 和 schema=1")
    base=address(root,plan["base_design"])
    design=read_data(base)
    current=_part_map(design)
    contracts={}
    track_nets=set()
    demand(not design.get("reuse") and not design.get("place_from") and not design.get("placement_reference"),
           "只使用计划内受核验的复用，把已有 reuse 另行审计")
    for item in plan.get("modules", []):
        name=item["instance"]
        demand(isinstance(name,str) and INSTANCE.fullmatch(name) and name not in contracts,
               f"模块实例名无效或重复 {name}")
        mode=item.get("mode","schematic")
        demand(mode in ("schematic","routed"), f"{name} 复用模式无效")
        manifest=address(root,item["module"])
        module=read_data(manifest)
        demand(module.get("schema")==1, "不支持该模块版本")
        parts=_part_map({"parts":module["parts"]})
        refs=module["refs"]
        demand(set(parts)==set(refs) and len(refs)==len(parts), "模块位号清单不一致")
        mapping=item["ref_map"]
        demand(isinstance(mapping,dict) and set(mapping)==set(refs) and
               all(isinstance(v,str) and REF.fullmatch(v) for v in mapping.values()) and
               len(set(mapping.values()))==len(mapping) and not set(mapping.values()) & current.keys(),
               f"{name} 位号映射不是一对一，或与现有位号冲突")
        ports=item["ports"]
        demand(isinstance(ports,dict) and set(ports)==set(module["ports"]) and
               all(isinstance(v,str) and v.strip()==v and v for v in ports.values()) and
               len(set(ports.values()))==len(ports), f"{name} 端口必须完整一对一绑定")
        shift=item.get("translate_mm",[0,0])
        demand(isinstance(shift,list) and len(shift)==2, f"{name} 缺少平移坐标")
        dx,dy = (number(v) for v in shift)
        anchors = item.get("placement_mm", {})
        demand(set(anchors)<=set(refs) and (mode=="schematic" or not anchors), "布局覆盖仅能用于原理图复用")
        block=f"MOD_{name}"
        existing={b["name"] for b in design.get("blocks",[])}
        demand(block not in existing, f"功能组 {block} 重名")
        demand(isinstance(item.get("title",name),str), "功能组标题应为文字")
        region=_rect(item["region_mm"])
        design.setdefault("blocks",[]).append({"name":block,"title":item.get("title",name),"regions":[region]})
        reserved=set(ports.values())
        existing_nets={n for part in current.values() for n in part.get("nets",{}).values()}
        nets={}
        for n in sorted(set(_binding(parts,refs).values())):
            candidate=ports.get(n,_namespace(name,n))
            demand(n in ports or candidate not in existing_nets|reserved, f"内部网络命名冲突 {candidate}")
            nets[n]=candidate
        for key in ("symbols","footprints"):
            _merge_named(design.setdefault(key,[]),module[key],key)
        for r in refs:
            v=deepcopy(parts[r])
            v["ref"]=mapping[r]
            v["group"]=block
            v["nets"]={p:nets[n] for p,n in v.get("nets",{}).items()}
            if r in anchors:
                a=anchors[r]
                demand(isinstance(a,list) and len(a)==2, f"{r} 放置坐标无效")
                v["pcb"]=[number(x) for x in a]
            design.setdefault("parts",[]).append(v)
            current[v["ref"]]=v
        contract={"mode":mode,"provenance":module["provenance"],"ref_map":mapping,"net_map":nets,
                  "source_identity":module["source_identity"],"port_roles":module["ports"]}
        if mode=="routed":
            demand("routed" in module,f"{name} 没有已审的走线清单")
            src=address(manifest.parent,item.get("reference_board",module["source_board"]))
            demand(src.is_file() and digest(src)==module["source_identity"]["board_sha256"],f"{name} 源板已变化，重新打包")
            _,_,doc=_board(src)
            facts=module["routed"]
            approved=set(facts["nets"])
            demand(signature(_route_inventory(doc,approved))==signature(facts["inventory"])
                   and _semantic_sha(stackup(doc))==facts["stackup_sha256"],f"{name} 的模块报告与原板不匹配")
            _require_connected(read_geometry(src), refs, facts["inventory"], approved)
            target={nets[n] for n in approved}
            demand(not target & track_nets, "不同实例不能共用待复制的走线网络名")
            track_nets.update(target)
            omitted=sorted({_name for r in doc.active() if isinstance(_name:=r.body.get("netName"),str)} - approved)
            demand(not any(c in n for n in omitted for c in "*?[]"), "源板含通配符保留字网名，不能安全限定复用")
            design.setdefault("reuse",[]).append({"from":src.as_posix(),"parts":refs,"map":mapping,
                "move":[dx,dy],"copper":[facts["window_mm"]],"skip_nets":omitted,"tolerance":EPS_MM,"stitching":True})
            contract.update({"source_board":str(src),"stackup_sha256":facts["stackup_sha256"],"routes":facts["inventory"],
                             "target_route_nets":sorted(target),"shift":[dx,dy],"region_mm":region})
        contracts[name]=contract
    demand(_part_map(design),"设计没有器件")
    return design, {"brief":plan["brief"],"base_design_sha256":digest(base),"modules":contracts}


def _geometry_counts(entries, rename=None, shift=(0,0)):
    rename=rename or {}
    # Normalizing below is much looser than native mil serialization and
    # narrow enough to detect track swaps, missing copper and layer changes.
    rounded=lambda v: round(v,3)
    return Counter((
        a["kind"],a["layer"],rename.get(a["net"],a["net"]),
        tuple(sorted((rounded(x+shift[0]),rounded(y+shift[1])) for x,y in a["points"])),
        tuple(rounded(x) for x in a["size"])
    ) for a in entries)


def verify_native(project, design, contract):
    pcb, _, doc=_board(project)
    actual=read_pcb(pcb).nets
    parts=_part_map(design)
    expected=_binding(parts,parts)
    demand(actual==expected, "生成工程的 PCB 逐脚网表与设计计划不同")
    modules={}
    for name,item in contract["modules"].items():
        get={"mode":item["mode"], "instances":len(item["ref_map"]),
             "mapped_pins":sum(len(parts[r].get("nets",{})) for r in item["ref_map"].values())}
        if item["mode"]=="routed":
            demand(_semantic_sha(stackup(doc))==item["stackup_sha256"],f"{name} 目标物理叠层与参考板不同")
            expected_cu=_geometry_counts(item["routes"],item["net_map"],item["shift"])
            routed=set(item["target_route_nets"])
            inventory=_route_inventory(doc,routed)
            got=_geometry_counts(inventory)
            demand(got==expected_cu, f"{name} 回读铜不等价，多 {sum((got-expected_cu).values())} 少 {sum((expected_cu-got).values())}")
            src=_part_geometry(read_geometry(Path(item["source_board"])),item["ref_map"])
            target=read_geometry(pcb)
            dst=_part_geometry(target,item["ref_map"].values())
            rings=closed_rings(target.outline_paths,EPS_MM)
            demand(rings and all(_within(_copper_shape(a),item["region_mm"])
                    and _copper_shape(a).edge_clearance(rings)>=0 for a in inventory),
                   f"{name} 复用铜穿过目标模块区域、板边或切口")
            _require_connected(target, item["ref_map"].values(), inventory, routed)
            x,y=item["shift"]
            for old,new in item["ref_map"].items():
                a,b=src[old], dst[new]
                angle_diff=(a["angle"]-b["angle"]+180)%360-180
                demand(a["side"]==b["side"] and a["pads"].keys()==b["pads"].keys()
                       and abs(angle_diff)<0.01 and dist((a["center"][0]+x,a["center"][1]+y),b["center"])<EPS_MM,
                       f"{name}/{new} 的位置、朝向、面或铜盘集合改变")
                for k in a["pads"]:
                    pa,pb=a["pads"][k],b["pads"][k]
                    da,db=pa["drill"],pb["drill"]
                    drill_ok=da==db if da is None or db is None else (
                        da[:2]==db[:2] and all(abs(u+d-v)<EPS_MM for u,d,v in zip(da[2],(x,y,x,y),db[2])))
                    demand(pa["layer"]==pb["layer"] and drill_ok
                           and abs(pa["radius"]-pb["radius"])<EPS_MM
                           and dist((pa["center"][0]+x,pa["center"][1]+y),pb["center"])<EPS_MM
                           and len(pa["points"])==len(pb["points"])
                           and all(any(dist((u+x,v+y),q)<EPS_MM for q in pb["points"]) for u,v in pa["points"]),
                           f"{name}/{new}.{k} 铜盘形状或方向和原板不符")
            get["verified_copper_records"]=sum(got.values())
            owned=set(item["ref_map"].values())
            get["target_connections_outside_module"]=[{"ref":ref,"pad":pin,"net":net}
                for (ref,pin),net in sorted(expected.items()) if ref not in owned and net in routed]
        modules[name]=get
    return {"native_pad_nets":len(actual),"instances":modules}
