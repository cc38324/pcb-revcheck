"""Bind data-backed rules to exact PCB pads and compile a verified native project copy."""

from collections import defaultdict
import hashlib
import json
from math import hypot
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from ..board import read_geometry
from ..dfm import check_board, read_rules
from ..eda import compound_id, locate_pcb, read_documents, read_pcb
from ..geometry import MILS, number
from .evidence import demand, json_read, json_write
from .library import invoke, safe_write


_PLAN = "factory-plan.json"
_NATIVE = "factory-native-constraints.toml"
_DFM = "factory-dfm.toml"
_AUX = "factory-external-checks.toml"
_REPORT = "factory-rule-audit.json"


def _j(value):
    return json.dumps(value, ensure_ascii=False)


def _nonempty(value):
    return isinstance(value,str) and value.strip()==value and bool(value)


def _validate(plan, pcb_nets):
    demand(plan.get("schema")==1 and plan.get("intent") in ("validation_only","project"),"规则绑定 schema 或 intent 无效")
    pairs=plan["pairs"]
    demand(isinstance(pairs,list) and
           (pairs or any(plan.get(k) for k in ("ground_exceptions","decoupling","thermal"))),"没有要应用的规则")
    selected=set()
    rules=set()
    nets=set()
    for p in pairs:
        name,rule=p["name"],p["rule"]
        demand(all(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", v) for v in (name,rule))
               and name not in selected and rule not in rules,"差分对与规则应有唯一名字")
        demand(_nonempty(p["source"]),f"{name} 缺少来源和适用范围")
        selected.add(name); rules.add(rule)
        for pol in ("positive","negative"):
            side=p[pol]
            ref,pad,net=(side[k] for k in ("ref","pad","net"))
            demand(all(_nonempty(x) for x in (ref,pad,net)) and pcb_nets.get((ref,pad)) == net,
                   f"{name} 的 {pol} 无法精确绑定 {ref}.{pad} 至 {net}")
            demand(net not in nets, f"{net} 在已请求的多个极性或差分对上重复")
            nets.add(net)
        target,tol,gap,w,skew,max_len=(number(p[k],k) for k in
                ("target_ohm","relative_tolerance","gap_mm","width_min_mm","skew_lt_mm","length_lt_mm"))
        demand(min(target,gap,w,skew,max_len)>0 and 0<tol<1, f"{name} 的数值规则无效")
        demand(type(p["max_vias_per_net"]) is int and p["max_vias_per_net"]>=0, "过孔上限须为非负整数")
    for d in plan.get("decoupling",[]):
        demand(_nonempty(d["source"]) and type(d["opposite_side"]) is bool, "去耦须给依据和明确的安装面条件")
        supply, ret, cap, capg = (d[k] for k in ("supply","return","cap_power","cap_ground"))
        demand(supply["ref"] == ret["ref"] and cap["ref"] == capg["ref"] and cap["ref"] != supply["ref"]
               and supply["net"] == cap["net"] and ret["net"] == capg["net"] != supply["net"],
               "去耦绑定不是同一芯片与指定电容的两个网络")
        for p in (supply,ret,cap,capg):
            demand(pcb_nets.get((p["ref"],p["pad"]))==p["net"], f"去耦端点 {p.get('ref')}.{p.get('pad')} 不匹配")
        bounds=d.get("limits",{})
        demand(isinstance(bounds,dict) and set(bounds)<={"max_distance","max_power","max_ground","max_area"}
               and all(number(v,k)>0 for k,v in bounds.items()), "去耦距离或回路面积上限无效")
        demand(not bounds or _nonempty(d.get("limits_source")), "数值去耦阈值须标明项目或资料来源")
    for h in plan.get("thermal",[]):
        demand(_nonempty(h["source"]) and any(ref==h["ref"] for ref,_ in pcb_nets)
               and number(h["absolute_tj_lt_c"])>0 and number(h["theta_jc_c_per_w"])>0,
               "热约束缺器件、上限、热阻或资料依据")
        if "case" in h:
            params=h["case"]
            demand(set(params)=={"ta","p","theta_cs","theta_sa","margin"} and all(number(x)>=0 for x in params.values())
                   and params["p"]>0 and params["theta_sa"]>0 and 0<params["margin"]<h["absolute_tj_lt_c"],
                   "热模型必须明确有功耗、环境温度、散热器和结温余量")
    return len(pairs)




def _native_toml(plan):
    out=["# Compiled from factory-plan.json and the target PCB's current stackup."]
    for p in plan["pairs"]:
        out.extend(["","[[pair_rule]]",f'name = {_j(p["rule"])}',f'impedance = {p["target_ohm"]}',
                    f'gap = {p["gap_mm"]}',f'gap_min = {p["gap_mm"]}',f'width_min = {p["width_min_mm"]}',
                    f'skew = {p["skew_lt_mm"]}',"","[[pair]]",f'name = {_j(p["name"])}',
                    f'positive = {_j(p["positive"]["net"])}',f'negative = {_j(p["negative"]["net"])}',
                    f'rule = {_j(p["rule"])}'])
    return "\n".join(out)+"\n"


def _dfm_toml(plan):
    lines=["[dfm]",f'ground_nets = {_j(plan.get("ground_nets",["GND"]))}']
    for ex in plan.get("ground_exceptions", []):
        lines.extend(["","[[dfm.ground_exceptions]]",*(f"{k} = {_j(v)}" for k,v in ex.items())])
    return "\n".join(lines)+"\n"


def _auxiliary_toml(plan):
    lines=["# Project-dependent checks, outside native DIFFER_ENTAIL."]
    for d in plan.get("decoupling",[]):
        supply, ret, cap = (d[k] for k in ("supply","return","cap_power"))
        lines.extend(["","[[smps.decoupling]]",
                      f'pin = {_j(supply["ref"]+"."+supply["pad"])}',
                      f'ground_pin = {_j(ret["ref"]+"."+ret["pad"])}',
                      f'cap = {_j(cap["ref"])}',*(f"{k} = {v}" for k,v in d.get("limits",{}).items())])
    for h in plan.get("thermal",[]):
        if "case" not in h:
            lines.append(f'# {h["ref"]}: no target thermal case; absolute limit is locked in {_PLAN}')
            continue
        lines.extend(["",f'[thermal.parts.{_j(h["ref"])}]','kind = "power"',
                      f'tj_max = {h["absolute_tj_lt_c"]}',f'theta_jc = {h["theta_jc_c_per_w"]}',
                      *(f"{k} = {v}" for k,v in h["case"].items())])
    return "\n".join(lines)+"\n"


def _pcb(path):
    return read_documents(path.read_text(encoding="utf-8-sig"),path)[0]


def _net_name(row):
    q=compound_id(row.id)
    return q[1] if q and len(q)==2 else row.id


def _snapshot_policies(doc, plan):
    records=defaultdict(dict)
    for r in doc.active("NET"):
        if r.body.get("differentialName"):
            records[r.body["differentialName"]][_net_name(r)]=bool(r.body.get("isPositiveNet"))
    # Use semantic composite keys, independent of whitespace and record tickets.
    loc={tuple(k):r for r in doc.active("RULE")
         if (k:=compound_id(r.id)) and len(k)==3 and all(isinstance(x,str) for x in k)}
    def key(row):
        a=compound_id(row.id)
        return tuple(a[1]) if a and len(a)>1 and isinstance(a[1],list) and len(a[1])==2 else None
    by_sel={k:r for r in doc.active("RULE_SELECTOR") if (k:=key(r)) is not None}
    pairs={}
    for p in plan["pairs"]:
        rule=loc.get(("RULE","DIFFER_ENTAIL",p["rule"]))
        nets={p["positive"]["net"]:True,p["negative"]["net"]:False}
        wanted=[("DIFF_PAIR",p["name"]),*(("NET",net) for net in nets)]
        demand(rule is not None and records.get(p["name"])==nets,"未读回原生差分对或正负极")
        for w in wanted:
            row=by_sel.get(w)
            value=row.body.get("ruleKeyValue",{}).get("DIFFER_ENTAIL") if row is not None else None
            if isinstance(value,list) and value:
                value=value[0]
            demand(value==p["rule"],f"未读回 {w} 的原生规则选择")
        c=rule.body["ruleContext"]
        widths={v["layerId"]:[v[k]*MILS for k in ("stroMin","stroDef","stroMax")] for v in c["stroWidth"]["content"]}
        gaps={v["layerId"]:[v[k]*MILS for k in ("spacMin","spacDef")] for v in c["spacing"]["content"]}
        limit=c["differPairLenTolerMax"]*MILS
        demand(bool(widths) and widths.keys()==gaps.keys() and abs(limit-p["skew_lt_mm"]) < .00001
               and all(0<lo<=d+1e-8<=hi+1e-8 for lo,d,hi in widths.values())
               and all(abs(lo-p["width_min_mm"]) < .00001 for lo,_,_ in widths.values())
               and all(abs(v-p["gap_mm"]) < .00001 for span in gaps.values() for v in span),
               "原生线宽、间距或差分长度差读回不符")
        pairs[p["name"]]={"rule":p["rule"],"nets":nets,"width_by_layer_mm":widths,"gap_by_layer_mm":gaps,
                          "native_skew_limit_mm":limit,"native_rule_stores_impedance":False}
    return pairs


def _track_facts(doc, plan):
    names={p[s]["net"] for p in plan["pairs"] for s in ("positive","negative")}
    out={n:{"length_mm":0.0,"via_count":0,"tracks":0,"layers":[],"unsupported":[]} for n in names}
    for row in doc.active():
        b=row.body
        n=b.get("netName")
        if not isinstance(n,str) or n not in names:
            continue
        facts=out[n]
        if row.kind=="LINE" and row.body.get("layerId") in (1,2,*range(15,47)):
            a,c,x,y=(number(b[k]) for k in ("startX","startY","endX","endY"))
            facts["length_mm"]+=hypot(a-x,c-y)*MILS
            facts["tracks"]+=1
            if b["layerId"] not in facts["layers"]:
                facts["layers"].append(b["layerId"])
        elif row.kind=="VIA":
            facts["via_count"]+=1
        elif row.kind in ("ARC","POUR","PLANE","FILL","POLY"):
            facts["unsupported"].append(row.id)
    return out


def _check(stage, board, plan, exe, *, logs):
    path,_=locate_pcb(stage,board)
    doc=_pcb(path)
    persisted=_snapshot_policies(doc,plan)
    route=_track_facts(doc,plan)
    issues=[]
    auxiliary={}
    with TemporaryDirectory(prefix=".factory-check-") as t:
        tmp=Path(t)
        geom=tmp/"constraints.json"
        measured=tmp/"impedance.json"
        if plan["pairs"]:
            invoke(exe,"constraints",path,"--json",geom,"--no-drc",logfile=logs/"native-check.log" if logs else None)
            invoke(exe,"impedance",path,"--json",measured,"--no-drc",logfile=logs/"impedance.log" if logs else None)
            ch=json_read(geom)
            names=set(persisted)
            issues.extend({"code":"NATIVE_"+k.upper(),**m} for k in ("width","gap","skew")
                          for m in ch[k] if m.get("pair") in names)
            imp=json_read(measured)
        else:
            imp={"pairs":[]}
        for p in plan["pairs"]:
            name=p["name"]
            a,b=(route[p[s]["net"]] for s in ("positive","negative"))
            if any(d["unsupported"] for d in (a,b)):
                issues.append({"code":"ROUTE_UNVERIFIED","pair":name,"reason":"含尚未逐段核对的圆弧或铺铜记录"})
            if not a["tracks"] or not b["tracks"]:
                issues.append({"code":"ROUTE_MISSING","pair":name})
            if abs(a["length_mm"]-b["length_mm"]) >= p["skew_lt_mm"]-1e-8:
                issues.append({"code":"SKEW_STRICT_LIMIT","pair":name})
            for pol,facts in (("positive",a),("negative",b)):
                if facts["length_mm"] >= p["length_lt_mm"]-1e-8:
                    issues.append({"code":"ROUTE_LENGTH_LIMIT","pair":name,"polarity":pol})
                if facts["via_count"] > p["max_vias_per_net"]:
                    issues.append({"code":"VIA_COUNT","pair":name,"polarity":pol})
            traces=[m for m in imp["pairs"] if m["pair"]==name]
            used_layers=set(a["layers"]) | set(b["layers"])
            if not traces or {t["layer"] for t in traces if t.get("zdiff") is not None} != used_layers:
                issues.append({"code":"IMPEDANCE_UNVERIFIED","pair":name})
            for tr in traces:
                z=tr.get("zdiff")
                if z is not None and abs(z-p["target_ohm"]) > p["target_ohm"]*p["relative_tolerance"]:
                    issues.append({"code":"IMPEDANCE","pair":name,"ohm":z,"layer":tr.get("layer")})
            persisted[name].update({"target_ohm":p["target_ohm"],"target_relative_tolerance":p["relative_tolerance"],"estimates":traces})
        if plan.get("decoupling"):
            geometry=read_geometry(path)
            sides={part.ref:part.side for part in geometry.components}
            f=tmp/"decoupling.json"
            # Use the compiled rule from the locked plan. Existing project/user defaults do not replace it.
            invoke(exe,"smps",path,"--rules",stage/_AUX,"--json",f,"--no-drc",ok=(0,1),logfile=logs/"smps.log" if logs else None)
            actual=json_read(f)["decouple"]
            auxiliary["decoupling"]=[]
            for d in plan["decoupling"]:
                rail, cap=d["supply"],d["cap_power"]
                label=rail["ref"]+"."+rail["pad"]
                hit=[x for x in actual if x["pin"]==label and x["cap"]==cap["ref"]]
                demand(len(hit)==1,"外部去耦结果没有读回准确绑定")
                opposite=(sides[rail["ref"]]!=sides[cap["ref"]])
                if d["opposite_side"] and not opposite:
                    issues.append({"code":"DECOUPLING_SIDE","pin":label,"cap":cap["ref"]})
                targets=[]
                for n in (rail,cap):
                    candidates=[pad for p in geometry.components if p.ref==n["ref"] for pad in p.pads
                                if pad.number==n["pad"] and pad.net==n["net"]]
                    demand(len(candidates)==1,"去耦的物理端点未唯一定位")
                    targets.append(candidates[0].center)
                distance=hypot(*(a-b for a,b in zip(*targets)))
                copper=hit[0]
                evidence={"max_distance":distance,"max_power":copper.get("power"),
                          "max_ground":copper.get("ground"),"max_area":copper.get("area")}
                if copper.get("status")=="missing" or evidence["max_ground"] is None:
                    issues.append({"code":"DECOUPLING_CHECK","pin":label,"cap":cap["ref"],"result":hit[0]["status"]})
                for k, limit in d.get("limits",{}).items():
                    actual_value=evidence[k]
                    if actual_value is None or actual_value>limit+1e-8:
                        issues.append({"code":"DECOUPLING_LIMIT","pin":label,"cap":cap["ref"],"kind":k,
                                       "actual":actual_value,"limit":limit})
                auxiliary["decoupling"].append({"opposite_side":opposite,"planar_mm":distance,
                                                "raw_tool_report":copper,"source":d["source"],
                                                "explicit_limits":d.get("limits",{})})
        if plan.get("thermal"):
            thermal={}
            if any("case" in h for h in plan["thermal"]):
                f=tmp/"thermal.json"
                invoke(exe,"thermal",path,"--rules",stage/_AUX,"--json",f,"--no-drc",ok=(0,1),
                       logfile=logs/"thermal.log" if logs else None)
                thermal={x["reference"]:x for x in json_read(f)["parts"]}
            auxiliary["thermal"]=[]
            for h in plan["thermal"]:
                ref=h["ref"]
                got=thermal.get(ref)
                if got is None:
                    issues.append({"code":"THERMAL_UNVERIFIED","ref":ref,"reason":"尚未给定目标板负载和热环境"})
                elif got.get("status")!="ok" or not isinstance(got.get("temp"),(int,float)) or got["temp"]>=h["absolute_tj_lt_c"]:
                    issues.append({"code":"THERMAL_CHECK","ref":ref})
                auxiliary["thermal"].append({"ref":ref,"absolute_tj_lt_c":h["absolute_tj_lt_c"],"result":got, "source":h["source"]})
    dfm=check_board(stage,board,read_rules(stage/_DFM)) if plan.get("ground_exceptions") else None
    result={"board":path.stem,"rules":persisted,"routes":route,"issues":issues,"dfm":dfm.as_json() if dfm else None,
            "auxiliary":auxiliary,
            "scope":"selected rule geometry and estimates only; not a production sign-off",
            "production_release_allowed":False,"selected_checks_passed":not issues and (dfm is None or dfm.ok)}
    return result


def _manifest_hashes(stage):
    return {p.relative_to(stage).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in stage.glob("sch/**/*") if p.is_file() and not p.is_symlink()}


def apply(project, output, plan, exe, board=None):
    origin_pcb,index=locate_pcb(project,board)
    demand(index is not None,"规则写入须使用带 .eprj3 的文件夹工程")
    root=index.parent.resolve()
    dest=output.resolve()
    demand(not dest.exists() and not output.is_symlink() and not dest.is_relative_to(root),"规则输出须为工程外尚不存在的目录")
    demand(not origin_pcb.is_symlink() and not origin_pcb.parent.is_symlink() and not index.is_symlink()
           and origin_pcb.resolve().is_relative_to(root),
           "工程 PCB 或索引不是项目内的普通文件")
    before=read_pcb(project,board)
    _validate(plan,before.nets)
    # Refuse pre-existing unrelated differential pair or rule name collisions.
    expected_from_plan={p["name"]:{p["positive"]["net"],p["negative"]["net"]} for p in plan["pairs"]}
    targeted={n:k for k,ns in expected_from_plan.items() for n in ns}
    olddoc=_pcb(origin_pcb)
    for r in olddoc.active("NET"):
        n, pair=_net_name(r),r.body.get("differentialName")
        demand(not pair or (pair not in expected_from_plan or n in expected_from_plan[pair])
               and (n not in targeted or targeted[n]==pair),f"{n} 已属于同名冲突或另一差分对")
    dest.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(prefix=".factory-rules-",dir=dest.parent) as t:
        stage=Path(t)/"project"
        shutil.copytree(root,stage,symlinks=True,ignore=shutil.ignore_patterns(".git"))
        pth=stage/origin_pcb.resolve().relative_to(root)
        demand(pth.resolve().is_relative_to(stage.resolve()),"PCB 副本路径指向工程外")
        wanted=[_PLAN,_NATIVE,_DFM,_AUX,_REPORT,"factory-logs"]
        demand(not any((stage/n).exists() or (stage/n).is_symlink() for n in wanted),"源工程已有同名工厂文件，不覆写旧绑定")
        json_write(stage/_PLAN,plan)
        safe_write(stage/_DFM,_dfm_toml(plan))
        read_rules(stage/_DFM)
        safe_write(stage/_NATIVE,_native_toml(plan))
        safe_write(stage/_AUX,_auxiliary_toml(plan))
        if plan["pairs"]:
            invoke(exe,"constraints",pth,"--from",stage/_NATIVE,"--write","--no-drc",
                   logfile=stage/"factory-logs"/"native-write.log")
        new=read_pcb(stage,board)
        demand(new.nets==before.nets,"编译规则意外改变焊盘网络")
        demand(_manifest_hashes(root)==_manifest_hashes(stage),"编译规则意外改变原理图")
        result=_check(stage,board,plan,exe,logs=stage/"factory-logs")
        json_write(stage/_REPORT,result)
        demand(not dest.exists() and not dest.is_symlink(),"输出路径已被占用")
        stage.rename(dest)
    return result


def check(project, exe, board=None):
    _,index=locate_pcb(project,board)
    demand(index is not None,"检查须使用包含工厂规则的 .eprj3 工程")
    plan=json_read(index.parent/_PLAN)
    _validate(plan,read_pcb(project,board).nets)
    demand((index.parent/_AUX).read_text(encoding="utf-8")==_auxiliary_toml(plan)
           and (index.parent/_DFM).read_text(encoding="utf-8")==_dfm_toml(plan),
           "外部规则文件与绑定计划不一致，重新编译副本")
    return _check(index.parent,board,plan,exe,logs=None)
