"""Extract millimetre geometry from physical PCB and embedded footprint records."""

import json
from dataclasses import dataclass
from math import cos, sin, tau
from pathlib import Path

from .eda import (
    Document, InputError, Record, bad_record, component_attributes, locate_pcb, pad_nets, read_documents,
)
from .geometry import (
    MILS, Path2, Point, Shape, add, close_ring, eda_paths, number, rotate, rounded_box, sub,
)

TOP, BOTTOM, OUTLINE, MULTI, DRILL_LAYER, COMPONENT_SHAPE = 1, 2, 11, 12, 47, 48


@dataclass(frozen=True, slots=True)
class Drill:
    label: str
    kind: str
    center: Point
    opening: Shape
    width: float | None
    copper: tuple[Shape, ...] = ()


@dataclass(frozen=True, slots=True)
class PhysicalPad:
    label: str
    layer: int
    number: str
    net: str
    center: Point
    copper: Shape | None
    drill: Drill | None
    row: Record


@dataclass(frozen=True, slots=True)
class Component:
    ref: str
    side: int
    center: Point
    angle: float
    pads: tuple[PhysicalPad, ...]
    body: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class GeometryBoard:
    name: str
    path: Path
    doc: Document
    components: tuple[Component, ...]
    standalone: tuple[PhysicalPad, ...]
    other_drills: tuple[Drill, ...]
    outline_paths: tuple[Path2, ...]

    @property
    def pads(self) -> tuple[PhysicalPad, ...]:
        return self.standalone + tuple(pad for part in self.components for pad in part.pads)

    @property
    def drills(self) -> tuple[Drill, ...]:
        return self.other_drills + tuple(pad.drill for pad in self.pads if pad.drill is not None)


@dataclass(frozen=True, slots=True)
class _Placement:
    center: Point = (0.0, 0.0)
    angle: float = 0.0
    bottom: bool = False
    anchor: Point = (0.0, 0.0)

    def apply(self, p: Point) -> Point:
        x, y = sub(p, self.anchor)
        return add(self.center, rotate((x, -y if self.bottom else y), self.angle))

    def angle_at(self, local: float) -> float:
        return self.angle + (-local if self.bottom else local)


def read_geometry(source: Path, board: str | None = None) -> GeometryBoard:
    path, _ = locate_pcb(source, board)
    pcb, documents = read_documents(path.read_text(encoding="utf-8-sig"), path)
    return load_geometry(path, pcb, documents)


def load_geometry(path: Path, pcb: Document, documents: dict[tuple[str, str], Document]) -> GeometryBoard:
    refs = component_attributes(pcb, path, "Designator")
    fp_attrs = component_attributes(pcb, path, "Footprint")
    dev_attrs = component_attributes(pcb, path, "Device")
    if len(set(refs.values())) != len(refs):
        raise InputError(f"{path} 有重复位号，无法可靠定位工艺问题")

    assignments: dict[str, dict[str, dict[str | None, str]]] = {}
    parts = {row.id for row in pcb.active("COMPONENT")}
    for row, part, pin, element, net in pad_nets(pcb, path):
        if part not in parts:
            if net:
                raise bad_record(path, row.line, f"PAD_NET 找不到元件 {part}")
            continue
        matches = assignments.setdefault(part, {}).setdefault(pin, {})
        if matches.setdefault(element, net or "") != (net or ""):
            raise bad_record(path, row.line, f"{refs.get(part, part)}.{pin} 的网络分配冲突")

    components: list[Component] = []
    standalone: list[PhysicalPad] = []
    other_drills: list[Drill] = []
    outline: list[Path2] = []
    for row in pcb.active():
        try:
            if row.kind == "COMPONENT":
                ref = refs.get(row.id, row.id)
                fp = documents.get(("FOOTPRINT", fp_attrs.get(row.id, "")))
                if fp is None or fp.deleted:
                    device = dev_attrs.get(row.id) or _device_uuid(row)
                    dev = documents.get(("DEVICE", device))
                    meta = next(dev.active("META"), None) if dev and not dev.deleted else None
                    attrs = meta.body.get("attributes") if meta else None
                    uuid = attrs.get("Footprint") if isinstance(attrs, dict) else None
                    fp = documents.get(("FOOTPRINT", uuid)) if isinstance(uuid, str) else None
                if fp is None or fp.deleted:
                    raise ValueError(f"{ref} 找不到内嵌封装，无法判断焊盘和安装方式")

                v = row.body
                center = (_mil(v, "x", v.get("positionX")), _mil(v, "y", v.get("positionY")))
                side = v.get("layerId")
                if side not in (TOP, BOTTOM):
                    raise ValueError(f"{ref} 的元件层不是顶层或底层")
                canvas = next(fp.active("CANVAS"), None)
                anchor = (_mil(canvas.body, "originX", 0), _mil(canvas.body, "originY", 0)) if canvas else (0.0, 0.0)
                place = _Placement(center, _value(v, "angle", 0), side == BOTTOM, anchor)
                nets = assignments.get(row.id, {})
                pins: set[str] = set()
                pads, body = [], []
                for obj in fp.active():
                    try:
                        if obj.kind == "PAD":
                            pin = _text(obj.body, "num")
                            pins.add(pin)
                            by_element = nets.get(pin, {})
                            if obj.id in by_element:
                                net = by_element[obj.id]
                            else:
                                values = set(by_element.values())
                                if len(values) > 1:
                                    raise ValueError(f"{ref}.{pin} 无法对应不同网络的同号焊盘")
                                net = next(iter(values), "")
                            pads.append(_pad(obj, place, ref, net))
                        elif obj.body.get("layerId") == COMPONENT_SHAPE and obj.kind in {"LINE", "ARC", "CARC", "POLY", "FILL"}:
                            body.extend(place.apply(p) for points in _primitive_paths(obj) for p in points)
                        elif _is_mechanical_fill(obj):
                            other_drills.extend(_mechanical_fill(obj, place, f"{ref} "))
                    except ValueError as exc:
                        raise bad_record(path, obj.line, f"{ref} 的封装：{exc}") from exc
                unknown = sorted(pin for pin, mapping in nets.items() if pin not in pins and any(mapping.values()))
                if unknown:
                    raise ValueError(f"{ref} 的 PAD_NET 找不到对应焊盘 {', '.join(unknown)}")
                components.append(Component(ref, side, center, place.angle, tuple(pads), tuple(body)))
            elif row.kind == "PAD":
                standalone.append(_pad(row, _Placement(), "", _text(row.body, "netName")))
            elif row.kind == "VIA":
                other_drills.append(_via(row))
            elif is_outline(row):
                if row.kind == "BOARD":
                    outline.extend(close_ring(ring) for ring in eda_paths(row.body.get("path"))[:1])
                else:
                    outline.extend(_primitive_paths(row))
            elif _is_mechanical_fill(row):
                other_drills.extend(_mechanical_fill(row, _Placement()))
        except InputError:
            raise
        except ValueError as exc:
            raise bad_record(path, row.line, str(exc)) from exc

    return GeometryBoard(path.stem, path, pcb, tuple(components), tuple(standalone), tuple(other_drills), tuple(outline))


