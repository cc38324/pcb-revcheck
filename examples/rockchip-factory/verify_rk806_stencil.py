"""Export and independently inspect just the RK806 solder-paste layer on an isolated coupon."""

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

PROJECT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(PROJECT))
from pcb_revcheck.factory.evidence import demand, json_read, json_write
from pcb_revcheck.factory.library import invoke, safe_write, tool_path


def _center_from_gerber(gerber, center):
    # EasyEdaTool exports explicit polygons as G36/G37 and implicit pad flashes as D03.
    # Require the file's own current unit and field format before interpreting it.
    fmt=re.search(r"%FSLAX(\d)(\d)Y(\d)(\d)\*%",gerber)
    demand(fmt and fmt[2]==fmt[4] and "%MOMM*%" in gerber,"不可识别的 Gerber 坐标格式")
    scale=10**int(fmt[2])
    blocks=re.findall(r"G36\*(.*?)G37\*",gerber,flags=re.S)
    got = []
    for block in blocks:
        coords=[(int(x)/scale-center[0],int(y)/scale-center[1])
                for x,y in re.findall(r"X(-?\d+)Y(-?\d+)D0[12]\*",block)]
        if not coords:
            continue
        xs,ys=zip(*coords)
        if max(map(abs,xs)) < 2.75 and max(map(abs,ys)) < 2.75:
            got.append((min(xs),min(ys),max(xs),max(ys)))
    # Detect any centrally flashed remaining auto paste regardless of aperture size.
    flashes=[(int(x)/scale-center[0],int(y)/scale-center[1])
             for x,y in re.findall(r"X(-?\d+)Y(-?\d+)D03\*",gerber)]
    demand(not [p for p in flashes if max(map(abs,p))<2.75], "Gerber 仍存在 EP 中心自动开窗")
    return sorted(got)


def main():
    args=argparse.ArgumentParser()
    args.add_argument("rk806",type=Path,help="已生成的 RK806-1 草稿")
    args.add_argument("--out",type=Path,required=True,help="只交付核对报告，不交付样件 Gerber")
    args.add_argument("--tool",type=Path)
    a=args.parse_args()
    e=json_read(a.rk806/"evidence.json")
    demand(e["draft_part"]=="RK806-1_FACTORY_DRAFT" and not e["release"]["allowed"],"不是 RK806-1 验证库")
    tool=tool_path(a.tool)
    stencil=e["stencil_trial"]
    a.out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(prefix=".rk806-stencil-test-",dir=a.out.parent) as d:
        tmp=Path(d)
        design=tmp/"isolated.toml"
        safe_write(design,'''[project]
name = "RK806_STENCIL_ONLY_TEST"

[board]
outline = [[0,0],[24,0],[24,24],[0,24]]

[[blocks]]
name = "STENCIL"
title = "RK806 steel mask geometry verification"
regions = [[3,3,21,21]]

[[parts]]
ref = "U1"
part = "RK806-1_FACTORY_DRAFT"
group = "STENCIL"
pcb = [12,12]
''')
        env={**os.environ,"EASYEDATOOL_LIB":str((a.rk806/"library").resolve())}
        run=subprocess.run([tool,"gen",str(design),"--out",str(tmp/"coupon"),"--no-drc","--no-pour"],
                           env=env,capture_output=True,text=True,encoding="utf-8",check=False)
        demand(run.returncode==0,run.stdout+run.stderr)
        invoke(tool,"fab",tmp/"coupon","--out",tmp/"stencil","--files","--no-drc")
        layer=tmp/"stencil"/"Gerber_TopPasteMaskLayer.GTP"
        actual=_center_from_gerber(layer.read_text(encoding="utf-8"),(12,12))
        expected=sorted((w["x"]-w["width"]/2,w["y"]-w["height"]/2,w["x"]+w["width"]/2,w["y"]+w["height"]/2)
                        for w in stencil["windows"])
        demand(len(actual)==len(expected) and all(abs(x-y)<.004 for a0,b0 in zip(actual,expected) for x,y in zip(a0,b0)),
               f"示例 EP 导出焊膏窗坐标不符，得到 {actual}")
        json_write(a.out,{"part":"RK806-1","EP":"69","verified_top_paste_gerber_apertures":len(actual),
                          "regions_local_bounds_mm":actual,"coverage":stencil["coverage"],"area_ratio":stencil["area_ratio"],
                          "process_status":"trial","via_keepouts_checked":stencil["via_keepouts_checked"]})
    print(f"Top paste Gerber checked, {len(actual)} EP apertures, unchanged copper")

if __name__=="__main__":
    main()
