"""Reproducible, bounded examples for routed reuse and RK3588 draft reuse."""

import argparse
import copy
import json
from pathlib import Path
import shutil
import sys

from ..eda import locate_pcb
from ..factory.evidence import demand
from ..factory.library import invoke, tool_path
from ..geometry import MILS
from .analysis import analyze
from .circuit import simulate
from .common import digest, read_data, staged, write_data
from .modules import _board, pack
from .run import batch_diagnostics, eco_verify, generate


STACK={"layers":4,"stackup":"JLC04161H-3313"}
SIGNALS={"1":"TYPEC0_OTG_DP","2":"TYPEC0_OTG_DM","3":"VBUS_LAB"}
TERMINAL={"name":"DEMO_TEST_PORTS","designator":"J","ic":True,
          "right":[["1","DP"],["2","DM"],["3","VBUS"]]}
END={"name":"DEMO_END","designator":"J","outline":[-.45,-1.35,.9,1.6],
     "pads":[["1",0,0,.27,.15],["2",0,-.33,.27,.15],["3",0,-1.1,.42,.35]]}
PASSIVE={"name":"DEMO_PASSIVE","designator":"R","left":[["1","1"]],"right":[["2","2"]]}
MONITOR={"name":"DEMO_MONITOR","designator":"J","left":[["1","1"],["2","2"]]}
LAND={"name":"DEMO_0603","designator":"R","outline":[-.9,-.45,1.8,.9],
      "pads":[["1",-.55,0,.63,.78],["2",.55,0,.63,.78]]}
MONITOR_LAND={"name":"DEMO_MONITOR_PAD","designator":"J","outline":[-.2,-1,.4,1.2],
              "pads":[["1",0,0,.35,.35],["2",0,-.75,.35,.35]]}


def _base(name="Factory_Reuse_Demo"):
    return {"project":{"name":name,"schematic":"Factory modules","time":"2026-12-04 12:00:00"},
            "board":{**STACK,"outline":[[0,0],[45,0],[45,26],[0,26]]},"schematic":{"layout":"pages"},
            "blocks":[{"name":"STARTUP","title":"3.3 V RC reset monitor","regions":[[5,14,32,23]]}],
            "symbols":[PASSIVE,MONITOR],"footprints":[LAND,MONITOR_LAND],
            "parts":[
                {"ref":"R1","sym":"DEMO_PASSIVE","fp":"DEMO_0603","value":"1k","group":"STARTUP",
                 "pcb":[10,19],"nets":{"1":"VDD_3V3_LAB","2":"RESET_RC"}},
                {"ref":"C1","sym":"DEMO_PASSIVE","fp":"DEMO_0603","value":"1uF","group":"STARTUP",
                 "pcb":[15,19],"nets":{"1":"RESET_RC","2":"GND"}},
                {"ref":"J3","sym":"DEMO_MONITOR","fp":"DEMO_MONITOR_PAD","value":"Supply terminals","group":"STARTUP",
                 "pcb":[8,21],"nets":{"1":"VDD_3V3_LAB","2":"GND"}},
            ]}


def _seed(root,exe):
    project=root/"reference"
    design={"project":{"name":"USB2_POWER_LAB_SOURCE","time":"2026-12-04 12:00:00"},
            "board":{**STACK,"outline":[[0,0],[35,0],[35,15],[0,15]]},
            "blocks":[{"name":"COUPON","regions":[[3,3,32,13]]}],
            "symbols":[TERMINAL],"footprints":[END],"parts":[
                {"ref":r,"sym":TERMINAL["name"],"fp":END["name"],"pcb":[x,9],"group":"COUPON",
                 "value":v,"nets":SIGNALS} for r,x,v in (("J1",8,"Lab launch"),("J2",25,"Lab load"))]}
    recipe=root/"reference-design.json"
    write_data(recipe,design,new=True)
    invoke(exe,"gen",recipe,"--out",project,"--no-drc","--no-pour",logfile=root/"reference-generation.txt")
    pcb,_,doc=_board(project)
    ticket=max(row.ticket for row in doc.records.values())
    # Reviewed synthetic source copper, written only into the demo fixture.
    with pcb.open("a",encoding="utf-8",newline="\n") as f:
        for i,(n,off,w) in enumerate(zip(SIGNALS.values(),[0,-.33,-1.1],[.18,.18,.32]),1):
            hdr={"type":"LINE","ticket":ticket+i,"id":f"ffffee00cc2200{i:02x}"}
            y=(9+off)/MILS
            row={"partitionId":"","groupId":0,"netName":n,"layerId":1,
                 "startX":8/MILS,"startY":y,"endX":25/MILS,"endY":y,"width":w/MILS,"locked":False,"zIndex":-1}
            f.write(json.dumps(hdr,separators=(",",":"))+"||"+json.dumps(row,separators=(",",":"))+"|\n")
    return project,recipe


