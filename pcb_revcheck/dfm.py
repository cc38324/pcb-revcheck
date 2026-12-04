"""Production-oriented checks for an EasyEDA PCB, independent of netlist comparison."""

import tomllib
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .board import BOTTOM, TOP, Component, Drill, GeometryBoard, read_geometry
from .eda import InputError
from .geometry import (
    EPS, Point, Shape, add, closed_rings, extent, inside, number, point_segment,
    rectangle, rotate, segment_distance, sub,
)
from .thermal import thermal_checks


@dataclass(frozen=True, slots=True)
class FabRules:
    ground_nets: tuple[str, ...] = ("GND",)
    dip_smd_mm: float = 5.0
    dip_smd_side: str = "both"
    min_pth_mm: float = 0.15
    min_npth_mm: float = 0.5
    min_via_mm: float = 0.15
    min_pth_ring_mm: float = 0.2
    min_via_ring_mm: float = 0.05
    min_pad_edge_mm: float = 0.3
    min_hole_edge_mm: float = 0.3


@dataclass(frozen=True, slots=True)
class Issue:
    code: str
    subject: str
    message: str
    location_mm: Point | None = None
    other: str | None = None
    measured_mm: float | None = None
    limit_mm: float | None = None
    layer: int | None = None


@dataclass(frozen=True, slots=True)
class FabReport:
    pcb: str
    pads: int
    holes: dict[str, int]
    ground_connections_checked: int
    dip_pins_checked: int
    issues: tuple[Issue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues

    def as_json(self) -> dict:
        return {"ok": self.ok, **asdict(self)}


def read_rules(path: Path | None) -> FabRules:
    if path is None:
        return FabRules()
    try:
        cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        section = cfg.get("dfm")
        if not isinstance(section, dict) or set(cfg) != {"dfm"}:
            raise ValueError("规则文件须有且仅有 [dfm] 表")
        unknown = section.keys() - {f.name for f in fields(FabRules)}
        if unknown:
            raise ValueError(f"未知规则 {', '.join(sorted(unknown))}")
        values = {}
        for key, value in section.items():
            if key == "ground_nets":
                if not isinstance(value, list) or not all(isinstance(n, str) and n.strip() for n in value):
                    raise ValueError("ground_nets 必须是网络名或通配表达式的数组")
                values[key] = tuple(value)
            elif key == "dip_smd_side":
                if value not in ("both", "solder"):
                    raise ValueError('dip_smd_side 必须为 "both" 或 "solder"')
                values[key] = value
            else:
                values[key] = number(value, key)
                if values[key] < 0:
                    raise ValueError(f"{key} 不能为负数")
        return FabRules(**values)
    except (ValueError, UnicodeError) as exc:
        raise InputError(f"{path} 的 DFM 规则无效：{exc}") from exc


def _short(actual: float, limit: float) -> bool:
    return limit > 0 and actual + EPS < limit


def _location(xy: Point) -> Point:
    return tuple(round(coord, 6) for coord in xy)


def _dimension(code, subject, message, center, actual, limit, other=None) -> Issue:
    return Issue(code, subject, message, _location(center), other, round(actual, 6), limit)


def _annular(drill: Drill, copper: Shape) -> float:
    # Compute the least inset of the opening, including the slot's swept radius.
    opening = drill.opening
    if len(copper.points) < 3:
        a, b = copper.points[0], copper.points[-1]
        inset = -max(point_segment(p, a, b) for p in opening.points)
    elif all(inside(p, copper.points) for p in opening.points):
        inset = min(segment_distance(a, b, c, d)
                    for a, b in opening.segments() for c, d in copper.segments())
    else:
        inset = -max(min(point_segment(p, a, b) for a, b in copper.segments())
                     for p in opening.points if not inside(p, copper.points))
    return inset + copper.radius - opening.radius


def _smt_envelope(part: Component) -> Shape | None:
    if any(p.drill and p.drill.kind == "PTH" for p in part.pads):
        return None
    pads = [p.copper for p in part.pads if p.layer in (TOP, BOTTOM) and p.drill is None and p.copper]
    if not pads:
        return None

    def local(p: Point) -> Point:
        return rotate(sub(p, part.center), -part.angle)

    points = [local(p) for p in part.body]
    for shape in pads:
        for p in shape.points:
            x, y = local(p)
            r = shape.radius
            points.extend(((x - r, y - r), (x + r, y + r)))
    return Shape(tuple(add(part.center, rotate(p, part.angle)) for p in rectangle(*extent(points))))


def _dip_pairs(board: GeometryBoard, rules: FabRules, issues: list[Issue]) -> int:
    if rules.dip_smd_mm == 0:
        return 0
    smd = [(part, shape, shape.bounds()) for part in board.components if (shape := _smt_envelope(part))]
    pins = 0
    for part in board.components:
        worst: dict[str, tuple[float, str, Point]] = {}
        for pad in part.pads:
            if pad.drill is None or pad.drill.kind != "PTH":
                continue
            pins += 1
            copper = pad.copper or pad.drill.opening
            x0, y0, x1, y1 = copper.bounds()
            limit = rules.dip_smd_mm
            for other, envelope, (a, b, c, d) in smd:
                if other is part or (rules.dip_smd_side == "solder" and other.side == part.side):
                    continue
                if x0 > c + limit or a > x1 + limit or y0 > d + limit or b > y1 + limit:
                    continue
                gap = copper.gap(envelope)
                current = worst.get(other.ref)
                if _short(gap, limit) and (current is None or (gap, pad.label) < current[:2]):
                    worst[other.ref] = (gap, pad.label, pad.center)
        for ref, (gap, label, center) in sorted(worst.items()):
            issues.append(_dimension("DIP_SMD_CLEARANCE", label, "插件焊脚到贴片器件外廓不足",
                                     center, gap, rules.dip_smd_mm, ref))
    return pins


def check_board(source: Path, board: str | None = None, rules: FabRules | None = None) -> FabReport:
    rules = rules or FabRules()
    physical = read_geometry(source, board)
    issues: list[Issue] = []
    outline = ()
    try:
        if not physical.outline_paths:
            raise ValueError("未找到 PCB 板框")
        outline = closed_rings(physical.outline_paths, 0.0001)
    except ValueError as exc:
        issues.append(Issue("BOARD_OUTLINE", physical.name, str(exc)))

    thermal_count = 0
    for check in thermal_checks(physical, physical.path, rules.ground_nets):
        thermal_count += 1
        if check.reason:
            issues.append(Issue(
                "GROUND_THERMAL_RELIEF", check.pad.label,
                f"{check.pad.net} 铺铜须使用十字热隔离，{check.reason}",
                _location(check.pad.center), check.pour, layer=check.layer,
            ))
    dip_pins = _dip_pairs(physical, rules, issues)

    min_width = {"PTH": rules.min_pth_mm, "NPTH": rules.min_npth_mm, "VIA": rules.min_via_mm}
    holes = dict.fromkeys(min_width, 0)
    for drill in physical.drills:
        holes[drill.kind] += 1
        limit = min_width[drill.kind]
        if drill.width is not None and _short(drill.width, limit):
            issues.append(_dimension("MIN_DRILL", drill.label, f"{drill.kind} 成品孔宽不足",
                                     drill.center, drill.width, limit))
        ring_limit = rules.min_via_ring_mm if drill.kind == "VIA" else rules.min_pth_ring_mm
        if drill.kind != "NPTH" and ring_limit > 0:
            ring = min((_annular(drill, copper) for copper in drill.copper), default=0.0)
            if _short(ring, ring_limit):
                issues.append(_dimension("ANNULAR_RING", drill.label, f"{drill.kind} 焊环不足",
                                         drill.center, ring, ring_limit))
        if outline and rules.min_hole_edge_mm > 0:
            gap = drill.opening.edge_clearance(outline)
            if _short(gap, rules.min_hole_edge_mm):
                issues.append(_dimension("HOLE_BOARD_EDGE", drill.label, "钻孔到板边或内切口不足",
                                         drill.center, gap, rules.min_hole_edge_mm))

    if outline and rules.min_pad_edge_mm > 0:
        for pad in physical.pads:
            if pad.copper is None or (pad.drill and pad.drill.kind == "NPTH"):
                continue
            gap = pad.copper.edge_clearance(outline)
            if _short(gap, rules.min_pad_edge_mm):
                issues.append(_dimension("PAD_BOARD_EDGE", pad.label, "铜焊盘到板边或内切口不足",
                                         pad.center, gap, rules.min_pad_edge_mm))
    issues.sort(key=lambda i: (i.code, i.subject, i.other or "", i.layer or 0, i.location_mm or (0, 0)))
    return FabReport(physical.name, len(physical.pads), holes, thermal_count, dip_pins, tuple(issues))
