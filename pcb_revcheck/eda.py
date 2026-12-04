"""Read the active records of an EasyEDA Pro folder project."""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

Pad = tuple[str, str]
_DECODER = json.JSONDecoder()
_DOCUMENTS = {"PCB", "FOOTPRINT", "DEVICE"}
_COMPOUND_IDS = {"PAD_NET", "RULE", "RULE_SELECTOR", "LAYER", "POURED", "NET"}


class InputError(ValueError):
    """The inputs could not be used without guessing."""


@dataclass(frozen=True, slots=True)
class Pcb:
    name: str
    nets: dict[Pad, str]


@dataclass(frozen=True, slots=True)
class Record:
    kind: str
    id: str
    line: int
    ticket: int
    client: str
    body: dict[str, Any] | None


@dataclass(slots=True)
class Document:
    kind: str
    uuid: str
    records: dict[str, Record] = field(default_factory=dict)
    header_lines: list[int] = field(default_factory=list)
    end_line: int = 0  # 0-based insertion index: before the next DOCHEAD or at EOF.
    max_ticket: int = 0

    def active(self, kind: str | None = None) -> Iterator[Record]:
        return (row for row in self.records.values()
                if row.body is not None and (kind is None or row.kind == kind))

    @property
    def deleted(self) -> bool:
        return any(row.body.get("isDelete") for row in self.active("DELETE_DOC"))


def read_pcb(source: Path, board: str | None = None) -> Pcb:
    """Read pad-to-net assignments without requiring the footprint geometry."""
    path, _ = locate_pcb(source, board)
    return read_pcb_text(path.read_text(encoding="utf-8-sig"),path)


def read_pcb_text(text: str, path: Path) -> Pcb:
    """Read logical pin bindings from disk text or a Git blob without a checkout."""
    pcb, _ = read_documents(text, path)
    refs = component_attributes(pcb, path, "Designator")
    if len(set(refs.values())) != len(refs):
        raise InputError(f"{path} 有重复位号，无法可靠匹配两版元件")

    nets: dict[Pad, str] = {}
    for row, part, number, _, net in pad_nets(pcb, path):
        if not net:
            continue
        if part not in refs or not number:
            raise bad_record(path, row.line, "有网络的焊盘找不到对应的位号或焊盘号")
        pin = refs[part], number
        if nets.setdefault(pin, net) != net:
            raise bad_record(path, row.line, f"{pin[0]} 的焊盘 {pin[1]} 绑定多个不同网络")
    return Pcb(path.stem, nets)


def component_attributes(pcb: Document, path: Path, key: str) -> dict[str, str]:
    parts = {row.id for row in pcb.active("COMPONENT")}
    out: dict[str, str] = {}
    for row in pcb.active("ATTR"):
        part = row.body.get("parentId")
        if row.body.get("key") != key or not isinstance(part, str) or part not in parts:
            continue
        value = row.body.get("value")
        if key != "Designator" and value in (None, ""):
            continue
        if not isinstance(value, str) or not value.strip():
            raise bad_record(path, row.line, f"{key} 缺少有效值")
        if out.setdefault(part, value) != value:
            raise bad_record(path, row.line, f"元件 {part} 存在冲突的 {key}")
    return out


def pad_nets(pcb: Document, path: Path) -> Iterator[tuple[Record, str, str, str | None, str | None]]:
    for row in pcb.active("PAD_NET"):
        ids = compound_id(row.id)
        element = None
        if ids and len(ids) in (3, 4) and ids[0] == "PAD_NET":
            part, number = ids[1:3]
            element = ids[3] if len(ids) == 4 else None
        else:
            part, number = row.id, row.body.get("padNum")
        if (not isinstance(part, str) or not part or not isinstance(number, str)
                or (element is not None and not isinstance(element, str))):
            raise bad_record(path, row.line, "不支持的 PAD_NET 编号")
        net = row.body.get("padNet")
        if "padNet" not in row.body or (net is not None and not isinstance(net, str)):
            raise bad_record(path, row.line, "padNet 必须为网络名或 null")
        part_row = pcb.records.get(part)
        if part_row is not None and (part_row.kind != "COMPONENT" or part_row.body is None):
            continue
        yield row, part, number, element, net


def structured_index(root: Path) -> Path:
    """Official editor: the folder name and its .eprj3 basename must agree."""
    name = root.resolve().name
    return root / "hardware" / name / f"{name}.eprj3"


def locate_index(folder: Path) -> Path:
    indexes = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".eprj3"]
    nested = structured_index(folder)
    if nested.is_file():
        indexes.append(nested)
    if len(indexes) != 1:
        raise InputError(f"{folder} 内须有一个 .eprj3 索引，或直接指定索引路径")
    return indexes[0]


