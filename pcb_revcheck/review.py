"""Compare logical pad assignments against an exact change list."""

import json
from dataclasses import dataclass
from pathlib import Path

from .eda import InputError, Pad, Pcb


@dataclass(frozen=True, slots=True)
class Change:
    ref: str
    pad: str
    before: str | None
    after: str | None


def compare(before: Pcb, after: Pcb) -> tuple[Change, ...]:
    return tuple(
        Change(ref, pad, before.nets.get((ref, pad)), after.nets.get((ref, pad)))
        for ref, pad in sorted(before.nets.keys() | after.nets.keys())
        if before.nets.get((ref, pad)) != after.nets.get((ref, pad))
    )


def read_expected(path: Path) -> tuple[Change, ...]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{path} 不是有效的预期变更 JSON") from exc
    if not isinstance(raw, list):
        raise InputError(f"{path} 的预期变更必须是数组")
    seen: set[Pad] = set()
    changes = []
    for i, row in enumerate(raw, 1):
        if not isinstance(row, dict) or set(row) != {"ref", "pad", "before", "after"}:
            raise InputError(f"{path} 第 {i} 项需包含 ref、pad、before、after")
        ref, pad, before, after = (row[name] for name in ("ref", "pad", "before", "after"))
        if not all(isinstance(value, str) and value.strip() for value in (ref, pad)):
            raise InputError(f"{path} 第 {i} 项的 ref 和 pad 必须为非空文字")
        if not all(value is None or (isinstance(value, str) and value) for value in (before, after)):
            raise InputError(f"{path} 第 {i} 项的 before 和 after 必须为网络名或 null")
        if before == after or (ref, pad) in seen:
            raise InputError(f"{path} 第 {i} 项没有实质变化，或重复指定同一焊盘")
        seen.add((ref, pad))
        changes.append(Change(ref, pad, before, after))
    return tuple(sorted(changes, key=lambda change: (change.ref, change.pad)))