def _expect_error(action,expected_text):
    try:
        action()
    except ValueError as e:
        if expected_text in str(e):
            return str(e)
        raise
    raise ValueError(f"负例漏报 {expected_text}")


def run_demo(out,exe,stamp):
    with staged(out) as (tmp,dest):
        root=tmp/"demo"
        root.mkdir()
        source,recipe=_seed(root,exe)
        pcb,_=locate_pcb(source)
        source_sha=digest(pcb)
        request=root/"module-spec.json"
        write_data(request,{"schema":1,"module":"USB2_Power_Lab",
                   "provenance":"Synthetic locally generated coupon; no copied RK3588 reference routing.",
                   "refs":["J1","J2"],"ports":{"TYPEC0_OTG_DP":"io","TYPEC0_OTG_DM":"io","VBUS_LAB":"supply"},
                   "routed":{"window_mm":[6,6,28,11],"nets":list(SIGNALS.values())}})
        module=root/"usb2-power.module.json"
        write_data(module,pack(source,recipe,request,module),new=True)
        base=root/"startup-base.json"
        write_data(base,_base())
        write_data(root/"bound-pair.json",{"schema":1,"intent":"validation_only","pairs":[{
            "name":"TYPEC0_OTG","rule":"USB2_LAB_90",
            "positive":{"ref":"J101","pad":"1","net":"TYPEC0_OTG_DP"},
            "negative":{"ref":"J101","pad":"2","net":"TYPEC0_OTG_DM"},
            "target_ohm":90,"relative_tolerance":.1,"skew_lt_mm":.508,"length_lt_mm":100,
            "max_vias_per_net":0,"gap_mm":.149,"width_min_mm":.11,
            "source":"Demonstration limits for the synthetic lab coupon, not a routed product qualification."
        }]})
        plan=root/"wish-plan.json"
        requested={"schema":1,"brief":"复用测试板原有 USB2 与电流走线路径，新加 3.3 V RC 监测。",
                   "titleblock":"USB2 模块复用与 RC 监测验证","base_design":base.name,
                   "checks":{"pdf":True},"constraints_plan":"bound-pair.json",
                   "modules":[{"instance":"USB_TEST","title":"Reused USB2 and power coupon","module":module.name,
                     "mode":"routed","ref_map":{"J1":"J101","J2":"J102"},
                     "ports":{k:k for k in SIGNALS.values()},"translate_mm":[2,2],"region_mm":[4,4,39,13]}]}
        write_data(plan,requested)
        new=root/"project"
        report=generate(plan,new,exe,stamper=stamp)
        demand(report["checks"]["requested_checks_ok"],"演示默认网表和制造检查未通过")
        demand(report["readback"]["instances"]["USB_TEST"]["verified_copper_records"]==3,"演示铜读回数量不符")
        rc={"schema":1,"evidence":"Linear 1 kΩ × 1 µF ideal bench circuit at 3.3 V, zero initial charge.",
            "transient":{"step_s":1e-5,"stop_s":.004},"observe":["RC","VDD"],
            "board_binding":{"project":"project","pins":[{"ref":r,"pad":p,"net":n} for r,p,n in (
                ("R1","1","VDD_3V3_LAB"),("R1","2","RESET_RC"),("C1","1","RESET_RC"),("C1","2","GND"))]},
            "parts":[{"ref":"V1","kind":"V","plus":"VDD","minus":"0","value":3.3},
                     {"ref":"R1","kind":"R","plus":"VDD","minus":"RC","value":1000},
                     {"ref":"C1","kind":"C","plus":"RC","minus":"0","value":1e-6}],
            "checks":[{"time_s":.001,"node":"RC","min_v":2.07,"max_v":2.1}]}
        rc_file=root/"rc-sim.json"
        write_data(rc_file,rc)
        scope=simulate(rc_file,root/"rc-results")
        demand(scope["ok"],"RC 数值验证未通过")
        (root/"sipi.toml").write_text(
            "[si]\nrequire_stackup = true\nrise = '500ps'\nr_diff = 90\n"
            "[thermal.nets]\nVBUS_LAB = { current = 0.08, from = 'J101.3', to = 'J102.3' }\n",encoding="utf-8")
        a={"schema":1,"evidence":"Four-layer lab coupon. No GND plane modeling; limits are demonstration thresholds.",
           "rules":"sipi.toml","si":[{"net":"TYPEC0_OTG_DP","pair":["TYPEC0_OTG_DP","TYPEC0_OTG_DM"],
                   "driver":"J101.1","min_ohm":81,"max_ohm":99,"require_plane":False}],
           "pi":[{"net":"VBUS_LAB","drop_max_v":.01}]}
        a_path=root/"sipi.json"
        write_data(a_path,a)
        sipi=analyze(new,a_path,root/"sipi-results",exe)
        demand(sipi["ok"],f"SI/PI 演示失败 {sipi}")
        changed=copy.deepcopy(_base())
        changed["parts"].append({"ref":"J4","sym":"DEMO_MONITOR","fp":"DEMO_MONITOR_PAD",
            "value":"ECO monitor","group":"STARTUP","pcb":[23,19],"nets":{"1":"RESET_RC","2":"GND"}})
        expected=root/"expected-eco.json"
        write_data(expected,[{"ref":"J4","pad":p,"before":None,"after":n} for p,n in (("1","RESET_RC"),("2","GND"))])
        updated=root/"eco-project"
        eco_plan=root/"eco-plan.json"
        write_data(root/"eco-base.json",changed)
        write_data(eco_plan,{**requested,"base_design":"eco-base.json","checks":{"pdf":False}})
        eco_report=generate(eco_plan,updated,exe,eco=(new,expected,{"J4"},set()),stamper=stamp)
        demand(eco_report["checks"]["requested_checks_ok"],"ECO 目标不符合检查")
        bad=root/"bad-stack-plan.json"
        alt=copy.deepcopy(_base())
        alt["board"].pop("stackup")
        alt["board"]["layers"]=2
        write_data(root/"bad-stack-base.json",alt)
        write_data(bad,{**requested,"base_design":"bad-stack-base.json","checks":{}})
        failure=root/"rejected-stack-project"
        blocked_stack=_expect_error(lambda:generate(bad,failure,exe,stamper=stamp),"叠层")
        demand(not failure.exists(),"叠层负例不应产生新工程")
        blocked_eco=_expect_error(lambda:eco_verify(new,updated,expected,edit_refs=set(),edit_copper=set()),"可改位号")
        batch_file=root/"batch.json"
        write_data(batch_file,{"schema":1,"projects":[{"name":"new","project":"project"},
                                                     {"name":"eco","project":"eco-project"}]})
        batch=batch_diagnostics(batch_file)
        write_data(root/"batch-dfm-result.json",batch)
        demand(batch["ok"],"演示多工程 DFM 未通过")
        demand(digest(pcb)==source_sha,"演示源工程意外被改")
        result={"scope":"Synthetic routed coupon, not RK3588 functional hardware or a production release.",
                "ports":3,"transferred_copper_records":3,"rc_at_1ms_v":scope["checks"][0]["actual_v"],
                "native_constraint_readback":report["checks"]["factory_constraints"]["selected_checks_passed"],
                "si_ohm":sipi["si"][0]["impedance_ohm"],"pi_drop_v":sipi["pi"][0]["drop_v"],
                "eco":eco_report["eco"],"rejected_eco":blocked_eco,"rejected_stack":blocked_stack,
                "batch_diagnostics":list(batch["projects"]),"ok":True}
        write_data(root/"demo-result.json",result)
        demand(not dest.exists() and not dest.is_symlink(),"输出路径已被占用")
        root.rename(dest)
    return result


