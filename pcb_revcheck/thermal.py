"""Resolve the declared thermal connection of pads that touch same-net pours."""

from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from .board import MULTI, GeometryBoard, PhysicalPad
from .eda import Document, Record, bad_record, compound_id
from .geometry import EPS, Path2, Shape, close_ring, eda_paths, edges, extent, number, on_board


@dataclass(frozen=True, slots=True)
class ThermalCheck:
    pad: PhysicalPad
    layer: int
    pour: str
    reason: str | None
    mode: str | None


def _object(value) -> dict:
    return value if isinstance(value, dict) else {}


def matches_ground(net: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatchcase(net.upper(), pattern.upper()) for pattern in patterns)


def is_copper_layer(layer) -> bool:
    return type(layer) is int and (layer in (1, 2) or 15 <= layer <= 46)


def _touches(shape: Shape, rings: tuple[Path2, ...]) -> bool:
    x0, y0, x1, y1 = shape.bounds()
    a, b, c, d = extent(p for ring in rings for p in ring)
    return (x0 <= c and a <= x1 and y0 <= d and b <= y1
            and (any(on_board(p, rings) for p in shape.points)
                 or any(shape.gap(Shape((u, v))) <= EPS for ring in rings for u, v in edges(ring))))


class _CopperRules:
    def __init__(self, pcb: Document):
        self.named: dict[str, Record] = {}
        self.selected: dict[tuple[str, str], str] = {}
        self.classes: dict[str, str] = {}
        self.regions: list[tuple[int, Record, str]] = []
        defaults = []
        for row in pcb.active():
            ident = compound_id(row.id)
            if (row.kind == "RULE" and ident and len(ident) >= 3 and ident[1] == "COPPER"
                    and isinstance(ident[2], str)):
                self.named[ident[2]] = row
                if row.body.get("ruleState") in ("DEFAULT", 1):
                    defaults.append(row)
            elif row.kind == "RULE_SELECTOR" and ident and len(ident) > 1:
                selector = ident[1]
                rule = _object(row.body.get("ruleKeyValue")).get("COPPER")
                if isinstance(rule, list) and rule:
                    rule = rule[0]
                if (isinstance(selector, list) and len(selector) == 2
                        and all(isinstance(value, str) for value in selector)
                        and isinstance(rule, str) and rule):
                    self.selected[tuple(selector)] = rule
                    if selector[0] == "REGION":
                        region = pcb.records.get(selector[1])
                        if region and region.kind == "REGION" and region.body is not None:
                            order = row.body.get("ruleOrder")
                            self.regions.append((order if type(order) is int else 2, region, rule))
            elif row.kind == "NET" and isinstance(row.body.get("netType"), str):
                name = ident[1] if ident and len(ident) == 2 else row.id
                if isinstance(name, str):
                    self.classes[name] = row.body["netType"]
        self.regions.sort(key=lambda item: (item[0], item[1].line))
        self.default = min(defaults, key=lambda row: (row.ticket, row.line), default=None)

    def for_pad(self, pad: PhysicalPad, pour: Record, layer: int) -> dict:
        rule_name = self.selected.get(("POUR", pour.id))
        if rule_name is None:
            for _, region, name in self.regions:
                if region.body.get("layerId") not in (None, layer, MULTI):
                    continue
                rings = tuple(close_ring(ring) for ring in eda_paths(region.body.get("path")))
                if on_board(pad.center, rings):
                    rule_name = name
                    break
        if rule_name is None:
            rule_name = (self.selected.get(("NET", pad.net))
                         or self.selected.get(("NET_CLASS", self.classes.get(pad.net, ""))))
        record = self.named.get(rule_name) if rule_name else self.default
        if record is None:
            return {}
        ctx = _object(record.body.get("ruleContext"))
        options = _object(ctx.get("mulPad" if pad.layer == MULTI else "sglPad")).get("content")
        if not isinstance(options, list) or not options:
            return {}
        rows = [_object(option) for option in options]
        # Like the width/spacing tables, a single row applies when not split by layer.
        return (next((option for option in rows if option.get("layerId") == layer), None)
                or next((option for option in rows if option.get("layerId") in (None, 0, -1, MULTI)), None)
                or (rows[0] if len(rows) == 1 else {}))


def _thermal_status(pad: PhysicalPad, inherited: dict) -> tuple[str | None, str | None]:
    prop = pad.row.body
    own = prop.get("connectMode")
    custom = own not in (None, "", "DEFAULT", "GENERAL", "RULE")
    mode = own if custom else inherited.get("connType")
    if mode == "DIRECT":
        return mode, "实际设置为直连"
    if mode in ("NONE", "NO", "NO_CONNECT"):
        return mode, "实际设置为不连接"
    if mode != "DIVERGENCE":
        return None, "找不到可确认的十字热隔离规则"
    gap = prop.get("spokeSpace") if custom else None
    if gap is None:
        gap = inherited.get("spoSpac")
    if gap is None or number(gap, "发散间距") <= 0:
        return mode, "十字热隔离的发散间距缺失或不大于 0"
    width = prop.get("spokeWidth") if custom else None
    if width is None:
        width = inherited.get("spoWidth")
    # A width of zero asks EasyEDA to derive width from the pad.
    if width is None or number(width, "发散线宽") < 0:
        return mode, "十字热隔离的发散线宽缺失或无效"
    return mode, None


def thermal_checks(board: GeometryBoard, path: Path, ground_nets: tuple[str, ...]):
    if not ground_nets:
        return
    gaps = _CopperRules(board.doc)
    pours: dict[str, list[tuple[Record, int, tuple[Path2, ...]]]] = {}
    for row in board.doc.active("POUR"):
        net, layer = row.body.get("netName"), row.body.get("layerId")
        if not isinstance(net, str) or not matches_ground(net, ground_nets):
            continue
        if not is_copper_layer(layer):
            raise bad_record(path, row.line, "GND 铺铜记录没有有效的铜层")
        try:
            rings = tuple(close_ring(ring) for ring in eda_paths(row.body.get("path")))
            if any(len(ring) < 4 for ring in rings):
                raise ValueError("铺铜轮廓不是区域")
        except ValueError as exc:
            raise bad_record(path, row.line, str(exc)) from exc
        pours.setdefault(net, []).append((row, layer, rings))

    for pad in board.pads:
        if pad.copper is None or (pad.drill and pad.drill.kind == "NPTH"):
            continue
        unused = pad.row.body.get("unusedInnerLayers")
        unused = unused if isinstance(unused, list) else []
        for pour, layer, rings in pours.get(pad.net, ()):
            if not (pad.layer in (MULTI, layer) and layer not in unused and _touches(pad.copper, rings)):
                continue
            try:
                mode, reason = _thermal_status(pad, gaps.for_pad(pad, pour, layer))
            except ValueError as exc:
                raise bad_record(path, pad.row.line, str(exc)) from exc
            yield ThermalCheck(pad, layer, pour.id, reason, mode)
