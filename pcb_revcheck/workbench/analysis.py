"""Run scoped EasyEdaTool transmission-line and DC/thermal solvers on native PCB."""

from pathlib import Path
import re

from ..eda import read_pcb
from ..factory.evidence import demand
from ..factory.library import invoke
from ..geometry import number
from .common import address, digest, read_data, relative_source, staged, write_data
from .modules import _board, stackup


# --net is a selector, not a literal for names containing these characters.
_SELECTOR = re.compile(r"[^?*,\[\]\r\n\0]{1,160}\Z")


def _pin(pcb, key, net):
    demand(isinstance(key, str) and key.count(".") >= 1, f"{net} 需要精确的 位号.脚号")
    ref,pad=key.rsplit(".",1)
    demand(pcb.nets.get((ref,pad))==net, f"{key} 不属于 {net}")
    return key


def _limits(row):
    low,high=(number(row[k],k) for k in ("min_ohm","max_ohm"))
    demand(0 < low <= high, "SI 阻抗范围无效")
    return low,high


def interpret_si(raw, row, exit_code):
    net=row["net"]
    pair=row.get("pair")
    hits=[a for a in raw["nets"] if net in a["nets"]]
    notes=[]
    if len(hits)!=1:
        return {"net":net,"ok":False,"issues":["未得到唯一的有效网络求解"]}
    a=hits[0]
    actual_pair=a.get("pair")
    if (set(actual_pair or []) != set(pair or [])) or (actual_pair is None) != (pair is None):
        notes.append("差分配对/单端类型与声明不同")
    if raw.get("assumed_stackup") is not None or raw.get("validation_errors"):
        notes.append("叠层为假设或模型存在校验错误")
    wave=a.get("waves") or {}
    v=wave.get("v") or []
    if not a.get("rx") or not a.get("segs") or len(v)<2 or any(len(w)<2 for w in v):
        notes.append("缺实际走线路径、接收端或波形")
    if not a.get("driver_by") or a.get("drive",{}).get("driver") != row["driver"]:
        notes.append("报告未绑定指定驱动端")
    if exit_code or a.get("status") not in ("ok","warn"):
        notes.append("EasyEdaTool SI 求解或限值未通过")
    lo,hi=_limits(row)
    z=a.get("zdiff") if pair else [a.get("z_min"),a.get("z_max")]
    observed=None
    if isinstance(z,list) and len(z)==2 and all(x is not None for x in z):
        observed=[number(x,"回读阻抗") for x in z]
    if not observed or not all(lo<=x<=hi for x in observed):
        notes.append("阻抗未测得或超出所给范围")
    if not raw.get("planes"):
        warning="板内没有可识别的参考平面，求解用相邻铜层近似"
        if row.get("require_plane",True):
            notes.append(warning)
    else:
        warning=None
    if row.get("require_ibis") and not a.get("models"):
        notes.append("未读到明确使用的 IBIS 模型")
    return {"net":net,"pair":pair,"driver":a.get("driver"),"impedance_ohm":observed,
            "range_ohm":[lo,hi],"status":a.get("status"),"wave_samples":max(map(len,v),default=0),
            "model":"IBIS" if a.get("models") else "generic",
            "receivers":a.get("rx",[]),"plane_note":warning,"issues":notes,"ok":not notes}


def _endpoints(pcb, net, sites):
    points=[sites] if isinstance(sites,str) else sites
    demand(isinstance(points,list) and points and len(set(points))==len(points),f"{net} 电流端点无效")
    return [_pin(pcb,p,net) for p in points]


def interpret_pi(raw,row,endpoints,exit_code):
    net=row["net"]
    matched=[a for a in raw["nets"] if a["net"]==net]
    if len(matched)!=1:
        return {"net":net,"ok":False,"issues":["未得到唯一的电源网求解"]}
    a=matched[0]
    limit=number(row["drop_max_v"],"drop_max_v")
    demand(limit>0,"PI 最大压降必须为正")
    drop=number(a["drop"],"压降") if a.get("drop") is not None else None
    issues=[]
    if a.get("solved") is not True or a.get("error") or a.get("segments",0)<=0 or a.get("current",0)<=0:
        issues.append("电源网回路没有求解成功")
    if set(a.get("from") or [])!=set(endpoints[0]) or set(a.get("to") or [])!=set(endpoints[1]):
        issues.append("求解端点跟指定端点不同")
    if drop is None or not 0<=drop<=limit:
        issues.append("压降未测得或超限")
    if exit_code or a.get("status") not in ("ok","warn"):
        issues.append("EasyEdaTool 热分析限值未通过")
    return {"net":net,"drop_v":drop,"drop_max_v":limit,"current_a":a.get("current"),
            "status":a.get("status"),"from":endpoints[0],"to":endpoints[1],"segments":a.get("segments",0),
            "native_notes":a.get("notes",[]),"issues":issues,"ok":not issues}


