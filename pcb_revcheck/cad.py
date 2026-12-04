"""CAD plugin data and the mechanical geometry selected for PCB import."""

import re
from collections import Counter
from dataclasses import asdict, dataclass
from itertools import combinations
from math import dist
from pathlib import Path
from xml.sax.saxutils import escape

from .eda import InputError
from .geometry import EPS, Path2, Point, Shape, add, closed_rings, extent, inside, number, rotate

CAD_CHORD_MM = 0.005
DEFAULT_JOIN_MM = 0.01
ANNOTATIONS = {"TEXT", "MTEXT", "ATTRIB", "ATTDEF", "DIMENSION", "LEADER", "MLEADER", "MULTILEADER", "POINT"}
ALIASES = {
    "OUTLINE": {"OUTLINE", "BOARD_OUTLINE", "PCB_OUTLINE", "BOARD_EDGE", "EDGE_CUTS", "板框", "板边", "板外形"},
    "PTH": {"PTH", "MOUNT_PTH", "PTH_HOLES", "金属孔", "金属化孔"},
    "NPTH": {"NPTH", "MOUNT_NPTH", "NPTH_HOLES", "非金属孔", "非金属化孔"},
}


@dataclass(frozen=True, slots=True)
class Circle:
    center_mm: Point
    diameter_mm: float

    def shape(self, margin=0.0) -> Shape:
        return Shape((self.center_mm,), self.diameter_mm / 2 + margin)


@dataclass(frozen=True, slots=True)
class CadEntity:
    layer: str
    kind: str
    handle: str
    paths: tuple[Path2, ...] = ()
    circle: Circle | None = None
    problem: str | None = None


@dataclass(frozen=True, slots=True)
class Drawing:
    name: str
    reader: str
    units: str
    mm_per_unit: float
    layers: tuple[str, ...]
    entities: tuple[CadEntity, ...]

    def transformed(self, degrees: float, offset: Point) -> "Drawing":
        degrees = number(degrees, "旋转角度")
        offset = number(offset[0], "X 偏移"), number(offset[1], "Y 偏移")
        if degrees % 360 == 0 and offset == (0, 0):
            return self

        def point(p: Point) -> Point:
            x, y = add(rotate(p, degrees), offset)
            return number(x, "变换后 X"), number(y, "变换后 Y")

        def entity(e: CadEntity) -> CadEntity:
            circle = Circle(point(e.circle.center_mm), e.circle.diameter_mm) if e.circle else None
            return CadEntity(e.layer, e.kind, e.handle, tuple(tuple(map(point, path)) for path in e.paths),
                             circle, e.problem)

        return Drawing(self.name, self.reader, self.units, self.mm_per_unit, self.layers,
                       tuple(map(entity, self.entities)))


@dataclass(frozen=True, slots=True)
class MountingHole:
    kind: str
    layer: str
    handle: str
    circle: Circle


@dataclass(frozen=True, slots=True)
class Mechanical:
    rings: tuple[Path2, ...]
    holes: tuple[MountingHole, ...]

    def summary(self) -> dict:
        return {
            "outline_rings": len(self.rings),
            "bounds_mm": extent(self.rings[0]) if self.rings else None,
            "holes": [{"kind": hole.kind, "layer": hole.layer, "handle": hole.handle, **asdict(hole.circle)}
                      for hole in self.holes],
        }


def read_drawing(path: Path, units: str | None, converter: str | None) -> Drawing:
    if not path.is_file():
        raise InputError(f"找不到 CAD 文件 {path}")
    suffix = path.suffix.lower()
    if suffix not in {".dxf", ".dwg"}:
        raise InputError(f"{path} 不是 .dxf 或 .dwg 文件")
    from .cad_ezdxf import read_dwg, read_dxf

    readers = {".dxf": read_dxf, ".dwg": read_dwg}
    return readers[suffix](path, units, converter)


def _normalized(name: str) -> str:
    return re.sub(r"[\s_.-]+", "_", name.strip()).upper()


def map_layers(drawing: Drawing, requested: dict[str, list[str] | None], *, explicit: bool) -> dict[str, str]:
    by_name = {name.casefold(): name for name in drawing.layers}
    mapped = {}
    occupied = {e.layer for e in drawing.entities if e.kind not in ANNOTATIONS}
    for role, names in requested.items():
        if names:
            for name in names:
                if name.casefold() not in by_name:
                    raise InputError(f"CAD 找不到图层 {name}，可用图层：{', '.join(drawing.layers)}")
        elif not explicit:
            names = [name for name in drawing.layers if name in occupied and _normalized(name) in ALIASES[role]]
        for name in names or ():
            actual = by_name[name.casefold()]
            if mapped.setdefault(actual, role) != role:
                raise InputError(f"图层 {actual} 被同时指定为 {mapped[actual]} 和 {role}")
    return mapped