def locate_pcb(source: Path, board: str | None = None) -> tuple[Path, Path | None]:
    """Find the PCB and, for a folder project, its index."""
    if source.is_dir():
        source = locate_index(source)

    if not source.is_file():
        raise InputError(f"找不到输入文件 {source}")
    if source.suffix.lower() == ".epcb2":
        if board is not None:
            raise InputError("直接指定 .epcb2 时不使用 --board")
        return source, None
    if source.suffix.lower() != ".eprj3":
        raise InputError(f"{source} 不是 .eprj3 或 .epcb2 文件")

    read_index(source)
    pcb_dir = source.parent / "pcb"
    if not pcb_dir.is_dir():
        raise InputError(f"{source} 旁没有 pcb 目录")
    candidates = sorted(p for p in pcb_dir.iterdir() if p.is_file() and p.suffix.lower() == ".epcb2")
    if not candidates:
        raise InputError(f"{pcb_dir} 没有 .epcb2 文件")
    if board is not None:
        for path in candidates:
            if board in {path.stem, path.name}:
                return path, source
        raise InputError(f"{source} 找不到 PCB {board}，可选 {', '.join(p.stem for p in candidates)}")
    if len(candidates) != 1:
        raise InputError(f"{source} 有多块 PCB，请使用 --board 选择其中一块")
    return candidates[0], source


def read_index(path: Path) -> dict[str, Any]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{path} 不是有效的 .eprj3 JSON 索引") from exc
    if not isinstance(manifest, dict):
        raise InputError(f"{path} 的 .eprj3 索引必须是 JSON 对象")
    return manifest


def compound_id(key: str) -> list | None:
    if key.lstrip().startswith("["):
        try:
            value = json.loads(key)
        except json.JSONDecodeError:
            return None
        if isinstance(value, list):
            return value
    return None


def read_documents(text: str, path: Path) -> tuple[Document, dict[tuple[str, str], Document]]:
    """Merge journal segments by document and normalized ID, not by primitive type."""
    documents: dict[tuple[str, str], Document] = {}
    document: Document | None = None
    client = ""
    lines = text.split("\n")
    last_content = next((i for i in range(len(lines), 0, -1) if lines[i - 1].strip()), 0)
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        try:
            header, end = _DECODER.raw_decode(line)
            payload = line[end:].lstrip()
            if not isinstance(header, dict) or not payload.startswith("||"):
                raise ValueError("缺少记录头或分隔符")
            kind = header.get("type")
            if not isinstance(kind, str) or not kind:
                raise ValueError("缺少记录类型")
            if kind != "DOCHEAD" and document is None:
                continue
            raw = payload[2:].strip()
            if raw.endswith("|"):
                raw = raw[:-1]
            elif raw not in ('', '""') and number != last_content:
                raise ValueError("记录缺少行尾符")
            body = json.loads(raw) if raw else None
            if body == "":
                body = None
            if body is not None and not isinstance(body, dict):
                raise ValueError("记录内容不是对象或删除标记")
            if kind == "DOCHEAD":
                if document is not None:
                    document.end_line = number - 1
                if body is None or not isinstance(body.get("docType"), str):
                    raise ValueError("文档头缺少 docType")
                category = body["docType"]
                document = None
                if category in _DOCUMENTS:
                    uuid, client = body.get("uuid"), body.get("client", "")
                    if not isinstance(uuid, str) or not uuid or not isinstance(client, str):
                        raise ValueError(f"{category} 文档头缺少有效的 uuid 或 client")
                    key = category, uuid
                    if key not in documents:
                        documents[key] = Document(*key)
                    document = documents[key]
                    document.header_lines.append(number - 1)
                    ticket = header.get("ticket", 0)  # Native V3 heads may omit it.
                    if type(ticket) is not int or ticket < 0:
                        raise ValueError("文档头的 ticket 无效")
                    document.max_ticket = max(document.max_ticket, ticket)
                continue
            key = header.get("id", "DELETE_DOC" if kind == "DELETE_DOC" else None)
            ticket = header.get("ticket")
            if not isinstance(key, str) or not key or type(ticket) is not int or ticket < 0:
                raise ValueError("记录缺少有效的 id 或 ticket")
            ids = compound_id(key)
            if ids is not None:
                key = json.dumps(ids, ensure_ascii=True, separators=(",", ":"))
            elif kind in _COMPOUND_IDS and key.startswith("["):
                raise ValueError(f"不支持的 {kind} 编号")
            row = Record(kind, key, number, ticket, client, body)
            document.max_ticket = max(document.max_ticket, ticket)
            previous = document.records.get(key)
            if previous is None or (row.ticket, row.client) > (previous.ticket, previous.client):
                document.records[key] = row
            elif (row.ticket, row.client) == (previous.ticket, previous.client):
                if (row.kind, row.body) != (previous.kind, previous.body):
                    raise ValueError("相同 ticket 与 client 的记录内容冲突")
        except ValueError as exc:
            raise bad_record(path, number, str(exc)) from exc
    if document is not None:
        document.end_line = len(lines) - int(lines[-1] == "")
    pcbs = [doc for doc in documents.values() if doc.kind == "PCB"]
    if not pcbs:
        raise InputError(f"{path} 未找到 PCB 文档头")
    if len(pcbs) != 1:
        raise InputError(f"{path} 单个 .epcb2 内有多个 PCB 文档")
    if pcbs[0].deleted:
        raise InputError(f"{path} 的 PCB 文档已被删除")
    return pcbs[0], documents


def bad_record(path: Path, line: int, detail: str) -> InputError:
    return InputError(f"{path} 第 {line} 行：{detail}")
