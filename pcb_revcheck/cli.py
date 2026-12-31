"""Command-line entry point."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .dfm import FabReport, check_board, read_rules
from .eda import InputError, read_pcb
from .review import Change, compare, read_expected


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["export-ad"]:
        from .export_ad import main as export_ad

        return export_ad(argv[1:])
    if argv[:1] == ["model-fetch"]:
        from .model_fetch import main as model_main

        return model_main(argv[1:])
    if argv[:1] == ["assembly3d"]:
        from .assembly3d import main as assembly_main

        assembly_main(argv[1:])
        return 0
    if argv[:1] == ["cad"]:
        from .cad_cli import main as cad_main

        return cad_main(argv[1:])
    if argv[:1] == ["placement"]:
        return _placement(argv[1:])
    if argv[:1] == ["dfm"]:
        return _dfm(argv[1:])
    if argv[:1] == ["copper"]:
        return _copper(argv[1:])
    if argv[:1] == ["factory"]:
        from .factory.cli import main as factory_main

        return factory_main(argv[1:])
    if argv[:1] == ["workbench"]:
        from .workbench.cli import main as workbench_main

        return workbench_main(argv[1:])
    if argv[:1] == ["compare"]:
        argv = argv[1:]
    return _compare(argv)


def _compare(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="pcb-revcheck", description="核对两版嘉立创 PCB 的焊盘网络变化",
        epilog="其他命令：export-ad（离线导出 Altium 工程）、dfm（制造检查）、copper（物理铜连通与高速差分/电源网检查）、placement（同网焊盘距离）、cad（CAD 查图）、model-fetch（供应商 STEP）、assembly3d（板级三维装配）、factory（锁定资料建库和规则）、workbench（多工程工厂）",
    )
    parser.add_argument("before", type=Path, help="基线 .eprj3、工程目录或 .epcb2")
    parser.add_argument("after", type=Path, help="新版 .eprj3、工程目录或 .epcb2")
    parser.add_argument("--board", help="两版均使用的 PCB 文件名（可省略 .epcb2）")
    parser.add_argument("--expect", type=Path, help="预期变更 JSON，省略时要求没有变更")
    parser.add_argument("--dfm", action="store_true", help="同时用制造规则检查新版 PCB")
    parser.add_argument("--rules", type=Path, help="与 --dfm 同用，载入制造规则 TOML")
    parser.add_argument("--json", action="store_true", help="输出 JSON 报告")
    args = parser.parse_args(argv)
    if args.rules is not None and not args.dfm:
        parser.error("--rules 必须和 --dfm 同用")

    try:
        before = read_pcb(args.before, args.board)
        after = read_pcb(args.after, args.board)
        expected = read_expected(args.expect) if args.expect is not None else ()
        dfm = check_board(args.after, args.board, read_rules(args.rules)) if args.dfm else None
    except (InputError, OSError, UnicodeError) as exc:
        print(f"无法验收：{exc}", file=sys.stderr)
        return 2

    actual = compare(before, after)
    actual_set, expected_set = set(actual), set(expected)
    unexpected = tuple(item for item in actual if item not in expected_set)
    missing = tuple(item for item in expected if item not in actual_set)
    passed = not (unexpected or missing) and (dfm is None or dfm.ok)

    if args.json:
        report = {
            "ok": passed,
            "before": {"pcb": before.name, "connected_pads": len(before.nets)},
            "after": {"pcb": after.name, "connected_pads": len(after.nets)},
            "changes": [asdict(change) for change in actual],
            "unexpected": [asdict(change) for change in unexpected],
            "missing": [asdict(change) for change in missing],
        }
        if dfm is not None:
            report["dfm"] = dfm.as_json()
        print(json.dumps(report, indent=2))
    else:
        print(f"{before.name} → {after.name}，已接网焊盘 {len(before.nets)} → {len(after.nets)}")
        for change in actual:
            label = "非预期" if change not in expected_set else "预期内"
            print(f"  [{label}] {_describe(change)}")
        for change in missing:
            print(f"  [未发生] {_describe(change)}")
        if dfm is not None:
            _print_dfm(dfm)
        print("验收通过" if passed else "验收未通过")
    return 0 if passed else 1


def _placement(argv: list[str]) -> int:
    from .board import read_geometry
    from .placement import Pair, measure_pairs

    parser = argparse.ArgumentParser(prog="pcb-revcheck placement", description="检查同网焊盘中心距")
    parser.add_argument("pcb", type=Path, help=".eprj3、工程目录或 .epcb2")
    parser.add_argument("--board")
    parser.add_argument("--rules", required=True, type=Path, help="焊盘对与距离上限 JSON 数组")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        raw = json.loads(args.rules.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, list) or any(not isinstance(r, dict) for r in raw):
            raise ValueError("规则必须为对象数组")
        rules = [Pair(**r) for r in raw]
        board = read_geometry(args.pcb, args.board)
        rows = measure_pairs(board, rules)
    except (InputError, OSError, ValueError, TypeError, OverflowError) as exc:
        print(f"无法检查布局距离：{exc}", file=sys.stderr)
        return 2
    ok = all(row["passed"] for row in rows)
    if args.json:
        print(json.dumps(dict(pcb=board.name, passed=ok, pairs=rows), indent=2))
    else:
        for row in rows:
            tag = "通过" if row["passed"] else "超限"
            print(f"[{tag}] {row['source']} ↔ {row['target']}  {row['net']}  "
                  f"{row['distance_mm']:.3f} mm，上限 {row['max_mm']:g} mm")
    return 0 if ok else 1


def _copper(argv: list[str]) -> int:
    from .copper import check_copper, read_copper_rules

    parser = argparse.ArgumentParser(
        prog="pcb-revcheck copper",
        description="离线检查物理铜面连通性、异网间距、高速差分对/源同步总线偏斜与参考地回流、电源网细颈",
    )
    parser.add_argument("pcb", type=Path, help=".eprj3、工程目录或 .epcb2")
    parser.add_argument("--board", help="PCB 文件名（可省略 .epcb2）")
    parser.add_argument("--rules", type=Path, help="铜面与高速/电源网规则 TOML")
    parser.add_argument("--json", action="store_true", help="输出 JSON 报告")
    args = parser.parse_args(argv)
    try:
        report = check_copper(args.pcb, args.board, read_copper_rules(args.rules))
    except (InputError, OSError, UnicodeError) as exc:
        print(f"无法进行铜面检查：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.as_json(), ensure_ascii=False, indent=2))
    else:
        print(f"{report.pcb} 物理铜检查，叠层 {list(report.stack_layers)}，焊盘 {report.pads}，"
              f"线段 {report.segments}，过孔 {report.vias}，铺铜 {report.pours}")
        print(f"  已连通多焊盘网络 {report.connected_nets}，单焊盘网络 {report.single_pad_nets}，"
              f"未连通断点 {len(report.open_links)}")
        for dp in report.diff_pairs:
            tag = "通过" if dp.passed else "告警"
            vs = f"，相对参考 {dp.vs_reference_mm:+.2f} mm" if dp.vs_reference_mm is not None else ""
            term = f"，终端距 {dp.termination_mm:.2f} mm" if dp.termination_mm is not None else ""
            print(f"  [差分 {tag}] {dp.name} ({dp.positive}/{dp.negative})  "
                  f"P={dp.positive_mm:.3f} / N={dp.negative_mm:.3f} mm，对内差 {dp.skew_mm:.3f} mm{vs}，"
                  f"过孔 {dp.vias_positive}/{dp.vias_negative}{term}，"
                  f"相邻地覆盖 {dp.adjacent_ground_coverage*100:.1f}%（跨层 {dp.any_ground_coverage*100:.1f}%），"
                  f"回流地孔距 {dp.return_via_mm:.2f} mm")
        for rl in report.rails:
            tag = "通过" if rl.passed else "告警"
            print(f"  [电源 {tag}] {rl.net}  总长 {rl.total_mm:.2f} mm，"
                  f"最窄 {rl.min_width_mm or 0:.3f} mm，细颈 {rl.narrow_mm:.2f} mm")
        if report.decoupling:
            ok_cnt = sum(1 for d in report.decoupling if d.passed)
            print(f"  [去耦回路] 已核查 {len(report.decoupling)} 个芯片电源脚，通过 {ok_cnt} 个")
        for issue in report.issues:
            other = f" ↔ {issue.other}" if issue.other else ""
            layer = f"，层 {issue.layer}" if issue.layer is not None else ""
            where = f"，({issue.location_mm[0]:.3f}, {issue.location_mm[1]:.3f}) mm" if issue.location_mm else ""
            margin = f"，实测 {issue.measured_mm:.4g}" if issue.measured_mm is not None else ""
            limit = f"，限值 {issue.limit_mm:.4g}" if issue.limit_mm is not None else ""
            print(f"  [{issue.code}] {issue.subject}{other}{layer} {issue.message}{margin}{limit}{where}")
        print(f"铜面与信号检查发现 {len(report.issues)} 项问题" if report.issues else "铜面与信号检查通过")
    return 0 if report.ok else 1


def _dfm(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="pcb-revcheck dfm", description="用制造规则检查单块 PCB")
    parser.add_argument("pcb", type=Path, help=".eprj3、工程目录或 .epcb2")
    parser.add_argument("--board", help="PCB 文件名（可省略 .epcb2）")
    parser.add_argument("--rules", type=Path, help="制造规则 TOML")
    parser.add_argument("--json", action="store_true", help="输出 JSON 报告")
    args = parser.parse_args(argv)
    try:
        report = check_board(args.pcb, args.board, read_rules(args.rules))
    except (InputError, OSError, UnicodeError) as exc:
        print(f"无法进行制造检查：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.as_json(), indent=2))
    else:
        _print_dfm(report)
    return 0 if report.ok else 1


def _print_dfm(report: FabReport) -> None:
    holes = " / ".join(f"{key} {count}" for key, count in report.holes.items())
    print(f"{report.pcb} 制造检查，焊盘 {report.pads}，钻孔 {holes}")
    print(f"  检查 GND 铺铜连接 {report.ground_connections_checked} 处，插件焊脚 {report.dip_pins_checked} 个")
    for ex in report.ground_exceptions_applied:
        print(f"  [GND 直连例外] {ex.ref}.{ex.pad} {ex.net} 层 {ex.layer} / {ex.pour}，{ex.reason}")
    for issue in report.issues:
        other = f" ↔ {issue.other}" if issue.other else ""
        layer = f"，层 {issue.layer}" if issue.layer is not None else ""
        where = f"，({issue.location_mm[0]:.3f}, {issue.location_mm[1]:.3f}) mm" if issue.location_mm else ""
        margin = f"，实测 {issue.measured_mm:.3f} mm，要求 ≥ {issue.limit_mm:g} mm" if issue.limit_mm else ""
        print(f"  [{issue.code}] {issue.subject}{other}{layer} {issue.message}{margin}{where}")
    print(f"制造检查发现 {len(report.issues)} 个错误" if report.issues else "所选制造规则通过")


def _describe(change: Change) -> str:
    before = change.before if change.before is not None else "未分配网络"
    after = change.after if change.after is not None else "未分配网络"
    return f"{change.ref}.{change.pad}  {before} → {after}"
