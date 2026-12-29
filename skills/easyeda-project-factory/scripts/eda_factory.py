#!/usr/bin/env python3
"""Single launcher for the Git-first EasyEDA Pro Project Factory skill."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


ALIASES={"paper":"evidence","land":"land_pattern","netlist":"netlist"}
PROJECT={"project-init","project-status","project-review","project-commit","project-release"}
READ_ONLY={"inspect","pack","batch-dfm","simulate","supply"}


def repo_root(explicit=None):
    requested=explicit or os.environ.get("PCB_REVCHECK_ROOT")
    here=Path(__file__).resolve()
    candidates=[Path(requested)] if requested else [*here.parents,Path.cwd(),Path("E:/project/pcb-revcheck")]
    for p in candidates:
        if (p/"pcb_revcheck"/"workbench"/"project_cli.py").is_file() and (p/"skills"/"easyeda-cli-schematic").is_dir():
            return p.resolve()
    raise ValueError("找不到 pcb-revcheck 仓库，使用 --root 或设置 PCB_REVCHECK_ROOT")


def datasheet(argv):
    from pcb_revcheck.factory.evidence import audit, profile, sources
    from pcb_revcheck.workbench.common import write_data
    p=argparse.ArgumentParser(prog="eda_factory datasheet",description="抓取锁定的资料或逐脚核对")
    p.add_argument("action",choices=("fetch","audit"))
    p.add_argument("profile",type=Path)
    p.add_argument("--sources",required=True,type=Path)
    p.add_argument("--out",type=Path)
    a=p.parse_args(argv)
    spec=profile(a.profile)
    data=sources(spec,a.sources,download=True) if a.action=="fetch" else audit(spec,a.sources)
    if a.out:
        write_data(a.out,data,new=True)
    print(json.dumps({"action":a.action,"chip":spec["id"],"evidence_file":str(a.out) if a.out else None},
                     ensure_ascii=False))
    return 0


def run(argv=None):
    commands=PROJECT|READ_ONLY|ALIASES.keys()|{"datasheet","cad","dfm","copper","compare"}
    p=argparse.ArgumentParser(prog="eda_factory",description="在项目 Git 主分支做嘉立创工程操作")
    p.add_argument("--root",type=Path,help="包含本 Skill 后端的 pcb-revcheck 仓库")
    p.add_argument("command",choices=sorted(commands))
    p.add_argument("args",nargs=argparse.REMAINDER)
    a=p.parse_args(argv)
    try:
        root=repo_root(a.root)
        sys.path.insert(0,str(root))
        cmd=a.command
        if cmd in PROJECT:
            from pcb_revcheck.workbench.project_cli import main
            return main([cmd,*a.args],scripts=root/"skills"/"easyeda-cli-schematic"/"scripts")
        if cmd in ALIASES:
            path=root/"skills"/"easyeda-hardware-design"/"scripts"/(ALIASES[cmd]+".py")
            return subprocess.call([sys.executable,str(path),*a.args])
        if cmd=="cad":
            from pcb_revcheck.cad_cli import main
            return main(a.args,in_place_only=True)
        if cmd in {"dfm","copper","compare"}:
            from pcb_revcheck.cli import main
            return main([cmd,*a.args])
        if cmd=="datasheet":
            return datasheet(a.args)
        from pcb_revcheck.workbench.cli import main
        return main([cmd,*a.args])
    except (OSError,ValueError,ImportError,KeyError,RuntimeError) as exc:
        print(f"嘉立创多工程工厂停止，{exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(run())