def analyze(project,spec_file,out,exe):
    spec=read_data(spec_file)
    root=Path(spec_file).resolve().parent
    demand(spec.get("schema")==1 and isinstance(spec.get("evidence"),str) and spec["evidence"].strip(),
           "SI/PI 需要 schema=1 和工况、板厂叠层来源")
    si,pi=spec.get("si",[]),spec.get("pi",[])
    demand(isinstance(si,list) and isinstance(pi,list) and (si or pi),"选择具体的 SI 或 PI 网络")
    rules=address(root,spec["rules"])
    demand(rules.suffix.lower()==".toml","SI/PI 使用 EasyEdaTool TOML 规则")
    rule_cfg=read_data(rules)
    pcb,_,doc=_board(project,spec.get("board"))
    physical=stackup(doc)
    board=read_pcb(pcb)
    base_sha=digest(pcb)
    rules_sha=digest(rules)
    wanted=set(board.nets.values())
    for items in (si,pi):
        nets=[row["net"] for row in items]
        demand(len(nets)==len(set(nets)) and all(n in wanted and _SELECTOR.fullmatch(n) for n in nets),
               "网络必须精确、可选择、非重复并实际出现在 PCB 上")
    si_rules=rule_cfg.get("si",{})
    if si:
        demand(si_rules.get("require_stackup") is True,"SI 规则须声明 require_stackup=true")
    declared_pi=rule_cfg.get("thermal",{}).get("nets",{})
    demand(set(declared_pi)=={v["net"] for v in pi},
           "PI 规则的 thermal.nets 必须与所声明的 PI 分析范围一致")
    result={"scope":"step_response_and_dc_drop","evidence":spec["evidence"],
            "source_board":relative_source(pcb,out),"board_sha256":base_sha,"rules_sha256":rules_sha,
            "physical_stackup_records":len(physical),"si":[],"pi":[],"production_signoff":False}
    with staged(out) as (tmp,dest):
        report=tmp/"results"
        report.mkdir()
        for i,row in enumerate(si,1):
            net=row["net"]
            _limits(row)
            pair=row.get("pair")
            demand(pair is None or isinstance(pair,list) and len(pair)==2 and len(set(pair))==2
                   and net in pair and all(n in wanted for n in pair), f"{net} 指定的差分配对不成立")
            driver=_pin(board,row["driver"],net)
            if row.get("require_ibis"):
                demand(si_rules.get("require_ibis") is True,"要求 IBIS 时须同时设置 require_ibis=true")
            p=report/f"si-{i}.json"
            args=["si",pcb,"--net",net,"--driver",driver,"--rules",rules,"--json",p,
                  "--spice",report/f"si-{i}-spice"]
            if "library" in spec:
                args.extend(("--lib",address(root,spec["library"])))
            run=invoke(exe,*args,ok=(0,1),logfile=report/f"si-{i}.txt")
            proof=interpret_si(read_data(p),row,run.returncode)
            proof["raw"]=p.name
            result["si"].append(proof)
        if pi:
            binds={}
            for row in pi:
                net=row["net"]
                r=declared_pi[net]
                demand(isinstance(r,dict) and all(k in r for k in ("current","from","to")),
                       f"{net} 需要负载电流和精确的 from/to 端点")
                dest_sites=r["to"]
                binds[net]=(_endpoints(board,net,r["from"]),
                            _endpoints(board,net,list(dest_sites) if isinstance(dest_sites,dict) else dest_sites))
                demand(not set(binds[net][0]) & set(binds[net][1]),f"{net} 电流源和负载端点重合")
            p=report/"thermal.json"
            run=invoke(exe,"thermal",pcb,"--rules",rules,"--json",p,ok=(0,1),logfile=report/"thermal.txt")
            raw=read_data(p)
            for row in pi:
                proof=interpret_pi(raw,row,binds[row["net"]],run.returncode)
                proof["raw"]=p.name
                result["pi"].append(proof)
        result["ok"]=all(x["ok"] for x in result["si"]+result["pi"])
        demand(base_sha==digest(pcb) and rules_sha==digest(rules),"分析期间板子或规则已改变")
        write_data(report/"analysis.json",result)
        demand(not dest.exists() and not dest.is_symlink(),"输出路径已被占用")
        report.rename(dest)
    return result
