"""Command-line entry point for the integrated workbench workflows."""

import argparse
import json
from pathlib import Path
import sys

from ..factory.library import tool_path
from .common import write_data


def _output(parser):
    parser.add_argument("--out",required=True,type=Path)


def _tool(parser):
    parser.add_argument("--tool",type=Path,help="EasyEdaTool 可执行文件（默认 EASYEDATOOL 或 PATH）")


def _authorize(parser):
    parser.add_argument("--expect",required=True,type=Path,help="逐焊盘网络变化 JSON")
    parser.add_argument("--edit-ref",action="append",default=[],help="允许改动的一个位号，可多次给")
    parser.add_argument("--edit-copper",action="append",default=[],help="允许改动的一个关联铜网，可多次给")


def main(argv=None, *, stamper=None):
    p=argparse.ArgumentParser(prog="pcb-revcheck workbench",description="从证据、模块到嘉立创工程及可重跑的验收")
    cmd=p.add_subparsers(dest="action",required=True)
    inspect=cmd.add_parser("inspect",help="列出原生 PCB 位号、逐脚和跨选区网络，准备参考模块")
    inspect.add_argument("project",type=Path)
    inspect.add_argument("--ref",action="append",default=[])
    inspect.add_argument("--board")
    inspect.add_argument("--out",type=Path)
    pack=cmd.add_parser("pack",help="把已核验的电路或完整直线/通孔走线打包为可复用模块")
    pack.add_argument("project",type=Path)
    pack.add_argument("--design",required=True,type=Path)
    pack.add_argument("--spec",required=True,type=Path)
    _output(pack)
    plan=cmd.add_parser("plan",help="检查需求计划、库定义和模块端口，不写入工程")
    plan.add_argument("plan",type=Path)
    plan.add_argument("--out",type=Path)
    build=cmd.add_parser("build",help="生成含复用模块的原生项目，逐脚和铜几何读回")
    build.add_argument("plan",type=Path)
    _output(build)
    _tool(build)
    eco=cmd.add_parser("eco",help="按计划生成改版副本并保护未授权改动")
    eco.add_argument("before",type=Path)
    eco.add_argument("plan",type=Path)
    _authorize(eco)
    _output(eco)
    _tool(eco)
    audit=cmd.add_parser("eco-check",help="比较两份已有工程，保护未授权焊盘、布局、铜和机械数据")
    audit.add_argument("before",type=Path)
    audit.add_argument("after",type=Path)
    audit.add_argument("--out",type=Path)
    _authorize(audit)
    bat=cmd.add_parser("batch-dfm",help="以独立项目和规则表批量检查 DFM")
    bat.add_argument("manifest",type=Path)
    bat.add_argument("--out",type=Path)
    sim=cmd.add_parser("simulate",help="线性 RLC 小电路瞬态、波形和判定")
    sim.add_argument("spec",type=Path)
    _output(sim)
    sipi=cmd.add_parser("sipi",help="对指定实布网求解 SI 阶跃和 PI 直流压降/温升")
    sipi.add_argument("project",type=Path)
    sipi.add_argument("--spec",required=True,type=Path)
    _output(sipi)
    _tool(sipi)
    supply=cmd.add_parser("supply",help="只读复查立创零售详情及替代候选")
    inn=supply.add_mutually_exclusive_group(required=True)
    inn.add_argument("--spec",type=Path)
    inn.add_argument("--bom",type=Path)
    supply.add_argument("--boards",type=int,default=1,help="BOM 所需板数，默认为 1")
    supply.add_argument("--snapshots",type=Path,help="离线目录，文件名 C编号.html")
    supply.add_argument("--out",type=Path)
    args=p.parse_args(argv)
    a=args.action
    try:
        if a=="inspect":
            from .modules import inspect_source
            result=inspect_source(args.project,args.board,args.ref)
        elif a=="pack":
            from .modules import pack
            result=pack(args.project,args.design,args.spec,args.out)
        elif a=="plan":
            from .modules import compose
            design,contract=compose(args.plan)
            result={"design":design,"contract":contract}
        elif a in ("build","eco"):
            from .run import generate
            change=(args.before,args.expect,set(args.edit_ref),set(args.edit_copper)) if a=="eco" else None
            result=generate(args.plan,args.out,tool_path(args.tool),eco=change,stamper=stamper)
        elif a=="eco-check":
            from .run import eco_verify
            result=eco_verify(args.before,args.after,args.expect,edit_refs=set(args.edit_ref),
                              edit_copper=set(args.edit_copper))
        elif a=="batch-dfm":
            from .run import batch_diagnostics
            result=batch_diagnostics(args.manifest)
        elif a=="simulate":
            from .circuit import simulate
            result=simulate(args.spec,args.out)
        elif a=="sipi":
            from .analysis import analyze
            result=analyze(args.project,args.spec,args.out,tool_path(args.tool))
        else:
            from .supply import check_supply
            result=check_supply(args.spec,bom=args.bom,boards=args.boards,snapshots=args.snapshots)
        if args.out is not None and a not in ("build","eco","simulate","sipi"):
            write_data(args.out,result,new=True)
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
        ok=result.get("ok",result.get("checks",{}).get("requested_checks_ok",True))
        return 0 if ok else 1
    except (OSError,ValueError,KeyError,TypeError,IndexError) as exc:
        print(f"嘉立创多工程工厂停止，{exc}",file=sys.stderr)
        return 2
