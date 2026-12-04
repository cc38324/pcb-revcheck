"""Transactional generation, ECO safeguards and per-board check orchestration."""

from collections import Counter
from dataclasses import asdict
import os
from pathlib import Path
import subprocess

from ..board import read_geometry
from ..dfm import check_board, read_rules
from ..eda import component_attributes, read_pcb
from ..factory.evidence import demand
from ..factory.library import invoke
from ..review import compare, read_expected
from .common import address, digest, read_data, relative_source, signature, staged, write_data
from .modules import COPPER_LAYERS, _board, _part_geometry, compose, stackup, verify_native


def _run_tool(exe, args, log, *, lib=None):
    env={**os.environ}
    if lib is not None:
        env["EASYEDATOOL_LIB"]=str(lib)
    result=subprocess.run([exe,*map(str,args)],env=env,capture_output=True,
                          text=True,encoding="utf-8",errors="replace",check=False)
    log.write_text(result.stdout+result.stderr,encoding="utf-8",newline="\n")
    demand(result.returncode==0,f"EasyEdaTool {args[0]} 退出 {result.returncode}：{(result.stderr or result.stdout)[-1800:]}")
    return result


def _copper_snapshot(project, skip):
    _,_,d=_board(project)
    result=Counter()
    for r in d.active():
        b=r.body
        # Scheduled ECO exceptions apply to complete, explicitly named copper
        # nets only, never unbound geometry, a plane of another net or holes.
        if b.get("netName") in skip:
            continue
        if r.kind in ("VIA","POUR","POURED","PLANE","BOARD","REGION","PAD") or (
                r.kind in ("LINE","ARC","CARC","FILL","POLY","TEARDROP","TRACK") and
                b.get("layerId") in COPPER_LAYERS | {11,12,47}):
            stable={k:v for k,v in b.items() if k not in ("zIndex","locked","partitionId","groupId")}
            result[(r.kind,signature(stable))]+=1
    return result


def eco_verify(before, after, expected, *, edit_refs, edit_copper):
    orig, new=read_pcb(before),read_pcb(after)
    expected=read_expected(expected)
    got=compare(orig,new)
    missing=set(expected)-set(got)
    extra=set(got)-set(expected)
    demand(not missing and not extra,
           f"ECO 不符合预期，漏 {sorted(missing,key=repr)[:5]}，多 {sorted(extra,key=repr)[:5]}")
    demand(all(r.ref in edit_refs for r in got), "预期变更未列入可改位号")
    a,b=read_geometry(before),read_geometry(after)
    all_a={v.ref for v in a.components}
    all_b={v.ref for v in b.components}
    frozen=all_a-edit_refs
    demand(frozen==all_b-edit_refs and edit_refs <= all_a|all_b, "存在未授权器件、拼错位号或缺少受保护器件")
    demand(_part_geometry(a,frozen,allow_void=True)==_part_geometry(b,frozen,allow_void=True),
           "非改版器件的位置、面、外形、角度或焊盘改变")
    def attribute_set(board):
        refs=component_attributes(board.doc,board.path,"Designator")
        return sorted((refs[parent],r.body.get("key",""),signature(r.body.get("value"))) for r in board.doc.active("ATTR")
                      if (parent:=r.body.get("parentId")) in refs and refs[parent] in frozen)
    demand(attribute_set(a)==attribute_set(b),"非改版器件的型号、参数或原生属性改变")
    demand(stackup(a.doc)==stackup(b.doc), "改版改变了板层结构")
    used={n for p,n in orig.nets.items() if p[0] in edit_refs} | {n for p,n in new.nets.items() if p[0] in edit_refs}
    demand(edit_copper<=used, "可改铜网必须跟本次改版的器件有关")
    demand(_copper_snapshot(before,edit_copper)==_copper_snapshot(after,edit_copper),
           "改版影响了未授权的铜、钻孔、板边或区域")
    return {"changes":[asdict(x) for x in got],"protected_refs":sorted(frozen),
            "editable_copper_nets":sorted(edit_copper),"readback_ok":True}


def _validate(pcb, exe, project, logs, plan, root):
    check=logs/"native-check.json"
    raw=invoke(exe,"check",project,"--json",check,"--no-drc",ok=(0,1),logfile=logs/"check.txt")
    ch=read_data(check)
    demand(all(k in ch for k in ("sch_pins","pcb_pads","differences","conflicts","pages")),
           "原理图检查未返回预期证据")
    demand(bool(ch["pages"]) and ch["sch_pins"]>0 and not ch["differences"] and not ch["conflicts"]
           and ch["sch_pins"]==ch["pcb_pads"],
           "原理图和 PCB 未逐脚对齐")
    if "dfm_rules" in plan:
        dfm_rules=address(root,plan["dfm_rules"])
    else:
        cfg=project/"factory-dfm.toml"
        dfm_rules=cfg if cfg.is_file() else None
    check_board_report=check_board(pcb,rules=read_rules(dfm_rules))
    out={"netlist_and_format":ch,"native_check_exit":raw.returncode,"dfm":check_board_report.as_json()}
    for action in ("erc","drc"):
        if plan.get("checks",{}).get(action,False):
            args=[action, project, "--json",logs/f"{action}.json"]
            if "native_rules" in plan:
                args+=["--rules",address(root,plan["native_rules"])]
            p=invoke(exe,*args,ok=(0,1),logfile=logs/f"{action}.txt")
            demand((logs/f"{action}.json").is_file(),f"{action} 未产生验收结果")
            out[f"{action}_exit"]=p.returncode
    if plan.get("checks",{}).get("pdf"):
        target=logs/"schematic.pdf"
        invoke(exe,"pdf",project,"-o",target,logfile=logs/"pdf.txt")
        demand(target.is_file() and target.stat().st_size>0,"未输出用于审核的原理图 PDF")
        out["schematic_pdf"]="workbench-checks/schematic.pdf"
    out["requested_checks_ok"]=not any(out[k] for k in ("native_check_exit","erc_exit","drc_exit") if k in out) \
        and check_board_report.ok
    return out


