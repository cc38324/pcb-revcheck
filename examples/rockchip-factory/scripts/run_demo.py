"""Construct the two-chip validation project on the main workspace without modifying any source project."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

EXAMPLE=Path(__file__).resolve().parents[1]
PROJECT=EXAMPLE.parents[1]
sys.path.insert(0,str(PROJECT))

from pcb_revcheck.factory.evidence import demand, json_read, json_write
from pcb_revcheck.factory.library import invoke, tool_path
from pcb_revcheck.factory.rules import apply
from pcb_revcheck.eda import locate_pcb

sys.path.insert(0, str(PROJECT/"skills"/"easyeda-hardware-design"/"scripts"))
from titleblock import stamp_generated


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--rk3588",type=Path,required=True,help="factory build 的 RK3588 输出")
    ap.add_argument("--rk806",type=Path,required=True,help="factory build 的 RK806 输出")
    ap.add_argument("--out",type=Path,required=True)
    ap.add_argument("--tool",type=Path)
    args=ap.parse_args()
    output=args.out.resolve()
    demand(not output.exists(),"请指定尚不存在的验证工程目录")
    output.parent.mkdir(parents=True,exist_ok=True)
    exe=tool_path(args.tool)
    with TemporaryDirectory(dir=output.parent,prefix=".rockchip-demo-") as t:
        tmp=Path(t)
        lib=tmp/"library"
        units={}
        for source,key in ((args.rk3588,"RK3588_FACTORY_DRAFT"),(args.rk806,"RK806-1_FACTORY_DRAFT")):
            info=json_read(source/"evidence.json")
            demand(info["draft_part"]==key and not info["release"]["allowed"],f"{source} 不是指定验证草稿")
            units[key]=len(info["unit_map"])
            demand(not lib.resolve().is_relative_to(source.resolve()),"不能将库复制到自身下")
            for src in (source/"library").rglob("*"):
                relative=src.relative_to(source/"library")
                if src.is_file() and relative.parts[0] in ("parts","symbols","footprints","3d"):
                    dest=lib/relative
                    demand(not dest.exists(),f"合并库时 ID 冲突 {dest.name}")
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copy2(src,dest)
        env={**os.environ,"EASYEDATOOL_LIB":str(lib)}
        proc=subprocess.run([exe,"gen",str(EXAMPLE/"hardware"/"board.toml"),"--out",str(tmp/"project"),"--no-drc","--no-pour"],
                              env=env,capture_output=True,text=True,encoding="utf-8",check=False)
        demand(proc.returncode==0,proc.stdout+proc.stderr)
        seed=tmp/"project"
        _,index=locate_pcb(seed)
        count,updated=stamp_generated(index,"RK3588 与 RK806 建库工厂验证")
        demand(count==updated and count>1,"比赛图签未完整写入")
        verified=tmp/"with-rules"
        result=apply(seed,verified,json_read(EXAMPLE/"spec"/"board-rules.json"),exe)
        invoke(exe,"check",verified,"--no-drc",logfile=verified/"factory-logs"/"project-check.log")
        json_write(verified/"validation.json",{"schematic_sheets":count,"units":units,"rules":result})
        demand(not output.exists() and not output.is_symlink(),"目标验证工程已存在")
        verified.rename(output)
    print(output)
    print(f"{count} 张图纸，已写入 USB2 原生规则和 GND 例外，待布线检查未放行")

if __name__=="__main__":
    main()
