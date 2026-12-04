"""Apply mechanical CAD geometry to a new EasyEDA PCB file or project copy."""

import hashlib
import json
import shutil
import time
from dataclasses import asdict, dataclass
from itertools import combinations
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory

from .board import MULTI, OUTLINE, GeometryBoard, is_outline, load_geometry
from .cad import Mechanical, MountingHole
from .eda import Document, InputError, locate_pcb, read_documents, read_index
from .geometry import EPS, MILS, Path2, closed_rings, number

_MATCH_MM = 0.001


@dataclass(frozen=True, slots=True)
class ImportReport:
    pcb: str
    output: str
    eprj3: str | None
    outline_rings_written: int
    outline_records_replaced: int
    pth_written: int
    npth_written: int
    holes_reused: tuple[str, ...]
    pour_caches_cleared: int

    def as_json(self) -> dict:
        return {"ok": True, **asdict(self)}


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _mil(mm: float) -> float:
    return round(number(mm / MILS, "PCB 坐标或尺寸"), 6)


def _path(ring: Path2) -> list:
    first, *tail = ring
    return [*map(_mil, first), "L", *(_mil(a) for point in tail for a in point)]


def _pad(hole: MountingHole, pin: str, annular: float) -> dict:
    plated = hole.kind == "PTH"
    d = _mil(hole.circle.diameter_mm)
    outer = _mil(hole.circle.diameter_mm + (2 * annular if plated else 0))
    if not 0 < d <= outer or (plated and outer == d):
        raise InputError(f"{hole.kind} 安装孔 {hole.handle} 尺寸超出 PCB 写盘精度")
    return {
        "partitionId": "", "groupId": 0, "layerId": MULTI, "locked": False, "zIndex": -1,
        "netName": "", "num": pin, "centerX": _mil(hole.circle.center_mm[0]),
        "centerY": _mil(hole.circle.center_mm[1]), "padAngle": 0,
        "hole": {"holeType": "ROUND", "width": d, "height": d},
        "defaultPad": {"padType": "ELLIPSE", "width": outer, "height": outer}, "specialPad": [],
        "padOffsetX": 0, "padOffsetY": 0, "relativeAngle": 0, "plated": plated, "padType": "NORMAL",
        "topSolderExpansion": None, "bottomSolderExpansion": None,
        "topPasteExpansion": None, "bottomPasteExpansion": None,
        "connectMode": None, "spokeSpace": None, "spokeWidth": None, "spokeAngle": None,
        "padLen": 0,
    }


def _plan_holes(geometry: Mechanical, board: GeometryBoard, annular: float):
    rings = geometry.rings
    if geometry.holes and not rings:
        try:
            rings = closed_rings(board.outline_paths, 0.0001)
        except ValueError as exc:
            raise InputError(f"仅导入安装孔时需要有效的原板框：{exc}") from exc
        if not rings:
            raise InputError("仅导入安装孔时需要原 PCB 已有闭合板框")
    drills = board.drills
    pads = [pad for pad in board.pads if pad.copper is not None and (not pad.drill or pad.drill.kind != "NPTH")]
    planned, reused, footprints = [], [], []
    for hole in geometry.holes:
        kind, circle = hole.kind, hole.circle
        label = f"{kind} 安装孔 {hole.handle}"
        exact = [d for d in drills if (len(d.opening.points) == 1 and d.width is not None
                                       and dist(circle.center_mm, d.center) <= _MATCH_MM
                                       and abs(circle.diameter_mm - d.width) <= _MATCH_MM)]
        matching = [d for d in exact if d.kind == kind]
        if matching and len(exact) == 1:
            d = matching[0]
            keep = (*d.copper, d.opening)
            if any(shape.edge_clearance(rings) <= EPS for shape in keep):
                raise InputError(f"{label} 对应的现有孔或焊环越过新板框/切口")
            reused.append(d.label)
            footprints.append((label, keep))
            continue
        shape = circle.shape(annular if kind == "PTH" else 0)
        if shape.edge_clearance(rings) <= EPS:
            raise InputError(f"{label} 或其铜焊环越过、贴住或位于板框/切口之外")
        for d in drills:
            if shape.gap(d.opening) <= EPS:
                raise InputError(f"{label} 与现有 {d.kind} {d.label} 冲突，请核对孔位、孔径及金属化")
        for pad in pads:
            if shape.gap(pad.copper) <= EPS:
                raise InputError(f"{label} 与现有铜焊盘 {pad.label} 冲突")
        planned.append(hole)
        footprints.append((label, (shape,)))
    for (a, sa), (b, sb) in combinations(footprints, 2):
        if any(x.gap(y) <= EPS for x in sa for y in sb):
            raise InputError(f"{a} 与 {b} 的孔或焊环重叠")
    return planned, tuple(reused)


