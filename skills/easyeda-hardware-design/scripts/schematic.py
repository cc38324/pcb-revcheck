"""Build an editable, block-organized EasyEDA project and verify its schematic."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from _shared import easyedatool, read_json, write_json
from netlist import bind, design_data, intended, load, differences
from titleblock import locate_index, stamp_generated

LAYOUT = re.compile(r"原理图\s+(\d+)\s+页：出图框\s+(\d+)，压标题栏\s+(\d+)，重叠\s+(\d+)")


def _run(tool, args, log: Path, env, *, allow_one=False):
    result = subprocess.run([str(tool), *map(str, args)], capture_output=True, env=env, encoding="utf-8",
                            errors="replace", check=False)
    log.write_text(result.stdout + result.stderr, encoding="utf-8", newline="\n")
    if result.returncode != 0 and not (allow_one and result.returncode == 1):
        raise RuntimeError(f"EasyEdaTool {args[0]} 退出 {result.returncode}，详见 {log}")
    return result


def build(design: Path, output: Path, *, reference=None, footprints=(), tool=None, library=None, pdf=False):
    output = output.absolute()
    if output.exists() or output.is_symlink():
        raise ValueError(f"只写新工程目录，{output} 已存在")
    exe = easyedatool(tool)
    design = design.resolve()
    spec = design_data(design)
    interfaces = None
    if reference is not None:
        spec, interfaces = bind(spec, load(reference))
    if footprints:
        defined = {f["name"]: f for f in spec.get("footprints", [])}
        needed = {p.get("fp") for p in spec["parts"]}
        added = set()
        for path in footprints:
            new = read_json(path)
            name = new["name"]
            if name in added or name not in needed:
                raise ValueError(f"重复或未被器件引用的封装 {name}")
            defined[name] = new
            added.add(name)
        spec["footprints"] = list(defined.values())
    expected = intended(spec)
    if not expected.connected():
        raise ValueError("设计没有已确认的连线")
    env = dict(os.environ)
    if library is not None:
        if not library.is_dir():
            raise ValueError(f"元件库目录不存在：{library}")
        env["EASYEDATOOL_LIB"] = str(library.resolve())
    if any(part.get("lcsc") for part in spec["parts"]) and library is None:
        raise ValueError("设计含 lcsc，请显式用 --library 指定此工程的草稿元件库")
    output.mkdir(parents=True)
    reports = output / "schematic-review"
    reports.mkdir()
    if reference is not None or footprints:
        design = reports / "design.bound.json"
        write_json(design, spec)
    if interfaces is not None:
        write_json(reports / "blocks.json", interfaces)
    write_json(reports / "expected-netlist.json", expected.to_dict())

    built = _run(exe, ["gen", design, "--out", output, "--layout", "pages", "--no-pour", "--no-drc"],
                 reports / "build.log", env)
    index = locate_index(output)
    pages, stamped = stamp_generated(index)
    found = LAYOUT.search(built.stdout)
    layout = dict(zip(("pages", "outside_frame", "over_title", "overlaps"), map(int, found.groups()))) if found else None
    layout_ok = bool(layout and layout["pages"] == pages and not any(v for k, v in layout.items() if k != "pages"))
    actual = reports / "exported-netlist.csv"
    _run(exe, ["netlist", index, "--format", "csv", "--out", actual], reports / "netlist.log", env)
    comparison = differences(expected, load(actual))
    erc = _run(exe, ["erc", index, "--json", reports / "erc.json"], reports / "erc.log", env, allow_one=True)
    if pdf:
        _run(exe, ["pdf", index, "--out", output / "schematic.pdf"], reports / "pdf.log", env)
    outcome = {
        "ok": comparison["ok"] and erc.returncode == 0 and layout_ok,
        "project": index.name, "pages": pages, "title_blocks_updated": stamped,
        "layout": layout, "erc_exit_code": erc.returncode, "netlist": comparison,
        "pcb_status": "只生成未布线 PCB 占位，不是投产板",
    }
    write_json(reports / "result.json", outcome)
    return outcome


def main(argv=None):
    parser = argparse.ArgumentParser(description="按功能块生成可编辑原理图、填写比赛图签并逐脚比对")
    parser.add_argument("design", type=Path, help="已确认的 EasyEdaTool TOML / JSON 设计")
    parser.add_argument("--reference", type=Path, help="用精确同位号的网表填入设计；PDF/位图先转成 reviewed-pin-net/v1")
    parser.add_argument("--footprint", type=Path, action="append", default=[],
                        help="加入或替换 land_pattern.py build 生成的指定封装，可重复")
    parser.add_argument("--out", type=Path, required=True, help="新的工程目录")
    parser.add_argument("--tool", help="EasyEdaTool 可执行文件")
    parser.add_argument("--library", type=Path, help="显式选择草稿元件库")
    parser.add_argument("--pdf", action="store_true", help="同时导出 PDF 以复核图签")
    args = parser.parse_args(argv)
    try:
        result = build(args.design, args.out, reference=args.reference, footprints=args.footprint, tool=args.tool,
                       library=args.library, pdf=args.pdf)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, IndexError) as exc:
        print(f"原理图生成未通过：{exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