def is_outline(row: Record) -> bool:
    v = row.body or {}
    return (row.kind == "BOARD"
            or row.kind == "POLY" and v.get("polyType") == "BOARD_OUTLINE"
            or row.kind in {"LINE", "ARC", "CARC", "POLY", "FILL"} and v.get("layerId") == OUTLINE)


def _device_uuid(row: Record) -> str:
    attrs = row.body.get("attrs")
    raw = attrs.get("DeviceName") if isinstance(attrs, dict) else None
    if isinstance(raw, str) and raw.lstrip().startswith("{"):
        raw = json.loads(raw)
    return _text(raw, "uuid") if isinstance(raw, dict) else ""


def _text(body: dict, key: str) -> str:
    value = body.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{key} 必须是文字")
    return value


def _value(v: dict, name: str, default=None) -> float:
    return number(v[name] if name in v and v[name] is not None else default, name)


def _mil(v: dict, name: str, default=None) -> float:
    return _value(v, name, default) * MILS


def _primitive_paths(row: Record) -> tuple[Path2, ...]:
    v = row.body
    if row.kind in {"LINE", "ARC", "CARC"}:
        sx, sy = (_value(v, "startX"), _value(v, "startY"))
        ex, ey = (_value(v, "endX"), _value(v, "endY"))
        if row.kind == "LINE":
            return (((sx * MILS, sy * MILS), (ex * MILS, ey * MILS)),)
        op = "CARC" if row.kind == "CARC" or v.get("arcType") == "CENT" else "ARC"
        return eda_paths([sx, sy, op, _value(v, "angle"), ex, ey])
    contours = eda_paths(v.get("path"))
    return tuple(close_ring(ring) for ring in contours) if row.kind == "FILL" else contours


def _pad_shape(v: dict, center: Point, place: _Placement, angle: float) -> Shape | None:
    style = v.get("padType")
    if style in {"POLY", "POLYGON"}:
        paths = eda_paths(v.get("path"))
        if len(paths) != 1:
            raise ValueError("不支持具有多条子路径的焊盘")
        # A custom pad's path is in the footprint/PCB frame, not pad-local.
        return Shape(tuple(place.apply(p) for p in close_ring(paths[0])[:-1]))
    if style == "NGON":
        d = _mil(v, "diameter", v.get("width"))
        n = _value(v, "sides", v.get("number", 6))
        if not n.is_integer() or not 3 <= n <= 360 or d <= 0:
            raise ValueError("无效的 NGON 焊盘尺寸或边数")
        return Shape(tuple(add(center, rotate((d / 2 * cos(t), d / 2 * sin(t)), place.angle_at(angle)))
                           for k in range(int(n)) for t in (k * tau / n,)))
    w, h = _mil(v, "width", 0), _mil(v, "height", 0)
    if min(w, h) < 0:
        raise ValueError("焊盘宽高不能为负")
    if not w or not h:
        return None
    if style == "ELLIPSE":
        return Shape((center,), min(w, h) / 2)
    if style == "OVAL":
        return rounded_box(center, w, h, place.angle_at(angle), min(w, h) / 2)
    if style == "RECT":
        r = _mil(v, "radius", v.get("cornerRadius") or 0)
        return rounded_box(center, w, h, place.angle_at(angle), r)
    raise ValueError(f"不支持的焊盘形状 {style}")


