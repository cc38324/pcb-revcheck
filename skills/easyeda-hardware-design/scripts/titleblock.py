"""Put the contest identification inside each editable EasyEDA A4/A3 title block."""

import argparse
import copy
import hashlib
import json
import math
import shutil
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from _shared import read_json, require_text, write_json

CONTEST = ("嘉立创AI驱动硬件开发", "工具生态热身赛。参赛人 陈晶")
FRAME_NAMES = {"Drawing-Symbol_A4", "Drawing-Symbol_A3"}
DECODER = json.JSONDecoder()


@dataclass
class Document:
    kind: str
    uuid: str
    head: list = field(default_factory=list)
    active: dict = field(default_factory=dict)
    history: list = field(default_factory=list)
    end: int = 0
    ticket: int = 0

    def rows(self, kind):
        return [(key, value) for key, (_, k, value) in self.active.items()
                if k == kind and isinstance(value, dict)]


def _decode(line):
    head, n = DECODER.raw_decode(line.strip())
    payload = line.strip()[n:].lstrip()
    if not isinstance(head, dict) or not payload.startswith("||"):
        raise ValueError("原理图记录缺少头或 ||")
    payload = payload[2:].removesuffix("|")
    return head, json.loads(payload) if payload else None


def _line(header, payload):
    return json.dumps(header, ensure_ascii=False, separators=(",", ":")) + "||" + json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ) + "|"


def _documents(lines):
    active = {}
    doc = None
    client = ""
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        head, data = _decode(line)
        kind = head["type"]
        if kind == "DOCHEAD":
            if doc is not None:
                doc.end = i
            kind, uuid = data["docType"], data["uuid"]
            client = data.get("client", "")
            key = kind, uuid
            if key not in active:
                active[key] = Document(*key)
            doc = active[key]
            doc.head.append((i, head, data))
        elif doc is not None and "id" in head:
            ident = head["id"]
            ticket = head.get("ticket", 0)
            rank = ticket, client
            row = rank, kind, data
            if ident not in doc.active or rank > doc.active[ident][0]:
                doc.active[ident] = row
            elif rank == doc.active[ident][0] and row != doc.active[ident]:
                raise ValueError(f"图元 {ident} 的日志版本冲突")
            if kind == "TABLE" and isinstance(data, dict):
                doc.history.append((ident, data))
        if doc is not None:
            doc.ticket = max(doc.ticket, head.get("ticket", 0))
    if doc is not None:
        doc.end = len(lines)
    return active


def _fits(text, width, size):
    advance = sum(1.05 if unicodedata.east_asian_width(ch) in "WFA" and not ch.isascii() else 0.7 for ch in text)
    font = min(size, math.floor((width - 16) / max(advance, 1)))
    if font < 10:
        raise ValueError(f"图签项目名称太长，无法清楚排进原生单元格：{text}")
    return font


def _text(x, y, size, value, z):
    return {"groupId": "", "locked": False, "zIndex": z, "x": x, "y": y, "rotation": 0,
            "value": value, "color": None, "fillColor": None, "fontFamily": None, "fontSize": size,
            "strikeout": None, "underline": None, "italic": None, "fontWeight": None, "align": "CENTER_MIDDLE"}


