"""Command-line interface for the CAD plugins."""

import argparse
import json
import sys
from pathlib import Path

from .cad import DEFAULT_JOIN_MM, drawing_summary, map_layers, read_drawing, select_geometry, write_svg
from .cad_ezdxf import UNIT_MM
from .cad_import import import_geometry
from .eda import InputError


def _cad_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("drawing", type=Path, help="机械图 .dxf 或 .dwg")
    parser.add_argument("--units", choices=tuple(UNIT_MM), help="覆盖 CAD 文件的单位")
    parser.add_argument("--dwg-converter", help="LibreDWG 的 dwg2dxf 可执行文件路径")
    parser.add_argument("--outline-layer", action="append", help="板边图层，可重复")
    parser.add_argument("--pth-layer", action="append", help="金属化安装孔图层，可重复")
    parser.add_argument("--npth-layer", action="append", help="非金属化安装孔图层，可重复")
    parser.add_argument("--explicit-layers", action="store_true", help="只使用显式指定的图层")
    parser.add_argument("--join-mm", type=float, default=DEFAULT_JOIN_MM,
                        help="板框接点公差，单位 mm（默认 0.01）")
    parser.add_argument("--rotate-deg", type=float, default=0,
                        help="绕 CAD 原点逆时针旋转，单位度")
    parser.add_argument("--offset-mm", type=float, metavar=("X", "Y"), nargs=2, default=(0, 0),
                        help="旋转后在 PCB 坐标系平移，单位 mm")
    parser.add_argument("--json", action="store_true", help="输出 JSON 报告")


def main(argv: list[str], *, in_place_only=False) -> int:
    parser = argparse.ArgumentParser(prog="pcb-revcheck cad", description="查阅 DXF / DWG 或给 PCB 导入机械几何")
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="查看图层、板框、安装孔及 SVG 预览")
    _cad_arguments(inspect)
    inspect.add_argument("--svg", type=Path, help="写一张新的 SVG 预览")
    inspect.add_argument("--show-all", action="store_true", help="SVG 同时显示未指定的图层")
    insert = sub.add_parser("import", help="导入板边和安装孔")
    _cad_arguments(insert)
    insert.add_argument("pcb", type=Path, help="输入 .eprj3、工程目录或 .epcb2")
    mode=insert.add_mutually_exclusive_group(required=not in_place_only)
    mode.add_argument("--in-place",action="store_true",help="在原工程 Git 主分支修改")
    if not in_place_only:
        mode.add_argument("--output","-o",type=Path,help="新工程目录或新 .epcb2 文件")
    insert.add_argument("--board", help="PCB 文件名（可省略 .epcb2）")
    insert.add_argument("--main",help="主分支识别有歧义时明确指定")
    insert.add_argument("--replace-outline", action="store_true", help="替换已有板框")
    insert.add_argument("--pth-annular-mm", type=float, default=0.3, help="新金属化孔的单边铜焊环（默认 0.3 mm）")
    args = parser.parse_args(argv)
    try:
        drawing = read_drawing(args.drawing, args.units, args.dwg_converter)
        drawing = drawing.transformed(args.rotate_deg, args.offset_mm)
        mapped = map_layers(
            drawing, {"OUTLINE": args.outline_layer, "PTH": args.pth_layer, "NPTH": args.npth_layer},
            explicit=args.explicit_layers,
        )
        report = drawing_summary(drawing, mapped)
        if args.command == "import":
            geometry = select_geometry(drawing, mapped, args.join_mm)
            outcome = import_geometry(
                geometry,args.pcb,getattr(args,"output",None),board=args.board,replace_outline=args.replace_outline,
                pth_annular_mm=args.pth_annular_mm,in_place=in_place_only or args.in_place,main=args.main,
            )
            data = outcome.as_json()
            data["unmapped_circles"] = report["unmapped_circles"]
            if args.json:
                print(json.dumps(data, indent=2))
            else:
                _print_import(data)
            return 0
        try:
            geometry = select_geometry(drawing, mapped, args.join_mm)
        except InputError as exc:
            report.update(ok=False, error=str(exc))
        else:
            report.update(ok=True, **geometry.summary())
        if args.svg:
            write_svg(args.svg, drawing, mapped, show_all=args.show_all)
            report["svg"] = str(args.svg)
    except (ValueError, OSError, OverflowError) as exc:
        action = "导入图纸" if args.command == "import" else "查阅图纸"
        print(f"无法{action}：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_inspect(report)
    return 0 if report["ok"] else 1


def _print_import(report: dict) -> None:
    print(f"已写入 {report['eprj3'] or report['pcb']}")
    print(f"  板边闭环 {report['outline_rings_written']} 个，PTH {report['pth_written']} 个，"
          f"NPTH {report['npth_written']} 个，复用安装孔 {len(report['holes_reused'])} 个")
    if count := report["unmapped_circles"]:
        print(f"未指定用途的圆 {count} 个，未导入")
    if count := report["pour_caches_cleared"]:
        print(f"已清除 {count} 条旧铺铜填充缓存，保留铺铜定义，请在 EDA 中重新覆铜")


def _print_inspect(report: dict) -> None:
    print(f"{report['drawing']} · {report['reader']} · {report['units']}（每单位 {report['mm_per_unit']:g} mm）")
    for layer in report["layers"]:
        role = f" [{layer['role']}]" if layer["role"] else ""
        counts = "，".join(f"{kind} {n}" for kind, n in layer["entities"].items()) or "空"
        print(f"  {layer['name']}{role}  {counts}")
    if report.get("bounds_mm"):
        x0, y0, x1, y1 = report["bounds_mm"]
        print(f"板框 {x1 - x0:.3f} × {y1 - y0:.3f} mm，闭环 {report['outline_rings']} 个")
    if report.get("outline_rings") == 0:
        print("未选择板边图层")
    for hole in report.get("holes", []):
        x, y = hole["center_mm"]
        print(f"  {hole['kind']}  ⌀{hole['diameter_mm']:.3f} mm  ({x:.3f}, {y:.3f})  [{hole['handle']}]")
    if count := report["unmapped_circles"]:
        print(f"未指定用途的圆 {count} 个，不会导入")
    if count := len(report["unsupported"]):
        print(f"无法预览或不支持导入的图元 {count} 个，详见 --json")
    if "error" in report:
        print(f"机械几何不通过：{report['error']}")
    if "svg" in report:
        print(f"预览 {report['svg']}")