def _record(kind: str, ticket: int, key: str, body: dict | None) -> str:
    return _json({"type": kind, "ticket": ticket, "id": key}) + "||" + (_json(body) if body is not None else "") + "|"


def _primitive_id(kind: str, body: dict, occupied: set[str]) -> str:
    value = f"{kind}/{_json(body)}".encode()
    salt = 0
    while True:
        key = hashlib.sha256(value + f"/{salt}".encode()).hexdigest()[:16]
        if key not in occupied:
            occupied.add(key)
            return key
        salt += 1


def _stamp(record: dict, version: int) -> None:
    record["version"] = version if type(record.get("version")) is int else str(version)
    record["updateTime"] = version


def _edit_text(text: str, doc: Document, delete, append, index_entry: dict | None) -> str:
    lines = text.split("\n")
    idx = doc.header_lines[-1]
    line = lines[idx].strip()
    header, end = json.JSONDecoder().raw_decode(line)
    info = json.loads(line[end:].lstrip()[2:].strip().removesuffix("|"))
    versions = [time.time_ns() // 1_000_000]
    for item in (info, index_entry or {}):
        for key in ("version", "updateTime"):
            try:
                versions.append(int(item.get(key, 0)) + 1)
            except (TypeError, ValueError, OverflowError):
                pass
    version = max(versions)
    _stamp(info, version)
    if index_entry is not None:
        _stamp(index_entry, version)
    lines[idx] = _json(header) + "||" + _json(info) + "|"

    # Some native saves leave only the final record without a pipe.
    tail = next(i for i in range(len(lines) - 1, -1, -1) if lines[i].strip())
    if not lines[tail].rstrip().endswith("|"):
        lines[tail] = lines[tail].rstrip() + "|"

    ticket, used = doc.max_ticket, set(doc.records)
    changes = []
    for row in delete:
        ticket += 1
        changes.append(_record(row.kind, ticket, row.id, None))
    for kind, body in append:
        ticket += 1
        changes.append(_record(kind, ticket, _primitive_id(kind, body, used), body))
    lines[doc.end_line:doc.end_line] = changes
    return "\n".join(lines).rstrip("\n") + "\n"


def _copy_project(origin: Path, output: Path, pcb_path: Path, index: Path, pcb_text: str, manifest: dict) -> None:
    # Stage every write on the destination filesystem before publishing the copy.
    with TemporaryDirectory(prefix=".pcb-revcheck-", dir=output.parent) as tmp:
        staging = Path(tmp) / "project"
        shutil.copytree(origin, staging, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        for original, content in ((pcb_path, pcb_text), (index, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")):
            target = staging / original.relative_to(origin)
            if target.is_symlink() or not target.resolve().is_relative_to(staging.resolve()):
                raise InputError(f"工程内的 {original.name} 是外部链接，无法安全写入副本")
            target.write_text(content, encoding="utf-8", newline="\n")
        if output.exists() or output.is_symlink():
            raise InputError(f"输出路径已存在：{output}")
        staging.rename(output)


def import_geometry(geometry: Mechanical, source: Path, output: Path | None = None, *, board: str | None = None,
                    replace_outline: bool = False, pth_annular_mm: float = 0.3,
                    in_place: bool = False, main: str | None = None) -> ImportReport:
    annular = number(pth_annular_mm, "PTH 焊环")
    if annular <= 0:
        raise InputError("PTH 焊环必须大于 0 mm")
    if not (geometry.rings or geometry.holes):
        raise InputError("没有板边或安装孔可导入，请核对 CAD 图层映射")
    pcb_path, index = locate_pcb(source, board)
    repo=None
    if in_place:
        from .workbench.git_project import ProjectRepo
        if output is not None or index is None:
            raise InputError("原位导入须指定 .eprj3 工程，不接受输出副本")
        repo=ProjectRepo(index,main=main)
        output=repo.root
        pcb_path,index=pcb_path.absolute(),repo.index
        repo.require_clean_files((pcb_path,index))
        index_before=index.read_bytes()
    elif output is None:
        raise InputError("导入必须明确选择原位或给出新路径")
    elif output.exists() or output.is_symlink():
        raise InputError(f"输出路径已存在：{output}")
    output = output.absolute()
    single = not in_place and output.suffix.lower() == ".epcb2"
    if not single and output.suffix.lower() == ".eprj3":
        raise InputError("输出完整 .eprj3 工程时，请给出一个新工程目录")
    if not single and index is None:
        raise InputError("输入为独立 .epcb2 时，--output 也须指定一个新 .epcb2")
    if not in_place and index is not None and output.resolve().is_relative_to(index.parent.resolve()):
        raise InputError("输出不能位于输入工程目录内")

    pcb_before=pcb_path.read_bytes()
    text = pcb_before.decode("utf-8-sig").replace("\r\n","\n")
    doc, docs = read_documents(text, pcb_path)
    model = load_geometry(pcb_path, doc, docs)
    outlines = tuple(row for row in doc.active() if is_outline(row)) if geometry.rings else ()
    if outlines and not replace_outline:
        raise InputError("目标 PCB 已有板框，如需替换请明确指定 --replace-outline")
    planned, reused = _plan_holes(geometry, model, annular)

    append = [
        ("POLY", {"partitionId": "", "groupId": 0, "netName": "", "layerId": OUTLINE,
                  "width": 0, "path": _path(ring), "locked": False, "zIndex": -1,
                  # The outer frame is the board; inner closed strokes are cuts on the outline layer.
                  "polyType": "BOARD_OUTLINE" if i == 0 else "NORMAL"})
        for i, ring in enumerate(geometry.rings)
    ]
    pins = {p.number for p in model.standalone}
    expected = {}
    pin = 1
    for hole in planned:
        while f"MH{pin}" in pins:
            pin += 1
        name = f"MH{pin}"
        expected[name] = hole
        append.append(("PAD", _pad(hole, name, annular)))
        pin += 1
    caches = tuple(doc.active("POURED")) if append else ()

    manifest, entry = None, None
    if not single:
        manifest = json.loads(index_before.decode("utf-8-sig")) if in_place else read_index(index)
        try:
            entry = manifest["profile"]["pcbs"][doc.uuid]
        except (KeyError, TypeError):
            pass
        if not isinstance(entry, dict):
            raise InputError(f"工程索引找不到 PCB 文档 UUID {doc.uuid}，无法写入完整工程")

    updated = _edit_text(text, doc, (*outlines, *caches), append, entry)
    verified_doc, verified_docs = read_documents(updated, pcb_path)
    verified = load_geometry(pcb_path, verified_doc, verified_docs)
    if geometry.rings:
        try:
            rings = closed_rings(verified.outline_paths, 0.0001)
        except ValueError as exc:
            raise InputError(f"板框写盘复核失败：{exc}") from exc
        if len(rings) != len(geometry.rings):
            raise InputError("板框写盘复核失败：闭环数量不一致")
    if len(verified.drills) != len(model.drills) + len(planned):
        raise InputError("安装孔写盘复核失败：钻孔数量不一致")
    installed = {p.number: p.drill for p in verified.standalone}
    for name, hole in expected.items():
        drill = installed.get(name)
        if (drill is None or drill.kind != hole.kind
                or dist(drill.center, hole.circle.center_mm) > 0.000001
                or abs(drill.width - hole.circle.diameter_mm) > 0.000001):
            raise InputError(f"{name} 写盘复核失败：孔位、孔径或金属化不一致")

    output.parent.mkdir(parents=True, exist_ok=True)
    if repo is not None:
        from .workbench.git_project import replace_project_files
        if append or outlines or caches:
            after=(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode("utf-8")
            replace_project_files(repo,[(pcb_path,pcb_before,updated.encode("utf-8")),(index,index_before,after)])
        result_pcb,result_index=pcb_path,index
    elif single:
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(updated)
        result_pcb, result_index = output, None
    else:
        origin = index.parent.absolute()
        _copy_project(origin, output, pcb_path.absolute(), index.absolute(), updated, manifest)
        result_pcb, result_index = output / pcb_path.relative_to(index.parent), output / index.name
    return ImportReport(str(result_pcb), str(output), str(result_index) if result_index else None,
                        len(geometry.rings), len(outlines), sum(h.kind == "PTH" for h in planned),
                        sum(h.kind == "NPTH" for h in planned), reused, len(caches))