def _find_page_edit(text, project, min_version=0):
    lines = text.splitlines()
    docs = _documents(lines)
    pages = [d for d in docs.values() if d.kind == "SCH_PAGE"]
    if len(pages) != 1:
        raise ValueError("每个 .esch2 应有恰好一个 SCH_PAGE 文档")
    page = pages[0]
    frames = [d for d in docs.values() if d.kind == "SYMBOL" and any(
        meta.get("title") in FRAME_NAMES for _, meta in d.rows("META")
    )]
    if len(frames) != 1:
        raise ValueError("只支持 EasyEdaTool 生成的原生 A4/A3 图框，未找到唯一的图框符号")
    frame = frames[0]
    owners = {value["parentId"] for _, value in page.rows("ATTR")
              if value.get("key") == "Symbol" and value.get("value") == frame.uuid}
    placements = [v for k, v in page.rows("COMPONENT") if k in owners]
    if len(placements) != 1 or any(placements[0].get(k, 0) != 0 for k in ("x", "y", "rotation", "isMirror")):
        raise ValueError("未找到在原点且未旋转的图框实例")
    tables = frame.rows("TABLE")
    if len(tables) != 1:
        raise ValueError("图框必须有唯一的标题栏表格")
    table_id, table = tables[0]
    # Locate the two cells by their original formulas, including on a previously stamped copy.
    targets = {}
    for key, previous in reversed(frame.history):
        if key != table_id:
            continue
        for cell in previous["tableCell"]:
            if cell.get("value") in ("={Company}", "={@Project Name}"):
                targets.setdefault(cell["value"], cell["id"])
    if len(targets) != 2 or table.get("rotation", 0):
        raise ValueError("图框不是已知的右下角标题栏表格")
    edited_table = copy.deepcopy(table)
    cells = {c["id"]: c for c in edited_table["tableCell"]}
    height, width = table["rowSizes"], table["colSizes"]
    start_y = -table["startY"] if table.get("yAxisDirection") == "up" else table["startY"]
    if start_y >= 0:
        raise ValueError("标题栏不在预期的页面下方，未写入")
    edits = []
    for key in targets.values():
        if cells[key].get("value") not in ("", "={Company}", "={@Project Name}"):
            raise ValueError("某目标单元格已有手工文字，请先保留并确认目标图签")
        cells[key]["value"] = ""

    def cell_center(key):
        c = cells[targets[key]]
        r, j = c["rowIndex"], c["columnIndex"]
        rows = sum(height[r:r + c["rowSpan"]])
        cols = sum(width[j:j + c["colSpan"]])
        x = table["startX"] + sum(width[:j]) + cols / 2
        y = start_y + sum(height[:r]) + rows / 2
        return x, y, cols, rows

    x, y, w, h = cell_center("={Company}")
    size = min(*(_fits(line, w, 15) for line in CONTEST), int((h - 8) / 2))
    if size < 10:
        raise ValueError("比赛图签两行无法清楚放进标题栏")
    edits.extend((tag, _text(x, y + i * (size + 2), size, value, 0))
                 for tag, value, i in zip(("contest-1", "contest-2"), CONTEST, (-0.5, 0.5)))
    x, y, w, h = cell_center("={@Project Name}")
    project_text = "项目名称 " + project
    edits.append(("project-name", _text(x, y, _fits(project_text, w, 18), project_text, 0)))

    changes = []
    if table != edited_table:
        changes.append((frame.end, _line({"type": "TABLE", "id": table_id, "ticket": frame.ticket + 1}, edited_table)))
    max_z = max((v.get("zIndex", 0) or 0 for _, _, v in page.active.values()
                 if isinstance(v, dict) and type(v.get("zIndex")) in (int, float)), default=0)
    n = page.ticket
    for label, row in edits:
        key = hashlib.sha256(f"pcb-revcheck/contest/{page.uuid}/{label}".encode()).hexdigest()[:16]
        old = page.active.get(key)
        if old is not None and (old[1] != "TEXT" or not isinstance(old[2], dict)):
            raise ValueError("图签固定 ID 已被其他图元占用")
        row["zIndex"] = old[2]["zIndex"] if old else int(max_z) + 1
        if old and old[2] == row:
            continue
        n += 1
        changes.append((page.end, _line({"type": "TEXT", "id": key, "ticket": n}, row)))
    if not changes:
        return page.uuid, None, None

    head_i, header, data = page.head[-1]
    stamps = []
    for _, _, old in page.head:
        for field in ("version", "updateTime"):
            try:
                stamps.append(int(old.get(field, 0)))
            except (TypeError, ValueError):
                pass
    version = max(time.time_ns() // 1_000_000, max(stamps, default=0) + 1, min_version + 1)
    lines[head_i] = _line(header, {**data, "version": str(version), "updateTime": version})
    # Native saves sometimes omit the final terminator. Every generated line is LF-terminated.
    last = next(i for i in range(len(lines) - 1, -1, -1) if lines[i].strip())
    if not lines[last].rstrip().endswith("|"):
        lines[last] = lines[last].rstrip() + "|"
    for at, record in sorted(changes, key=lambda v: v[0], reverse=True):
        lines.insert(at, record)
    return page.uuid, "\n".join(lines) + "\n", version


def locate_index(source: Path) -> Path:
    if source.is_file() and source.suffix.lower() == ".eprj3":
        return source
    if source.is_dir():
        indexes = list(source.glob("*.eprj3"))
        if len(indexes) == 1:
            return indexes[0]
    raise ValueError("请选择 .eprj3，或仅含一个 .eprj3 索引的工程目录")


def stamp_generated(index: Path, project_name=None):
    """Apply to a caller-owned build directory, after validating every sheet."""
    data = read_json(index)
    project = require_text(project_name if project_name is not None else data.get("name"), "项目名称")
    if project in {"****", "项目名称"}:
        raise ValueError("请填实际项目名称，不使用占位文字")
    sheets = data["profile"]["sheets"]
    if not isinstance(sheets, dict) or not sheets:
        raise ValueError("工程索引没有可填写的原理图页")
    pending = {}
    found = set()
    root = index.parent.resolve()
    for p in sorted(index.parent.glob("sch/**/*.esch2")):
        if p.is_symlink() or not p.resolve().is_relative_to(root):
            raise ValueError(f"跳出工程根目录的原理图链接：{p}")
        text = p.read_text(encoding="utf-8-sig")
        uuid, new, version = _find_page_edit(text, project)
        if uuid in found or uuid not in sheets:
            raise ValueError(f"{p.name} 没有唯一匹配的工程图页 UUID")
        found.add(uuid)
        if new is not None:
            entry = sheets[uuid]
            value = entry.get("updateTime", 0)
            if type(value) is int and value >= version:
                uuid, new, version = _find_page_edit(text, project, value)
            entry.update(version=str(version), updateTime=version)
            pending[p] = new
    if found != sheets.keys():
        raise ValueError("索引登记的原理图页与文件不一致，不写部分图签")
    if pending:
        for p, new in pending.items():
            p.write_text(new, encoding="utf-8", newline="\n")
        write_json(index, data, replace=True)
    return len(found), len(pending)


def stamp_copy(source: Path, output: Path, project_name=None):
    index = locate_index(source)
    origin = index.parent.resolve()
    output = output.absolute()
    if output.exists() or output.is_symlink() or output.resolve().is_relative_to(origin):
        raise ValueError("图签输出须是输入工程目录之外的新目录")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".contest-", dir=output.parent) as temporary:
        staged = Path(temporary) / "project"
        shutil.copytree(origin, staged, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        stag_index = staged / index.name
        if stag_index.is_symlink():
            raise ValueError("工程索引是符号链接，不能写图签")
        count, changed = stamp_generated(stag_index, project_name)
        if output.exists() or output.is_symlink():
            raise ValueError(f"输出路径已存在：{output}")
        staged.rename(output)
    return output / index.name, count, changed


def main(argv=None):
    parser = argparse.ArgumentParser(description="将比赛标签写入 EasyEdaTool 工程副本的右下角原生图签")
    parser.add_argument("project", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--project-name", help="默认取 .eprj3 的实际项目名")
    args = parser.parse_args(argv)
    try:
        index, count, changed = stamp_copy(args.project, args.out, args.project_name)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, IndexError) as exc:
        print(f"图签未写入：{exc}", file=sys.stderr)
        return 2
    print(f"{index} 已核对 {count} 页，更新 {changed} 页。原工程未改。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