def generate(plan_path, output, exe, *, eco=None, stamper=None):
    plan=read_data(plan_path)
    root=Path(plan_path).resolve().parent
    design,contract=compose(plan_path)
    out=Path(output).resolve()
    for item in contract["modules"].values():
        if "source_board" in item:
            src=Path(item["source_board"]).parent
            base=src.parent if src.name=="pcb" else src
            demand(not out.is_relative_to(base),"新工程不能位于源工程内")
    if eco:
        before, expected, edit_refs, edit_copper=eco
        _,index,_=_board(before)
        demand(index is not None and not out.is_relative_to(index.resolve().parent),
               "改版输出须是原工程外的新目录")
        old_files={p:digest(p) for p in [index,*index.parent.glob("pcb/*.epcb2"),*index.parent.glob("sch/**/*.esch2")]}
    lib=address(root,plan["library"]) if "library" in plan else None
    with staged(output) as (tmp,dest):
        recipe=tmp/"design.json"
        target=tmp/"project"
        logs=tmp/"logs"
        logs.mkdir()
        write_data(recipe,design)
        _run_tool(exe,["gen",recipe,"--out",target,"--no-drc","--no-pour"],logs/"gen.txt",lib=lib)
        readback=verify_native(target,design,contract)
        constraint_report=None
        if "constraints_plan" in plan:
            from ..factory.rules import apply
            compiled=tmp/"constrained"
            constraint_report=apply(target,compiled,read_data(address(root,plan["constraints_plan"])),exe)
            target=compiled
            readback=verify_native(target,design,contract)
        pcb,index,_=_board(target)
        if plan.get("titleblock") is not None:
            demand(stamper is not None, "项目请求比赛图签，请经 Skill 入口或指定图签脚本运行")
            demand(isinstance(plan["titleblock"],str) and plan["titleblock"].strip(), "比赛项目名称不能为空")
            seen,updated=stamper(index,plan["titleblock"])
            demand(seen>=1 and updated==seen,"比赛图签未完整写入")
            readback["titleblock_pages"]=seen
        result={"schema":1,"mode":"eco" if eco else "compose","scope":"engineering_draft",
                "input_plan":relative_source(plan_path,dest),
                "production_release_allowed":False,"contract":contract,"readback":readback,
                "checks":_validate(pcb,exe,target,logs,plan,root)}
        if constraint_report is not None:
            result["checks"]["factory_constraints"]=constraint_report
            result["checks"]["requested_checks_ok"] &= constraint_report["selected_checks_passed"]
        if eco:
            result["eco"]=eco_verify(before,target,expected,edit_refs=edit_refs,edit_copper=edit_copper)
            demand(all(digest(p)==h for p,h in old_files.items()),"输入工程在改版期间发生变化，请重跑")
        for data in contract["modules"].values():
            if "source_board" in data:
                demand(digest(Path(data["source_board"]))==data["source_identity"]["board_sha256"],
                       "源板在生成期间发生变化，请重跑")
                data["source_board"]=relative_source(data["source_board"],dest)
        for link in design.get("reuse",[]):
            link["from"]=relative_source(link["from"],dest/"workbench-checks")
        write_data(logs/"reviewed-design.json",design,new=True)
        logs.rename(target/"workbench-checks")
        write_data(target/"workbench-report.json",result,new=True)
        demand(not dest.exists() and not dest.is_symlink(),"输出路径已被占用")
        target.rename(dest)
    return result


def batch_diagnostics(manifest):
    data=read_data(manifest)
    root=Path(manifest).resolve().parent
    entries=data["projects"]
    demand(data.get("schema")==1 and entries,"多工程清单缺项目")
    result={}
    for p in entries:
        name=p["name"]
        demand(isinstance(name,str) and name and name not in result,"多工程清单位号重名")
        pcb=address(root,p["project"])
        rules=read_rules(address(root,p["rules"])) if p.get("rules") else None
        result[name]=check_board(pcb,p.get("board"),rules).as_json()
    return {"ok":all(p["ok"] for p in result.values()),"projects":result}