def select_geometry(drawing: Drawing, layers: dict[str, str], join_mm: float) -> Mechanical:
    if number(join_mm, "接点公差") <= EPS:
        raise InputError("接点公差须大于零")
    outlines, holes = [], []
    used = set()
    for e in drawing.entities:
        role = layers.get(e.layer)
        if role is None or e.kind in ANNOTATIONS:
            continue
        label = f"图层 {e.layer} 的 {e.kind} [{e.handle}]"
        if e.problem:
            raise InputError(f"{label} 无法用于导入：{e.problem}")
        if role == "OUTLINE":
            outlines.extend(e.paths)
        elif e.circle is not None:
            holes.append(MountingHole(role, e.layer, e.handle, e.circle))
        else:
            raise InputError(f"{label} 不是 CIRCLE，安装孔须用原生圆实体")
        used.add(e.layer)

    empty = sorted(layers.keys() - used)
    if empty:
        raise InputError(f"指定图层没有可导入几何：{', '.join(empty)}")
    try:
        rings = closed_rings(tuple(outlines), join_mm)
    except ValueError as exc:
        raise InputError(str(exc)) from exc
    if rings:
        depth = [sum(inside(ring[0], other) for j, other in enumerate(rings) if i != j)
                 for i, ring in enumerate(rings)]
        if depth.count(0) != 1 or max(depth) > 1:
            raise InputError("导入要求一个外板框，可有内切口，不支持多个外框或嵌套板")
        outer = depth.index(0)
        rings = (rings[outer], *rings[:outer], *rings[outer + 1:])
        for hole in holes:
            if hole.circle.shape().edge_clearance(rings) <= EPS:
                raise InputError(f"{hole.kind} 安装孔 {hole.handle} 穿过、贴住或位于板框/切口之外")
    for a, b in combinations(holes, 2):
        if dist(a.circle.center_mm, b.circle.center_mm) <= (a.circle.diameter_mm + b.circle.diameter_mm) / 2 + EPS:
            raise InputError(f"安装孔重叠或相接：{a.kind} {a.handle} 与 {b.kind} {b.handle}")
    return Mechanical(rings, tuple(holes))


def drawing_summary(drawing: Drawing, mapped: dict[str, str]) -> dict:
    layers = {name: Counter() for name in drawing.layers}
    problems = []
    for e in drawing.entities:
        layers[e.layer][e.kind] += 1
        if e.problem:
            problems.append({"layer": e.layer, "type": e.kind, "handle": e.handle, "message": e.problem})
    return {
        "drawing": drawing.name, "reader": drawing.reader, "units": drawing.units,
        "mm_per_unit": drawing.mm_per_unit,
        "layers": [{"name": name, "role": mapped.get(name), "entities": dict(sorted(counts.items()))}
                   for name, counts in layers.items()],
        "unmapped_circles": sum(e.circle is not None and e.layer not in mapped for e in drawing.entities),
        "unsupported": problems,
    }


def write_svg(path: Path, drawing: Drawing, roles: dict[str, str], *, show_all=False) -> None:
    visible = [e for e in drawing.entities if e.paths and (show_all or not roles or e.layer in roles)]
    if not visible:
        raise InputError("图纸没有可预览的线、曲线或圆")
    x0, y0, x1, y1 = extent(p for e in visible for line in e.paths for p in line)
    margin = max((x1 - x0), (y1 - y0), 1.0) * 0.04
    w, h = x1 - x0 + margin * 2, y1 - y0 + margin * 2
    stroke = max(w, h) / 650
    colors = {"OUTLINE": "#087c53", "PTH": "#1463ca", "NPTH": "#b95708"}
    header = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0 - margin:.8g} {-y1 - margin:.8g} {w:.8g} {h:.8g}" '
              f'width="1000" height="{max(180, min(900, round(1000 * h / w)))}" role="img">\n'
              f'<title>{escape(drawing.name)}</title>\n'
              '<desc>Units: mm. Board edge: green, PTH: blue, NPTH: orange, other: gray.</desc>\n'
              f'<rect x="{x0 - margin:.8g}" y="{-y1 - margin:.8g}" width="{w:.8g}" height="{h:.8g}" fill="#f8fafc"/>\n')
    with path.open("x", encoding="utf-8", newline="\n") as out:
        out.write(header)
        for e in sorted(visible, key=lambda e: e.layer in roles):
            role = roles.get(e.layer, "drawing")
            color = colors.get(role, "#64748b")
            out.write(f'<g class="{role}" fill="none" stroke="{color}" stroke-width="{stroke:.8g}" '
                      'stroke-linecap="round" stroke-linejoin="round">\n'
                      f'<title>{escape(e.layer)} · {escape(e.kind)} · {escape(e.handle)}</title>\n')
            if e.circle is not None:
                x, y = e.circle.center_mm
                r = e.circle.diameter_mm / 2
                fill = color if role in ("PTH", "NPTH") else "none"
                out.write(f'<circle cx="{x:.8g}" cy="{-y:.8g}" r="{r:.8g}" fill="{fill}" fill-opacity="0.17"/>\n')
            else:
                for line in e.paths:
                    coords = " ".join(f"{x:.8g},{-y:.8g}" for x, y in line)
                    out.write(f'<polyline points="{coords}"/>\n')
            out.write("</g>\n")
        out.write("</svg>\n")
