"""Create, guard, review and commit the real project, all in its original directory."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import sys

from ..eda import InputError, locate_pcb, read_pcb, read_pcb_text
from ..review import compare, read_expected
from .git_project import ProjectRepo


def scope_review(repo, base, *, board=None, expected=None):
    pcb,_=locate_pcb(repo.index,board)
    repo.relative(pcb)
    revision,before=repo.blob(base,pcb)
    current=read_pcb(pcb)
    baseline=read_pcb_text(before.decode("utf-8-sig"),pcb)
    changes=compare(baseline,current)
    allowed=set(read_expected(expected)) if expected else set()
    key=lambda d:(d.ref,d.pad)
    extra=sorted(set(changes)-allowed,key=key)
    missing=sorted(allowed-set(changes),key=key)
    repo.assert_current()
    return {"project":str(repo.index),"main":repo.main,"base":revision,"head":repo.head,
            "pcb":repo.relative(pcb),"changes":[asdict(x) for x in changes],
            "unexpected":[asdict(x) for x in extra],"missing":[asdict(x) for x in missing],
            "scope":"pad-to-net bindings only","ok":not extra and not missing}


def main(argv=None, *, scripts):
    p=argparse.ArgumentParser(prog="eda_factory",description="在原工程目录管理、改版和复核 Git 历史")
    sub=p.add_subparsers(dest="action",required=True)
    new=sub.add_parser("project-init",help="创建新的嘉立创工程，在同一目录立即建仓并提交基线")
    new.add_argument("directory",type=Path)
    new.add_argument("--name",help="项目显示名称，默认与目录名一致")
    new.add_argument("--main",default="main",help="仅新仓库的初始主分支，默认 main")
    new.add_argument("--cli",default="lceda-pro",help="嘉立创 EDA 专业版官方 CLI")
    new.add_argument("--schematic-only",action="store_true",help="显式创建只有原理图的工程")
    pack=sub.add_parser('project-release',help='清除旧制造包，在原工程已提交的 HEAD 上重新生成带 Git hash 的制造资料')
    pack.add_argument('project',type=Path)
    pack.add_argument('--main',help='明确项目现有主分支，仅在识别有歧义时使用')
    pack.add_argument('--board',help='多块 PCB 时选择板名')
    pack.add_argument('--cli',default='lceda-pro',help='嘉立创 EDA 专业版官方 CLI')
    for action,text in (("project-status","查看原工程主分支和未提交改动"),
                        ("project-commit","在主分支提交明确指定的文件"),
                        ("project-review","从 Git 历史直接对比工作区焊盘网络，不签出基线")):
        f=sub.add_parser(action,help=text)
        f.add_argument("project",type=Path)
        f.add_argument("--main",help="明确项目现有主分支，仅在识别有歧义时使用")
        if action=="project-commit":
            f.add_argument("--file",action="append",required=True,type=Path,help="工程内相对路径，可多次给")
            f.add_argument("-m","--message",required=True)
        if action=="project-review":
            f.add_argument("--base",default="HEAD")
            f.add_argument("--board")
            f.add_argument("--expect",type=Path)
    a=p.parse_args(argv)
    try:
        cli=None
        if a.action=='project-release' or a.action=='project-init' and not a.schematic_only:
            cli=shutil.which(a.cli)
            if not cli or Path(cli).name.casefold() not in ('lceda-pro','lceda-pro.exe'):
                raise InputError('找不到嘉立创 EDA 专业版官方 CLI；--cli 可指定 lceda-pro 的完整路径')
        if a.action=="project-init":
            from .bootstrap import create
            result=create(a.directory,name=a.name,main=a.main,cli=cli,scripts=scripts)
        elif a.action=='project-release':
            from .release import release
            result=release(ProjectRepo(a.project,main=a.main),cli=cli,scripts=scripts,board=a.board)
        else:
            project=ProjectRepo(a.project,main=a.main)
            if a.action=="project-status":
                result=project.report()
            elif a.action=="project-commit":
                result=project.commit([project.root/path for path in a.file],a.message)
            else:
                result=scope_review(project,a.base,board=a.board,expected=a.expect)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result.get("ok",True) else 1
    except (ValueError,OSError,RuntimeError,KeyError) as exc:
        print(f"嘉立创工程操作停止，{exc}",file=sys.stderr)
        return 2
