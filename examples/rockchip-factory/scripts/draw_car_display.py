"""Prepare, draw in the sample's final location, or verify the native schematic."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

from car_display_design import PROJECT, SAMPLE, TITLE, design

ROOT=SAMPLE.parents[1]
SCRIPTS=ROOT/"skills"/"easyeda-cli-schematic"/"scripts"
NATIVE=SAMPLE/"hardware"/PROJECT
sys.path.insert(0,str(SCRIPTS))

from layout import plan
from native import Bridge, draw_layout, verify_project
from read_eda import json_write


def git(*args):
    p=subprocess.run(["git","-C",str(ROOT),*args],text=True,capture_output=True,check=True,encoding="utf-8")
    return p.stdout.strip()


def create_guard():
    main=git("symbolic-ref","-q","--short","refs/remotes/origin/HEAD") or "main"
    main=main.removeprefix("origin/")
    if git("branch","--show-current")!=main:
        raise ValueError(f"draw directly on the repository's {main} branch")
    if (SAMPLE/".git").exists() or NATIVE.resolve()!=NATIVE or NATIVE.exists():
        raise ValueError(f"draw only the first time into the final sample directory {NATIVE}; use verify for existing")
    if git("ls-files","--unmerged","--",str(NATIVE.relative_to(ROOT))):
        raise ValueError("the project has unresolved Git changes")


def inputs():
    circuit,catalog,rules=design()
    layout=plan(circuit,catalog,rules)
    return circuit,catalog,rules,layout


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("prepare","draw","verify"))
    p.add_argument("--run",required=True,help="new one-level run directory under the example's out/")
    p.add_argument("--cli",default="lceda-pro")
    a=p.parse_args()
    try:
        if not a.run or Path(a.run).name!=a.run or a.run in (".","..") or ":" in a.run:
            raise ValueError("run name must be one simple directory name")
        folder=SAMPLE/"out"/a.run
        if not folder.resolve().is_relative_to((SAMPLE/"out").resolve()):
            raise ValueError("run files must be contained in the example's out/")
        if a.action=="draw":
            create_guard()
        cli=None if a.action=="prepare" else shutil.which(a.cli)
        if a.action!="prepare" and (not cli or Path(cli).name.casefold() not in ("lceda-pro.exe","lceda-pro")):
            raise ValueError("the official lceda-pro CLI is required")
        circuit,catalog,rules,layout=inputs()
        folder.mkdir(parents=True,exist_ok=False)
        for name,obj in (("circuit",circuit),("catalog",catalog),("groups",rules),("layout",layout)):
            json_write(folder/(name+".json"),obj)
        print(f"{layout['parts']} devices, {layout['connected_pins']} wired pins, "
              f"{len(layout['pages'])} pages, {layout['local_wires']} local wire groups",flush=True)
        if a.action=="prepare":
            return 0
        audit=folder/"cli-audit"
        if a.action=="draw":
            ok=draw_layout(layout,circuit,catalog,NATIVE,cli,audit_dir=audit,contest_title=TITLE,erc=True)
        else:
            audit.mkdir()
            report={"ok":False,"parts":layout["parts"],"pins":layout["connected_pins"]}
            try:
                verify_project(layout,circuit,NATIVE/(PROJECT+".eprj3"),Bridge(cli,audit),report,
                               contest_title=TITLE,erc=True)
            finally:
                json_write(audit/"verification.json",report)
            ok=report["ok"]
        return 0 if ok else 1
    except (OSError,ValueError,RuntimeError,KeyError,subprocess.CalledProcessError) as exc:
        print(str(exc),file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
