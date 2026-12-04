"""Read the active pad-to-net assignments from a folder project."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

Pad = tuple[str, str]
_DECODER = json.JSONDecoder()
_KINDS = {"COMPONENT", "ATTR", "PAD_NET", "DELETE_DOC"}


class InputError(ValueError):
    """The inputs could not be compared without guessing."""


@dataclass(frozen=True, slots=True)
class Pcb:
    name: str
    nets: dict[Pad, str]


@dataclass(frozen=True, slots=True)
class _Record:
    line: int
    ticket: int
    client: str
    body: dict[str, Any] | None


def read_pcb(source: Path, board: str | None = None) -> Pcb:
    """Read a project directory, an .eprj3 index, or a standalone .epcb2."""
    path = _pcb_path(source, board)
    rows = _active_records(path)
    parts: dict[str, bool] = {
        key: row.body is not None
        for (kind, key), row in rows.items()
        if kind == "COMPONENT"
    }
    refs: dict[str, str] = {}
    for (kind, _), row in rows.items():
        if kind != "ATTR" or row.body is None or row.body.get("key") != "Designator":
            continue
        part_id = row.body.get("parentId")
        if not isinstance(part_id, str) or not parts.get(part_id):
            continue
        ref = row.body.get("value")
        if not isinstance(ref, str) or not ref.strip():
            raise _bad(path, row.line, "Designator 缺少有效位号")
        if refs.setdefault(part_id, ref) != ref:
            raise _bad(path, row.line, f"元件 {part_id} 存在冲突的位号")

    if len(set(refs.values())) != len(refs):
        raise InputError(f"{path} 有重复位号，无法可靠匹配两版元件")

    nets: dict[Pad, str] = {}
    for (kind, key), row in rows.items():
        if kind != "PAD_NET" or row.body is None:
            continue
        # V3 folder projects store a JSON tuple inside the header's string ID.
        try:
            ids = json.loads(key)
        except json.JSONDecodeError as exc:
            raise _bad(path, row.line, "不支持的 PAD_NET 编号") from exc
        if (
            not isinstance(ids, list) or len(ids) != 4 or ids[0] != "PAD_NET"
            or not all(isinstance(value, str) for value in ids)
        ):
            raise _bad(path, row.line, "不支持的 PAD_NET 编号")
        _, part_id, number, _ = ids
        net = row.body.get("padNet")
        if "padNet" not in row.body or (net is not None and not isinstance(net, str)):
            raise _bad(path, row.line, "padNet 必须为网络名或 null")
        if not net:
            continue
        if part_id in parts and not parts[part_id]:
            continue
        if part_id not in refs or not number:
            raise _bad(path, row.line, "有网络的焊盘找不到对应的位号或焊盘号")
        pin = (refs[part_id], number)
        if nets.setdefault(pin, net) != net:
            raise _bad(path, row.line, f"{pin[0]} 的焊盘 {pin[1]} 绑定多个不同网络")
    return Pcb(path.stem, nets)


def _pcb_path(source: Path, board: str | None) -> Path:
    if source.is_dir():
        indexes = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() == ".eprj3")
        if len(indexes) != 1:
            raise InputError(f"{source} 内须有一个 .eprj3 索引，或直接指定索引路径")
        source = indexes[0]

    if not source.is_file():
        raise InputError(f"找不到输入文件 {source}")
    if source.suffix.lower() == ".epcb2":
        if board is not None:
            raise InputError("直接指定 .epcb2 时不使用 --board")
        return source
    if source.suffix.lower() != ".eprj3":
        raise InputError(f"{source} 不是 .eprj3 或 .epcb2 文件")

    try:
        manifest = json.loads(source.read_text(encoding="utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{source} 不是有效的 .eprj3 JSON 索引") from exc
    if not isinstance(manifest, dict):
        raise InputError(f"{source} 的 .eprj3 索引必须是 JSON 对象")

    pcb_dir = source.parent / "pcb"
    if not pcb_dir.is_dir():
        raise InputError(f"{source} 旁没有 pcb 目录")
    candidates = sorted(p for p in pcb_dir.iterdir() if p.is_file() and p.suffix.lower() == ".epcb2")
    if not candidates:
        raise InputError(f"{pcb_dir} 没有 .epcb2 文件")
    if board is not None:
        for path in candidates:
            if board in {path.stem, path.name}:
                return path
        raise InputError(f"{source} 找不到 PCB {board}，可选 {', '.join(p.stem for p in candidates)}")
    if len(candidates) != 1:
        raise InputError(f"{source} 有多块 PCB，请使用 --board 选择其中一块")
    return candidates[0]


def _active_records(path: Path) -> dict[tuple[str, str], _Record]:
    active: dict[tuple[str, str], _Record] = {}
    uuid: str | None = None
    in_pcb = False
    client = ""
    with path.open(encoding="utf-8-sig") as stream:
        for number, text in enumerate(stream, 1):
            text = text.strip()
            if not text:
                continue
            try:
                header, end = _DECODER.raw_decode(text)
                payload = text[end:].lstrip()
                if not isinstance(header, dict) or not payload.startswith("||"):
                    raise ValueError("缺少记录头或分隔符")
                kind = header.get("type")
                if not isinstance(kind, str) or not kind:
                    raise ValueError("缺少记录类型")
                if kind != "DOCHEAD" and not (in_pcb and kind in _KINDS):
                    continue
                raw = payload[2:].strip()
                if raw.endswith("|"):
                    raw = raw[:-1]
                elif raw != '""':
                    raise ValueError("记录缺少行尾符")
                body = json.loads(raw)
                if kind == "DOCHEAD":
                    if not isinstance(body, dict):
                        raise ValueError("文档头不是对象")
                    in_pcb = body.get("docType") == "PCB"
                    if in_pcb:
                        doc_id = body.get("uuid")
                        client = body.get("client", "")
                        if not isinstance(doc_id, str) or not doc_id or not isinstance(client, str):
                            raise ValueError("PCB 文档头缺少有效的 uuid 或 client")
                        if uuid is not None and uuid != doc_id:
                            raise ValueError("单个 .epcb2 内有多个 PCB 文档")
                        uuid = doc_id
                    continue
                key = header.get("id", "" if kind == "DELETE_DOC" else None)
                ticket = header.get("ticket")
                if (
                    not isinstance(key, str) or (not key and kind != "DELETE_DOC")
                    or type(ticket) is not int or ticket < 0
                ):
                    raise ValueError("记录缺少有效的 id 或 ticket")
                if kind == "PAD_NET":
                    # JSON escaping is not part of the persistent ID.
                    key = json.dumps(json.loads(key), ensure_ascii=True, separators=(",", ":"))
                if body == "":
                    body = None
                if body is not None and not isinstance(body, dict):
                    raise ValueError("记录内容不是对象或删除标记")
                row = _Record(number, ticket, client, body)
                previous = active.get((kind, key))
                if previous is None or row.ticket > previous.ticket:
                    active[(kind, key)] = row
                elif row.ticket == previous.ticket:
                    if row.client < previous.client:
                        active[(kind, key)] = row
                    elif row.client == previous.client and row.body != previous.body:
                        raise ValueError("相同 ticket 与 client 的记录内容冲突")
            except ValueError as exc:
                raise _bad(path, number, str(exc)) from exc
    if uuid is None:
        raise InputError(f"{path} 未找到 PCB 文档头")
    if any(row.body and row.body.get("isDelete") for (kind, _), row in active.items() if kind == "DELETE_DOC"):
        raise InputError(f"{path} 的 PCB 文档已被删除")
    return active


def _bad(path: Path, line: int, detail: str) -> InputError:
    return InputError(f"{path} 第 {line} 行：{detail}")
