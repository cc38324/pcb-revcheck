"""Command-line entry point."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .eda import InputError, read_pcb
from .review import Change, compare, read_expected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pcb-revcheck", description="核对两版嘉立创 PCB 的焊盘网络变化")
    parser.add_argument("before", type=Path, help="基线 .eprj3、工程目录或 .epcb2")
    parser.add_argument("after", type=Path, help="新版 .eprj3、工程目录或 .epcb2")
    parser.add_argument("--board", help="两版均使用的 PCB 文件名（可省略 .epcb2）")
    parser.add_argument("--expect", type=Path, help="预期变更 JSON，省略时要求没有变更")
    parser.add_argument("--json", action="store_true", help="输出 JSON 报告")
    args = parser.parse_args(argv)

    try:
        before = read_pcb(args.before, args.board)
        after = read_pcb(args.after, args.board)
        expected = read_expected(args.expect) if args.expect is not None else ()
    except (InputError, OSError, UnicodeError) as exc:
        print(f"无法验收：{exc}", file=sys.stderr)
        return 2

    actual = compare(before, after)
    actual_set, expected_set = set(actual), set(expected)
    unexpected = tuple(item for item in actual if item not in expected_set)
    missing = tuple(item for item in expected if item not in actual_set)
    passed = not (unexpected or missing)

    if args.json:
        print(json.dumps({
            "ok": passed,
            "before": {"pcb": before.name, "connected_pads": len(before.nets)},
            "after": {"pcb": after.name, "connected_pads": len(after.nets)},
            "changes": [asdict(change) for change in actual],
            "unexpected": [asdict(change) for change in unexpected],
            "missing": [asdict(change) for change in missing],
        }, indent=2))
    else:
        print(f"{before.name} → {after.name}，已接网焊盘 {len(before.nets)} → {len(after.nets)}")
        for change in actual:
            label = "非预期" if change not in expected_set else "预期内"
            print(f"  [{label}] {_describe(change)}")
        for change in missing:
            print(f"  [未发生] {_describe(change)}")
        print("验收通过" if passed else "验收未通过")
    return 0 if passed else 1


def _describe(change: Change) -> str:
    before = change.before if change.before is not None else "未分配网络"
    after = change.after if change.after is not None else "未分配网络"
    return f"{change.ref}.{change.pad}  {before} → {after}"