def _pad(row: Record, place: _Placement, ref: str, net: str) -> PhysicalPad:
    v = row.body
    local = _mil(v, "centerX"), _mil(v, "centerY")
    center = place.apply(local)
    pin, angle = _text(v, "num"), _value(v, "padAngle", 0)
    label = f"{ref}.{pin or row.id}" if ref else (pin or f"PAD {row.id}")
    layer = v.get("layerId")
    if layer not in (TOP, BOTTOM, MULTI):
        raise ValueError(f"{label} 的 PAD 层无效")
    if place.bottom and layer != MULTI:
        layer = BOTTOM if layer == TOP else TOP
    default = v.get("defaultPad")
    if not isinstance(default, dict):
        raise ValueError(f"{label} 缺少 defaultPad")
    shape = _pad_shape(default, center, place, angle)
    drill = None
    hole = v.get("hole")
    if hole is not None:
        if not isinstance(hole, dict):
            raise ValueError(f"{label} 的 hole 不是对象")
        w, h = _mil(hole, "width", 0), _mil(hole, "height", 0)
        if min(w, h) < 0:
            raise ValueError(f"{label} 的孔尺寸不能为负")
        if max(w, h) > 0:
            kind = hole.get("holeType")
            if kind == "ROUND":
                w = h = max(w, h)
            if kind not in {"ROUND", "SLOT"} or min(w, h) <= 0:
                raise ValueError(f"{label} 的孔形或尺寸无效")
            offset = rotate((_mil(v, "padOffsetX", 0), _mil(v, "padOffsetY", 0)), angle)
            origin = place.apply(add(local, offset))
            opening = rounded_box(origin, w, h, place.angle_at(angle + _value(v, "relativeAngle", 0)), min(w, h) / 2)
            plated = v.get("plated", True)
            if type(plated) not in (bool, int) or plated not in (0, 1):
                raise ValueError(f"{label} 的 plated 必须为布尔值")
            shapes = [shape] if shape else []
            if plated:
                special = v.get("specialPad", [])
                if not isinstance(special, list):
                    raise ValueError(f"{label} 的 specialPad 不是数组")
                for item in special:
                    pad = item.get("pad") if isinstance(item, dict) else None
                    if not isinstance(pad, dict):
                        raise ValueError(f"{label} 的 specialPad 缺少焊盘形状")
                    custom = _pad_shape(pad, center, place, angle)
                    if custom:
                        shapes.append(custom)
            drill = Drill(label, "PTH" if plated else "NPTH", origin, opening, min(w, h),
                          tuple(shapes) if plated and shape else ())
    if shape is None and (drill is None or drill.kind != "NPTH"):
        raise ValueError(f"{label} 缺少有效的铜焊盘")
    return PhysicalPad(label, layer, pin, net, center, shape, drill, row)


def _via(row: Record) -> Drill:
    v = row.body
    center = _mil(v, "centerX"), _mil(v, "centerY")
    drill, copper = _mil(v, "holeDiameter"), _mil(v, "viaDiameter")
    if drill <= 0 or copper <= 0:
        raise ValueError("过孔尺寸必须为正")
    return Drill(f"VIA {row.id}", "VIA", center, Shape((center,), drill / 2), drill,
                 (Shape((center,), copper / 2),))


def _is_mechanical_fill(row: Record) -> bool:
    return (row.kind == "FILL" and row.body.get("layerId") in (MULTI, DRILL_LAYER)
            and not row.body.get("netName"))


def _mechanical_fill(row: Record, place: _Placement, prefix=""):
    path = row.body.get("path")
    if not isinstance(path, list) or not path:
        raise ValueError("机械孔缺少 path")
    for i, raw in enumerate(path if isinstance(path[0], list) else [path], 1):
        label = f"{prefix}NPTH {row.id}/{i}"
        if isinstance(raw, list) and len(raw) >= 4 and raw[0] == "CIRCLE":
            center = place.apply((number(raw[1], "孔 X") * MILS, number(raw[2], "孔 Y") * MILS))
            r = number(raw[3], "孔半径") * MILS
            if r <= 0:
                raise ValueError("NPTH 半径必须为正")
            yield Drill(label, "NPTH", center, Shape((center,), r), 2 * r)
        else:
            # Noncircular mechanical cuts allow edge checks but have no drill diameter.
            ring = tuple(place.apply(p) for p in close_ring(eda_paths(raw)[0])[:-1])
            yield Drill(label, "NPTH", ring[0], Shape(ring), None)