def run_rockchip(out,exe,stamp,source,source_recipe,draft_libraries):
    """Reuse the existing evidence-reviewed symbols only, never invented routing."""
    with staged(out) as (tmp,dest):
        root=tmp/"draft"
        root.mkdir()
        lib=root/"draft-library"
        parts=[]
        for part_id,folder in zip(("RK3588_FACTORY_DRAFT","RK806-1_FACTORY_DRAFT"),draft_libraries):
            d=read_data(folder/"evidence.json")
            demand(d["draft_part"]==part_id and d["release"]["allowed"] is False,
                   f"{folder} 不是指定的建库草稿")
            parts.append({"id":part_id,"pin_groups":len(d["unit_map"])})
            for src in sorted((folder/"library").rglob("*")):
                relative=src.relative_to(folder/"library")
                if src.is_file() and relative.parts[0] in ("parts","symbols","footprints","3d"):
                    into=lib/relative
                    demand(not into.exists(),"两个草稿库有同名文件冲突")
                    into.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copy2(src,into)
        files={}
        for name,ref,ports in (
            ("RK3588","U1",{"TYPEC0_OTG_DP":"io","TYPEC0_OTG_DM":"io","VDD_LOGIC":"supply","GND":"return"}),
            ("RK806","U2",{"GND":"return"})):
            request=root/f"{name}-module-spec.json"
            write_data(request,{"schema":1,"module":name,"refs":[ref],"ports":ports,
                       "provenance":"Evidence-backed Rockchip factory draft. Only listed nets confirmed and wired in source."})
            path=root/f"{name}.module.json"
            payload=pack(source,source_recipe,request,path)
            payload["source_board"]=str(_board(source)[0])
            write_data(path,payload)
            files[name]=(path,ref,ports)
        base=_base("RK3588_RK806_Module_Pilot")
        base["board"]["outline"]=[[0,0],[92,0],[92,71],[0,71]]
        write_data(root/"startup-base.json",base)
        modules=[]
        for name,at,region,new_ref in (
            ("RK3588",[27,50],[3,28,57,68],"U101"),("RK806",[74,50],[59,28,89,68],"U102")):
            path,ref,ports=files[name]
            modules.append({"instance":name,"module":path.name,"mode":"schematic",
                "title":name+" evidence reviewed draft",
                "ref_map":{ref:new_ref},"ports":{n:n for n in ports},"placement_mm":{ref:at},"region_mm":region})
        plan=root/"rockchip-plan.json"
        write_data(plan,{"schema":1,"brief":"复用已按资料核验的芯片功能块，添加独立 RC 小电路。",
                   "base_design":"startup-base.json","library":"draft-library","modules":modules,
                   "titleblock":"RK3588 与 RK806 功能块复用验证","checks":{"pdf":True}})
        result=generate(plan,root/"project",exe,stamper=stamp)
        receipt={"scope":"Schematic-only reuse of draft pin group libraries and reviewed nets; not reference DDR, PMIC power design, or a working board.",
                 "parts":parts,"readback":result["readback"],"native_checks_ok":result["checks"]["requested_checks_ok"],
                 "source_recipe_sha256":digest(source_recipe),"production_release_allowed":False}
        write_data(root/"rockchip-result.json",receipt)
        demand(not dest.exists() and not dest.is_symlink(),"输出路径已被占用")
        root.rename(dest)
    return receipt


def main(argv,stamp,*,rockchip=False):
    p=argparse.ArgumentParser(description="可复现的受控参考模块演示")
    p.add_argument("--out",required=True,type=Path)
    p.add_argument("--tool",type=Path)
    if rockchip:
        p.add_argument("--reference",required=True,type=Path)
        p.add_argument("--design",required=True,type=Path)
        p.add_argument("--rk3588",required=True,type=Path)
        p.add_argument("--rk806",required=True,type=Path)
    a=p.parse_args(argv)
    try:
        exe=tool_path(a.tool)
        result=run_rockchip(a.out,exe,stamp,a.reference,a.design,(a.rk3588,a.rk806)) if rockchip \
            else run_demo(a.out,exe,stamp)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result.get("native_checks_ok",True) else 1
    except (OSError,ValueError,KeyError,TypeError,IndexError) as e:
        print(f"演示停止，{e}",file=sys.stderr)
        return 2
