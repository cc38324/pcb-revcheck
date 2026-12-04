"""Command-line entry point for the reproducible building and rule workflow."""

import argparse
import json
from pathlib import Path
import sys

from .evidence import json_read, profile, sources
from .library import build, invoke, tool_path


def main(argv=None):
    parser=argparse.ArgumentParser(prog="pcb-revcheck factory",description="按锁定资料验证并生成嘉立创草稿库和项目规则")
    cmds=parser.add_subparsers(dest="action",required=True)
    fetch=cmds.add_parser("fetch",help="获取并核对公开原件，选配拉取供货库到指定目录")
    fetch.add_argument("profile",type=Path)
    fetch.add_argument("sources",type=Path)
    fetch.add_argument("--catalog",type=Path)
    fetch.add_argument("--tool",type=Path)
    make=cmds.add_parser("build",help="按资料核对封装及引脚，生成分组原生库草稿")
    make.add_argument("profile",type=Path)
    make.add_argument("--sources",type=Path,required=True)
    make.add_argument("--catalog",type=Path,required=True)
    make.add_argument("--out",type=Path,required=True)
    make.add_argument("--tool",type=Path)
    inject=cmds.add_parser("apply-rules",help="校对位号脚号后，把可表达规则写入另一个工程目录")
    inject.add_argument("project",type=Path)
    inject.add_argument("--plan",type=Path,required=True)
    inject.add_argument("--out",type=Path,required=True)
    inject.add_argument("--board")
    inject.add_argument("--tool",type=Path)
    verify=cmds.add_parser("check-rules",help="读回原生规则和随工程保存的约束并检查")
    verify.add_argument("project",type=Path)
    verify.add_argument("--board")
    verify.add_argument("--tool",type=Path)
    args=parser.parse_args(argv)
    try:
        if args.action=="fetch":
            spec=profile(args.profile)
            result=sources(spec,args.sources,download=True)
            if args.catalog is not None:
                args.catalog.mkdir(parents=True,exist_ok=True)
                invoke(tool_path(args.tool),"lib","pull","--lib",args.catalog,spec["catalog"]["lcsc"],"--no-3d")
            out={"sources":result,"catalog":str(args.catalog) if args.catalog is not None else None}
        elif args.action=="build":
            spec=profile(args.profile)
            out=build(spec,args.sources,args.catalog,args.out,tool_path(args.tool))
        elif args.action=="apply-rules":
            from .rules import apply
            out=apply(args.project,args.out,json_read(args.plan),tool_path(args.tool),args.board)
        else:
            from .rules import check
            out=check(args.project,tool_path(args.tool),args.board)
        print(json.dumps(out,ensure_ascii=False,indent=2))
        if args.action=="check-rules" and not out["selected_checks_passed"]:
            return 1
        return 0
    except (OSError,ValueError,KeyError,TypeError,IndexError) as e:
        print(f"建库工厂停止，{e}",file=sys.stderr)
        return 2
