"""Offline physical copper connectivity, clearance, high-speed pair and PDN checks."""

from collections import defaultdict
from dataclasses import asdict, dataclass, fields
from fnmatch import fnmatchcase
from itertools import combinations
from math import ceil, dist, floor
from pathlib import Path
import tomllib

from .board import BOTTOM, MULTI, TOP, GeometryBoard, PhysicalPad, _Placement, _primitive_paths, read_geometry
from .dfm import Issue
from .eda import Document, InputError, bad_record
from .geometry import (
    EPS, MILS, Path2, Point, Shape, close_ring, eda_paths, edges, extent, number, on_board,
    point_segment, segment_distance,
)
from .thermal import _touches, is_copper_layer, matches_ground

CELL_MM = 2.0
SAMPLE_STEP_MM = 0.20


@dataclass(frozen=True, slots=True)
class DiffPairRule:
    name: str
    positive: str
    negative: str
    max_skew_mm: float = 1.0
    group: str = ""
    receiver: str = ""
    terminator: str = ""
    max_vias_per_leg: int | None = None
    max_termination_mm: float | None = None
    min_ground_coverage: float | None = None
    min_any_ground_coverage: float | None = None
    max_return_via_mm: float | None = None
    require_via_symmetry: bool = True
    require_layer_symmetry: bool = True


@dataclass(frozen=True, slots=True)
class BusRule:
    name: str
    reference: str
    max_skew_mm: float | None = None


@dataclass(frozen=True, slots=True)
class RailRule:
    net: str
    endpoints: tuple[str, ...] = ()
    min_width_mm: float | None = None
    target_width_mm: float | None = None
    max_narrow_mm: float | None = None


@dataclass(frozen=True, slots=True)
class DecouplingRule:
    ic: str
    nets: tuple[str, ...]
    max_power_mm: float = 4.0
    max_return_mm: float | None = None
    capacitor_prefix: str = "C"


@dataclass(frozen=True, slots=True)
class CopperRules:
    min_clearance_mm: float = 0.15
    min_track_width_mm: float = 0.127
    ground_nets: tuple[str, ...] = ("GND",)
    reference_lateral_mm: float = 0.35
    allow_unrouted: bool = False
    check_orphan_copper: bool = True
    check_dangling_vias: bool = True
    min_silk_pad_mm: float = 0.0
    check_silk_vias: bool = False
    diff_pairs: tuple[DiffPairRule, ...] = ()
    buses: tuple[BusRule, ...] = ()
    rails: tuple[RailRule, ...] = ()
    decoupling: tuple[DecouplingRule, ...] = ()


@dataclass(frozen=True, slots=True)
class OpenLink:
    net: str
    source: str
    target: str
    distance_mm: float


@dataclass(frozen=True, slots=True)
class DiffPairResult:
    name: str
    positive: str
    negative: str
    group: str
    connected: bool
    positive_mm: float
    negative_mm: float
    skew_mm: float
    vs_reference_mm: float | None
    vias_positive: int
    vias_negative: int
    layers_positive: tuple[int, ...]
    layers_negative: tuple[int, ...]
    termination_mm: float | None
    adjacent_ground_coverage: float
    any_ground_coverage: float
    return_via_mm: float
    passed: bool


@dataclass(frozen=True, slots=True)
class RailResult:
    net: str
    connected: bool
    segments: int
    total_mm: float
    min_width_mm: float | None
    narrow_mm: float
    length_by_width_mm: dict[str, float]
    passed: bool


@dataclass(frozen=True, slots=True)
class DecouplingPinResult:
    pin: str
    net: str
    capacitor: str | None
    power_mm: float | None
    return_mm: float | None
    passed: bool


@dataclass(frozen=True, slots=True)
class CopperReport:
    pcb: str
    stack_layers: tuple[int, ...]
    pads: int
    segments: int
    vias: int
    pours: int
    connected_nets: int
    single_pad_nets: int
    open_nets: tuple[str, ...]
    open_links: tuple[OpenLink, ...]
    diff_pairs: tuple[DiffPairResult, ...]
    rails: tuple[RailResult, ...]
    decoupling: tuple[DecouplingPinResult, ...]
    issues: tuple[Issue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues

    def as_json(self) -> dict:
        return {"ok": self.ok, **asdict(self)}


@dataclass(frozen=True, slots=True)
class _Item:
    kind: str
    label: str
    comp_ref: str
    net: str
    layers: tuple[int, ...]
    shape: Shape
    bounds: tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class _Pour:
    id: str
    net: str
    layer: int
    rings: tuple[Path2, ...]
    bounds: tuple[float, float, float, float]


class _DSU:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, i: int) -> int:
        p = self.parent
        while p[i] != i:
            p[i] = p[p[i]]
            i = p[i]
        return i

    def union(self, i: int, j: int) -> bool:
        ri, rj = self.find(i), self.find(j)
        if ri == rj:
            return False
        self.parent[ri] = rj
        return True


def _nonneg(value, key: str) -> float:
    v = number(value, key)
    if v < 0:
        raise ValueError(f"{key} 不能为负数")
    return v


def _ratio(value, key: str) -> float:
    v = number(value, key)
    if not 0.0 <= v <= 1.0:
        raise ValueError(f"{key} 必须在 0 到 1 之间")
    return v


def _nonempty_str(value, key: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{key} 必须为非空字符串")
    return value


def _parse_diff_pairs(raw) -> tuple[DiffPairRule, ...]:
    if not isinstance(raw, list):
        raise ValueError("diff_pairs 应使用 [[copper.diff_pairs]]")
    allowed = {f.name for f in fields(DiffPairRule)}
    seen_names: set[str] = set()
    seen_nets: set[str] = set()
    out: list[DiffPairRule] = []
    for row in raw:
        if not isinstance(row, dict):
            raise ValueError("diff_pairs 条目必须为表")
        unknown = row.keys() - allowed
        if unknown:
            raise ValueError(f"diff_pairs 含未知字段 {', '.join(sorted(unknown))}")
        for req in ("name", "positive", "negative"):
            if req not in row:
                raise ValueError(f"diff_pairs 缺少 {req}")
        name = _nonempty_str(row["name"], "name")
        pos = _nonempty_str(row["positive"], "positive")
        neg = _nonempty_str(row["negative"], "negative")
        if pos == neg:
            raise ValueError(f"{name} 的正负网络不能相同")
        if name in seen_names:
            raise ValueError(f"差分对名称重复：{name}")
        if pos in seen_nets or neg in seen_nets:
            raise ValueError(f"差分对网络重复绑定：{name}")
        seen_names.add(name)
        seen_nets.update((pos, neg))
        kw: dict = {"name": name, "positive": pos, "negative": neg}
        for k in ("group", "receiver", "terminator"):
            if k in row:
                kw[k] = _nonempty_str(row[k], k)
        for k in ("max_skew_mm", "max_termination_mm", "max_return_via_mm"):
            if k in row:
                kw[k] = _nonneg(row[k], k)
        for k in ("min_ground_coverage", "min_any_ground_coverage"):
            if k in row:
                kw[k] = _ratio(row[k], k)
        if "max_vias_per_leg" in row:
            v = row["max_vias_per_leg"]
            if type(v) is not int or v < 0:
                raise ValueError("max_vias_per_leg 必须为非负整数")
            kw["max_vias_per_leg"] = v
        for k in ("require_via_symmetry", "require_layer_symmetry"):
            if k in row:
                if type(row[k]) is not bool:
                    raise ValueError(f"{k} 必须为布尔值")
                kw[k] = row[k]
        out.append(DiffPairRule(**kw))
    return tuple(out)


def _parse_buses(raw, pairs: tuple[DiffPairRule, ...]) -> tuple[BusRule, ...]:
    if not isinstance(raw, list):
        raise ValueError("buses 应使用 [[copper.buses]]")
    allowed = {f.name for f in fields(BusRule)}
    by_name = {p.name: p for p in pairs}
    seen: set[str] = set()
    out: list[BusRule] = []
    for row in raw:
        if not isinstance(row, dict):
            raise ValueError("buses 条目必须为表")
        unknown = row.keys() - allowed
        if unknown:
            raise ValueError(f"buses 含未知字段 {', '.join(sorted(unknown))}")
        if "name" not in row or "reference" not in row:
            raise ValueError("buses 需填写 name 和 reference")
        name = _nonempty_str(row["name"], "bus.name")
        ref = _nonempty_str(row["reference"], "bus.reference")
        if name in seen:
            raise ValueError(f"总线组名称重复：{name}")
        if ref not in by_name or by_name[ref].group != name:
            raise ValueError(f"总线 {name} 的参考差分对 {ref} 不在该组中")
        seen.add(name)
        max_skew = _nonneg(row["max_skew_mm"], "bus.max_skew_mm") if "max_skew_mm" in row else None
        out.append(BusRule(name=name, reference=ref, max_skew_mm=max_skew))
    return tuple(out)


def _parse_rails(raw) -> tuple[RailRule, ...]:
    if not isinstance(raw, list):
        raise ValueError("rails 应使用 [[copper.rails]]")
    allowed = {f.name for f in fields(RailRule)}
    seen: set[str] = set()
    out: list[RailRule] = []
    for row in raw:
        if not isinstance(row, dict):
            raise ValueError("rails 条目必须为表")
        unknown = row.keys() - allowed
        if unknown:
            raise ValueError(f"rails 含未知字段 {', '.join(sorted(unknown))}")
        if "net" not in row:
            raise ValueError("rails 缺少 net")
        net = _nonempty_str(row["net"], "rail.net")
        if net in seen:
            raise ValueError(f"电源网规则重复：{net}")
        seen.add(net)
        kw: dict = {"net": net}
        if "endpoints" in row:
            eps = row["endpoints"]
            if not isinstance(eps, list) or not all(isinstance(x, str) and "." in x for x in eps):
                raise ValueError(f"{net} 的 endpoints 必须是 '位号.脚号' 数组")
            kw["endpoints"] = tuple(eps)
        for k in ("min_width_mm", "target_width_mm", "max_narrow_mm"):
            if k in row:
                kw[k] = _nonneg(row[k], k)
        if kw.get("max_narrow_mm") is not None and kw.get("target_width_mm") is None:
            raise ValueError(f"{net} 设置 max_narrow_mm 时需同时指定 target_width_mm")
        out.append(RailRule(**kw))
    return tuple(out)


def _parse_decoupling(raw) -> tuple[DecouplingRule, ...]:
    if not isinstance(raw, list):
        raise ValueError("decoupling 应使用 [[copper.decoupling]]")
    allowed = {f.name for f in fields(DecouplingRule)}
    seen: set[str] = set()
    out: list[DecouplingRule] = []
    for row in raw:
        if not isinstance(row, dict):
            raise ValueError("decoupling 条目必须为表")
        unknown = row.keys() - allowed
        if unknown:
            raise ValueError(f"decoupling 含未知字段 {', '.join(sorted(unknown))}")
        if "ic" not in row or "nets" not in row:
            raise ValueError("decoupling 需填写 ic 和 nets")
        ic = _nonempty_str(row["ic"], "decoupling.ic")
        if ic in seen:
            raise ValueError(f"decoupling 芯片重复：{ic}")
        seen.add(ic)
        nets = row["nets"]
        if not isinstance(nets, list) or not nets or not all(isinstance(n, str) and n.strip() for n in nets):
            raise ValueError(f"{ic} 的 nets 必须为非空字符串数组")
        kw: dict = {"ic": ic, "nets": tuple(nets)}
        if "max_power_mm" in row:
            kw["max_power_mm"] = _nonneg(row["max_power_mm"], "max_power_mm")
        if "max_return_mm" in row:
            kw["max_return_mm"] = _nonneg(row["max_return_mm"], "max_return_mm")
        if "capacitor_prefix" in row:
            kw["capacitor_prefix"] = _nonempty_str(row["capacitor_prefix"], "capacitor_prefix")
        out.append(DecouplingRule(**kw))
    return tuple(out)


def read_copper_rules(path: Path | None) -> CopperRules:
    if path is None:
        return CopperRules()
    try:
        cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        section = cfg.get("copper")
        if not isinstance(section, dict) or set(cfg) != {"copper"}:
            raise ValueError("规则文件须有且仅有 [copper] 表")
        allowed = {f.name for f in fields(CopperRules)}
        unknown = section.keys() - allowed
        if unknown:
            raise ValueError(f"未知规则 {', '.join(sorted(unknown))}")
        kw: dict = {}
        for k in ("min_clearance_mm", "min_track_width_mm", "reference_lateral_mm", "min_silk_pad_mm"):
            if k in section:
                kw[k] = _nonneg(section[k], k)
        for k in ("allow_unrouted", "check_orphan_copper", "check_dangling_vias", "check_silk_vias"):
            if k in section:
                if type(section[k]) is not bool:
                    raise ValueError(f"{k} 必须为布尔值")
                kw[k] = section[k]
        if "ground_nets" in section:
            gn = section["ground_nets"]
            if not isinstance(gn, list) or not all(isinstance(n, str) and n.strip() for n in gn):
                raise ValueError("ground_nets 必须为非空字符串数组")
            kw["ground_nets"] = tuple(gn)
        pairs = _parse_diff_pairs(section["diff_pairs"]) if "diff_pairs" in section else ()
        buses = _parse_buses(section["buses"], pairs) if "buses" in section else ()
        rails = _parse_rails(section["rails"]) if "rails" in section else ()
        decoupling = _parse_decoupling(section["decoupling"]) if "decoupling" in section else ()
        kw.update(diff_pairs=pairs, buses=buses, rails=rails, decoupling=decoupling)
        return CopperRules(**kw)
    except (ValueError, UnicodeError) as exc:
        raise InputError(f"{path} 的铜面检查规则无效：{exc}") from exc


def copper_stack(pcb: Document) -> tuple[int, ...]:
    declared = {
        row.body.get("layerId")
        for row in pcb.active("LAYER")
        if is_copper_layer(row.body.get("layerId")) and row.body.get("use", True) is not False
    }
    used = set()
    for row in pcb.active():
        lid = row.body.get("layerId") if isinstance(row.body, dict) else None
        if is_copper_layer(lid):
            used.add(lid)
    active = declared | used | {TOP, BOTTOM}
    inners = sorted(layer for layer in active if 15 <= layer <= 46)
    ordered = [TOP, *inners, BOTTOM]
    return tuple(layer for layer in ordered if layer in active)


def _adjacent_map(stack: tuple[int, ...]) -> dict[int, tuple[int, ...]]:
    out: dict[int, tuple[int, ...]] = {}
    n = len(stack)
    for i, layer in enumerate(stack):
        neighbors = []
        if i > 0:
            neighbors.append(stack[i - 1])
        if i + 1 < n:
            neighbors.append(stack[i + 1])
        out[layer] = tuple(neighbors)
    return out


def _fast_gap(a: Shape, b: Shape) -> float:
    pa, pb = a.points, b.points
    la, lb = len(pa), len(pb)
    if la <= 2 and lb <= 2:
        if la == 1 and lb == 1:
            d = dist(pa[0], pb[0])
        elif la == 1:
            d = point_segment(pa[0], pb[0], pb[-1])
        elif lb == 1:
            d = point_segment(pb[0], pa[0], pa[-1])
        else:
            d = segment_distance(pa[0], pa[-1], pb[0], pb[-1])
        return max(0.0, d - a.radius - b.radius)
    return a.gap(b)


def _point_shape_gap(pt: Point, s: Shape) -> float:
    pts = s.points
    if len(pts) == 1:
        return max(0.0, dist(pt, pts[0]) - s.radius)
    if len(pts) == 2:
        return max(0.0, point_segment(pt, pts[0], pts[1]) - s.radius)
    return s.gap(Shape((pt,), 0.0))


def _cells(bounds: tuple[float, float, float, float], margin: float = 0.0, cell: float = CELL_MM):
    x0, y0, x1, y1 = bounds
    for gx in range(floor((x0 - margin) / cell), floor((x1 + margin) / cell) + 1):
        for gy in range(floor((y0 - margin) / cell), floor((y1 + margin) / cell) + 1):
            yield gx, gy


def _loc(pt: Point) -> Point:
    return round(pt[0], 6), round(pt[1], 6)


def _silk_shapes(board: GeometryBoard) -> list[tuple[int, str, Shape]]:
    """Extract active Top/Bottom silkscreen strokes, respecting layerIdReplacements."""
    pcb = board.doc
    fp_attrs: dict[str, str] = {}
    comp_rows: dict[str, dict] = {}
    refs: dict[str, str] = {}
    for row in pcb.active():
        if row.kind == "COMPONENT":
            comp_rows[row.id] = row.body
        elif row.kind == "ATTR" and isinstance(row.body, dict):
            pid, key, val = row.body.get("parentId"), row.body.get("key"), row.body.get("value")
            if isinstance(pid, str) and isinstance(val, str):
                if key == "Footprint":
                    fp_attrs[pid] = val
                elif key == "Designator":
                    refs[pid] = val
    by_ref = {refs[cid]: (cid, body) for cid, body in comp_rows.items() if cid in refs}
    # Re-read embedded footprints from the PCB file ONLY when silk check is requested.
    from .eda import read_documents
    _, docs = read_documents(board.path.read_text(encoding="utf-8-sig"), board.path)

    strokes: list[tuple[int, str, Shape]] = []
    for comp in board.components:
        pair = by_ref.get(comp.ref)
        if not pair:
            continue
        cid, raw_comp = pair
        repl = raw_comp.get("layerIdReplacements")
        repl = repl if isinstance(repl, dict) else {}
        fp = docs.get(("FOOTPRINT", fp_attrs.get(cid, "")))
        if fp is None or fp.deleted:
            continue
        canvas = next(fp.active("CANVAS"), None)
        anchor = (
            (number(canvas.body.get("originX") or 0) * MILS, number(canvas.body.get("originY") or 0) * MILS)
            if canvas else (0.0, 0.0)
        )
        place = _Placement(comp.center, comp.angle, comp.side == BOTTOM, anchor)
        for obj in fp.active():
            if obj.kind not in {"LINE", "ARC", "CARC", "POLY"}:
                continue
            lid = obj.body.get("layerId")
            if lid not in (3, 4):
                continue
            mapped = repl.get(str(lid), lid)
            if mapped not in (3, 4):
                continue
            board_silk = (4 if mapped == 3 else 3) if comp.side == BOTTOM else mapped
            copper_side = TOP if board_silk == 3 else BOTTOM
            w = number(obj.body.get("width") or 0) * MILS
            for path in _primitive_paths(obj):
                pts = tuple(place.apply(p) for p in path)
                for a, b in edges(pts):
                    if dist(a, b) > EPS:
                        strokes.append((copper_side, comp.ref, Shape((a, b), w / 2)))
    for row in pcb.active():
        if row.kind not in {"LINE", "ARC", "CARC", "POLY"}:
            continue
        lid = row.body.get("layerId")
        if lid not in (3, 4):
            continue
        copper_side = TOP if lid == 3 else BOTTOM
        w = number(row.body.get("width") or 0) * MILS
        for path in _primitive_paths(row):
            for a, b in edges(path):
                if dist(a, b) > EPS:
                    strokes.append((copper_side, f"SILK:{row.id}", Shape((a, b), w / 2)))
    return strokes


def check_copper(
    source: Path | GeometryBoard,
    board_name: str | None = None,
    rules: CopperRules | None = None,
) -> CopperReport:
    rules = rules or CopperRules()
    board = source if isinstance(source, GeometryBoard) else read_geometry(source, board_name)
    pcb = board.doc
    stack = copper_stack(pcb)
    stack_set = set(stack)
    adj_map = _adjacent_map(stack)

    items: list[_Item] = []
    pad_indices: dict[int, PhysicalPad] = {}
    tracks_by_net: dict[str, list[tuple[int, Point, Point, float, float, str]]] = defaultdict(list)
    vias_by_net: dict[str, list[tuple[Point, tuple[int, ...], int, str]]] = defaultdict(list)
    pours: list[_Pour] = []
    pour_item_idx: list[int] = []
    issues: list[Issue] = []

    # 1. Collect pads
    for pad in board.pads:
        if pad.copper is None or (pad.drill is not None and pad.drill.kind == "NPTH"):
            continue
        unused = pad.row.body.get("unusedInnerLayers")
        unused_set = {x for x in unused if type(x) is int} if isinstance(unused, list) else set()
        if pad.layer == MULTI or (pad.drill is not None and pad.drill.kind == "PTH"):
            layers = tuple(l for l in stack if l not in unused_set)
        elif pad.layer in stack_set:
            layers = (pad.layer,)
        else:
            continue
        comp_ref = pad.label.split(".", 1)[0] if "." in pad.label else ""
        idx = len(items)
        pad_indices[idx] = pad
        items.append(_Item("pad", pad.label or f"PAD:{pad.row.id}", comp_ref, pad.net or "",
                           layers, pad.copper, pad.copper.bounds()))
    pad_count = len(items)

    # 2. Collect track segments (LINE, ARC, CARC)
    n_segments = 0
    for row in pcb.active():
        if row.kind not in {"LINE", "ARC", "CARC"}:
            continue
        v = row.body
        layer = v.get("layerId")
        if not is_copper_layer(layer) or layer not in stack_set:
            continue
        try:
            width = number(v.get("width", 0), "走线宽度") * MILS
            paths = _primitive_paths(row)
        except ValueError as exc:
            raise bad_record(board.path, row.line, str(exc)) from exc
        net = v.get("netName") if isinstance(v.get("netName"), str) else ""
        for path in paths:
            for a, b in edges(path):
                seg_len = dist(a, b)
                if seg_len <= EPS:
                    continue
                n_segments += 1
                if rules.min_track_width_mm > 0 and width + 1e-6 < rules.min_track_width_mm:
                    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                    issues.append(Issue(
                        "MIN_TRACK_WIDTH", net or f"LINE:{row.id}", "走线宽度小于规则下限",
                        _loc(mid), None, round(width, 6), rules.min_track_width_mm, layer,
                    ))
                shp = Shape((a, b), width / 2)
                items.append(_Item("track", f"TRACK:{row.id}", "", net, (layer,), shp, shp.bounds()))
                if net:
                    tracks_by_net[net].append((layer, a, b, width, seg_len, row.id))

    # 3. Collect vias
    via_items: list[tuple[int, str, Point, tuple[int, ...], str]] = []
    for row in pcb.active("VIA"):
        v = row.body
        try:
            center = (number(v.get("centerX", 0), "VIA X") * MILS,
                      number(v.get("centerY", 0), "VIA Y") * MILS)
            diam = number(v.get("viaDiameter", 0), "VIA 外径") * MILS
        except ValueError as exc:
            raise bad_record(board.path, row.line, str(exc)) from exc
        net = v.get("netName") if isinstance(v.get("netName"), str) else ""
        unused = v.get("unusedInnerLayers")
        unused_set = {x for x in unused if type(x) is int} if isinstance(unused, list) else set()
        layers = tuple(l for l in stack if l not in unused_set)
        shp = Shape((center,), diam / 2)
        idx = len(items)
        items.append(_Item("via", f"VIA:{row.id}", "", net, layers, shp, shp.bounds()))
        via_items.append((idx, net, center, layers, row.id))
        if net:
            vias_by_net[net].append((center, layers, idx, row.id))

    # 4. Collect copper pours (for connectivity & reference-plane backing)
    for row in pcb.active("POUR"):
        v = row.body
        layer = v.get("layerId")
        net = v.get("netName") if isinstance(v.get("netName"), str) else ""
        if not is_copper_layer(layer) or layer not in stack_set:
            continue
        try:
            rings = tuple(close_ring(r) for r in eda_paths(v.get("path")))
            if any(len(r) < 4 for r in rings):
                raise ValueError("铺铜轮廓不是闭合区域")
        except ValueError as exc:
            raise bad_record(board.path, row.line, str(exc)) from exc
        bnds = extent(pt for ring in rings for pt in ring)
        pours.append(_Pour(row.id, net, layer, rings, bnds))
        idx = len(items)
        pour_item_idx.append(idx)
        items.append(_Item("pour", f"POUR:{row.id}", "", net, (layer,), Shape(rings[0], 0.0), bnds))

    # 5. Spatial index per layer for physical items (excluding pours)
    non_pour_count = len(items) - len(pours)
    grid: dict[int, dict[tuple[int, int], list[int]]] = {layer: defaultdict(list) for layer in stack}
    for idx in range(non_pour_count):
        it = items[idx]
        for layer in it.layers:
            g_layer = grid[layer]
            for cell in _cells(it.bounds):
                g_layer[cell].append(idx)

    dsu = _DSU(len(items))
    via_touched_layers: dict[int, set[int]] = {idx: set() for idx, *_ in via_items}
    clearance = rules.min_clearance_mm
    worst_clearance: dict[tuple[str, str, int], tuple[float, Point, str, str]] = {}

    for layer in stack:
        seen_pairs: set[tuple[int, int]] = set()
        for bucket in grid[layer].values():
            if len(bucket) < 2:
                continue
            for a_pos in range(len(bucket)):
                i = bucket[a_pos]
                ia = items[i]
                ax0, ay0, ax1, ay1 = ia.bounds
                for b_pos in range(a_pos + 1, len(bucket)):
                    j = bucket[b_pos]
                    pair = (i, j) if i < j else (j, i)
                    if pair in seen_pairs:
                        continue
                    seen_pairs.add(pair)
                    ib = items[j]
                    bx0, by0, bx1, by1 = ib.bounds
                    same_net = bool(ia.net and ia.net == ib.net)
                    limit = 0.0 if same_net else clearance
                    if ax0 > bx1 + limit + EPS or bx0 > ax1 + limit + EPS:
                        continue
                    if ay0 > by1 + limit + EPS or by0 > ay1 + limit + EPS:
                        continue
                    if not same_net:
                        if not ia.net and not ib.net:
                            continue
                        if ia.kind == "pad" and ib.kind == "pad" and ia.comp_ref and ia.comp_ref == ib.comp_ref:
                            continue
                    gap = _fast_gap(ia.shape, ib.shape)
                    if same_net:
                        if gap <= 1e-4:
                            dsu.union(i, j)
                            if i in via_touched_layers and ib.kind != "via":
                                via_touched_layers[i].add(layer)
                            if j in via_touched_layers and ia.kind != "via":
                                via_touched_layers[j].add(layer)
                    elif clearance > 0 and gap + 1e-5 < clearance:
                        sa = ia.label if ia.kind == "pad" else (ia.net or ia.label)
                        sb = ib.label if ib.kind == "pad" else (ib.net or ib.label)
                        key = (min(sa, sb), max(sa, sb), layer)
                        cx = (max(ax0, bx0) + min(ax1, bx1)) / 2
                        cy = (max(ay0, by0) + min(ay1, by1)) / 2
                        prev = worst_clearance.get(key)
                        if prev is None or gap < prev[0]:
                            worst_clearance[key] = (gap, (cx, cy), sa, sb)

    # Connect same-net items to pours
    for p_info, p_idx in zip(pours, pour_item_idx):
        if not p_info.net:
            continue
        px0, py0, px1, py1 = p_info.bounds
        candidates = {
            idx
            for cell in _cells(p_info.bounds)
            for idx in grid[p_info.layer].get(cell, ())
        }
        for idx in candidates:
            it = items[idx]
            if it.net != p_info.net:
                continue
            if it.kind == "pad":
                mode = pad_indices[idx].row.body.get("connectMode")
                if mode in ("NONE", "NO", "NO_CONNECT"):
                    continue
            ix0, iy0, ix1, iy1 = it.bounds
            if ix0 > px1 or px0 > ix1 or iy0 > py1 or py0 > iy1:
                continue
            if _touches(it.shape, p_info.rings):
                dsu.union(idx, p_idx)
                if idx in via_touched_layers:
                    via_touched_layers[idx].add(p_info.layer)

    for (_, _, layer), (gap, pt, sa, sb) in sorted(worst_clearance.items()):
        issues.append(Issue(
            "COPPER_CLEARANCE", sa, "异网铜间距不足",
            _loc(pt), sb, round(gap, 6), clearance, layer,
        ))

    # 6. Pad islands, open nets, orphan copper, and dangling vias
    pad_groups: dict[str, list[tuple[int, PhysicalPad]]] = defaultdict(list)
    roots_with_pads: set[int] = set()
    for idx, pad in pad_indices.items():
        root = dsu.find(idx)
        roots_with_pads.add(root)
        if pad.net:
            pad_groups[pad.net].append((root, pad))

    if rules.check_orphan_copper:
        seen_orphans: set[int] = set()
        for idx in range(pad_count, non_pour_count):
            it = items[idx]
            root = dsu.find(idx)
            if root not in roots_with_pads and root not in seen_orphans:
                seen_orphans.add(root)
                x0, y0, x1, y1 = it.bounds
                issues.append(Issue(
                    "ORPHAN_COPPER", it.net or it.label, "孤立铜段或过孔未连接任何焊盘",
                    _loc(((x0 + x1) / 2, (y0 + y1) / 2)), None, None, None, it.layers[0],
                ))

    if rules.check_dangling_vias:
        for idx, net, center, _, vid in via_items:
            if dsu.find(idx) in roots_with_pads and len(via_touched_layers[idx]) < 2:
                issues.append(Issue(
                    "DANGLING_VIA", net or f"VIA:{vid}", "过孔连接的铜层少于两层",
                    _loc(center), None, float(len(via_touched_layers[idx])), 2.0, None,
                ))

    open_links: list[OpenLink] = []
    open_nets: list[str] = []
    single_pad_nets = 0
    connected_nets = 0
    for net, arr in sorted(pad_groups.items()):
        if len(arr) == 1:
            single_pad_nets += 1
            continue
        island_ids = {root: k for k, root in enumerate(sorted({r for r, _ in arr}))}
        if len(island_ids) == 1:
            connected_nets += 1
            continue
        open_nets.append(net)
        sub_dsu = _DSU(len(island_ids))
        candidates = sorted(
            (dist(p.center, q.center), i, j)
            for (i, (ra, p)), (j, (rb, q)) in combinations(enumerate(arr), 2)
            if ra != rb
        )
        for d_mm, i, j in candidates:
            ra, p = arr[i]
            rb, q = arr[j]
            if sub_dsu.union(island_ids[ra], island_ids[rb]):
                link = OpenLink(net, p.label, q.label, round(d_mm, 4))
                open_links.append(link)
                if not rules.allow_unrouted:
                    issues.append(Issue(
                        "OPEN_NET", p.label, f"网络 {net} 未连通",
                        _loc(p.center), q.label, round(d_mm, 6), None, None,
                    ))

    # 7. Optional silkscreen-to-pad / via check
    if rules.min_silk_pad_mm > 0:
        silk_limit = rules.min_silk_pad_mm
        strokes = _silk_shapes(board)
        worst_silk: dict[tuple[str, str, int], tuple[float, Point]] = {}
        for side, silk_owner, stroke in strokes:
            sx0, sy0, sx1, sy1 = stroke.bounds()
            checked: set[int] = set()
            for cell in _cells((sx0, sy0, sx1, sy1), margin=silk_limit):
                for idx in grid.get(side, {}).get(cell, ()):
                    if idx in checked:
                        continue
                    checked.add(idx)
                    it = items[idx]
                    if it.kind == "track" or (it.kind == "via" and not rules.check_silk_vias):
                        continue
                    ix0, iy0, ix1, iy1 = it.bounds
                    if sx0 > ix1 + silk_limit or ix0 > sx1 + silk_limit:
                        continue
                    if sy0 > iy1 + silk_limit or iy0 > sy1 + silk_limit:
                        continue
                    gap = _fast_gap(stroke, it.shape)
                    if gap + 1e-5 < silk_limit:
                        key = (silk_owner, it.label, side)
                        prev = worst_silk.get(key)
                        if prev is None or gap < prev[0]:
                            worst_silk[key] = (gap, ((sx0 + sx1) / 2, (sy0 + sy1) / 2))
        for (owner, target, side), (gap, pt) in sorted(worst_silk.items()):
            issues.append(Issue(
                "SILK_PAD_CLEARANCE", owner, "丝印侵入焊盘或安全间距不足",
                _loc(pt), target, round(gap, 6), silk_limit, side,
            ))

    # 8. Ground spatial index for high-speed return-path & reference-plane checks
    gnd_grid: dict[int, dict[tuple[int, int], list[Shape]]] = {layer: defaultdict(list) for layer in stack}
    gnd_pours: dict[int, list[_Pour]] = {layer: [] for layer in stack}
    gnd_return_points: list[Point] = []
    if rules.diff_pairs and rules.ground_nets:
        for idx in range(non_pour_count):
            it = items[idx]
            if not it.net or not matches_ground(it.net, rules.ground_nets):
                continue
            for layer in it.layers:
                for cell in _cells(it.bounds):
                    gnd_grid[layer][cell].append(it.shape)
            if it.kind == "via":
                gnd_return_points.append(it.shape.points[0])
            elif it.kind == "pad" and len(it.layers) >= 2:
                gnd_return_points.append(pad_indices[idx].center)
        for p_info in pours:
            if p_info.net and matches_ground(p_info.net, rules.ground_nets):
                gnd_pours[p_info.layer].append(p_info)

    def _backed_on_layer(pt: Point, ref_layer: int, lateral: float) -> bool:
        for p_info in gnd_pours[ref_layer]:
            px0, py0, px1, py1 = p_info.bounds
            if px0 <= pt[0] <= px1 and py0 <= pt[1] <= py1 and on_board(pt, p_info.rings):
                return True
        seen_ids: set[int] = set()
        for cell in _cells((pt[0], pt[1], pt[0], pt[1]), margin=lateral):
            for shp in gnd_grid[ref_layer].get(cell, ()):
                sid = id(shp)
                if sid in seen_ids:
                    continue
                seen_ids.add(sid)
                if _point_shape_gap(pt, shp) <= lateral + EPS:
                    return True
        return False

    def _coverage(net_names: tuple[str, ...]) -> tuple[float, float]:
        lateral = rules.reference_lateral_mm
        total_w = 0.0
        adj_w = 0.0
        any_w = 0.0
        for net in net_names:
            for layer, a, b, _, seg_len, _ in tracks_by_net.get(net, ()):
                adj_layers = adj_map.get(layer, ())
                other_layers = tuple(l for l in stack if l != layer)
                steps = max(1, ceil(seg_len / SAMPLE_STEP_MM))
                ds = seg_len / steps
                for k in range(steps):
                    t = (k + 0.5) / steps
                    pt = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                    total_w += ds
                    if any(_backed_on_layer(pt, rl, lateral) for rl in adj_layers):
                        adj_w += ds
                        any_w += ds
                    elif any(_backed_on_layer(pt, rl, lateral) for rl in other_layers if rl not in adj_layers):
                        any_w += ds
        if total_w <= EPS:
            return 0.0, 0.0
        return round(adj_w / total_w, 4), round(any_w / total_w, 4)

    # 9. Evaluate differential pairs & buses
    raw_pairs: list[dict] = []
    open_net_set = set(open_nets)
    for pr in rules.diff_pairs:
        pair_ok = True
        p_pads = pad_groups.get(pr.positive, [])
        n_pads = pad_groups.get(pr.negative, [])
        conn = (len(p_pads) >= 2 and len(n_pads) >= 2
                and pr.positive not in open_net_set and pr.negative not in open_net_set)
        p_segs = tracks_by_net.get(pr.positive, [])
        n_segs = tracks_by_net.get(pr.negative, [])
        pos_mm = sum(s[4] for s in p_segs)
        neg_mm = sum(s[4] for s in n_segs)
        skew = abs(pos_mm - neg_mm)
        vp = len(vias_by_net.get(pr.positive, ()))
        vn = len(vias_by_net.get(pr.negative, ()))
        lp = tuple(sorted({s[0] for s in p_segs}))
        ln = tuple(sorted({s[0] for s in n_segs}))

        if not conn or not p_segs or not n_segs:
            pair_ok = False
            issues.append(Issue("DIFF_INCOMPLETE", pr.name, f"差分对 {pr.positive}/{pr.negative} 缺少有效焊盘或未布通"))
        if skew > pr.max_skew_mm + EPS:
            pair_ok = False
            issues.append(Issue("DIFF_SKEW", pr.name, "差分对内长度差超限",
                                None, f"{pr.positive}/{pr.negative}", round(skew, 6), pr.max_skew_mm))
        if pr.require_via_symmetry and vp != vn:
            pair_ok = False
            issues.append(Issue("DIFF_VIA_MISMATCH", pr.name, f"差分两腿过孔数不一致（{vp} vs {vn}）",
                                None, f"{pr.positive}/{pr.negative}", float(abs(vp - vn)), 0.0))
        if pr.max_vias_per_leg is not None and max(vp, vn) > pr.max_vias_per_leg:
            pair_ok = False
            issues.append(Issue("DIFF_MAX_VIAS", pr.name, "差分单腿过孔数超限",
                                None, None, float(max(vp, vn)), float(pr.max_vias_per_leg)))
        if pr.require_layer_symmetry and lp != ln:
            pair_ok = False
            issues.append(Issue("DIFF_LAYER_MISMATCH", pr.name, f"差分两腿走线层不一致（{list(lp)} vs {list(ln)}）"))

        term_mm: float | None = None
        if pr.receiver and pr.terminator:
            rx_p = [p for _, p in p_pads if p.label.split(".", 1)[0] == pr.receiver]
            rx_n = [p for _, p in n_pads if p.label.split(".", 1)[0] == pr.receiver]
            tm_p = [p for _, p in p_pads if fnmatchcase(p.label.split(".", 1)[0], pr.terminator)]
            tm_n = [p for _, p in n_pads if fnmatchcase(p.label.split(".", 1)[0], pr.terminator)]
            if len(rx_p) == 1 and len(rx_n) == 1 and len(tm_p) == 1 and len(tm_n) == 1 and (
                tm_p[0].label.split(".", 1)[0] == tm_n[0].label.split(".", 1)[0]
            ):
                term_mm = round(max(dist(tm_p[0].center, rx_p[0].center),
                                    dist(tm_n[0].center, rx_n[0].center)), 4)
                if pr.max_termination_mm is not None and term_mm > pr.max_termination_mm + EPS:
                    pair_ok = False
                    issues.append(Issue(
                        "DIFF_TERMINATION_DISTANCE", pr.name, "终端电阻到接收端焊盘距离超限",
                        _loc(rx_p[0].center), tm_p[0].label.split(".", 1)[0], term_mm, pr.max_termination_mm,
                    ))
            else:
                pair_ok = False
                issues.append(Issue("DIFF_TERMINATOR_MISSING", pr.name,
                                    f"未找到匹配的接收端 {pr.receiver} 与跨接终端 {pr.terminator}"))

        adj_cov, any_cov = _coverage((pr.positive, pr.negative))
        if pr.min_ground_coverage is not None and adj_cov + EPS < pr.min_ground_coverage:
            pair_ok = False
            issues.append(Issue("DIFF_REFERENCE_GROUND", pr.name, "相邻层参考地覆盖率不足",
                                None, None, adj_cov, pr.min_ground_coverage))
        if pr.min_any_ground_coverage is not None and any_cov + EPS < pr.min_any_ground_coverage:
            pair_ok = False
            issues.append(Issue("DIFF_ANY_GROUND", pr.name, "内层/跨层参考地覆盖率不足",
                                None, None, any_cov, pr.min_any_ground_coverage))

        pair_vias = [pt for net in (pr.positive, pr.negative) for pt, *_ in vias_by_net.get(net, ())]
        if pair_vias:
            if gnd_return_points:
                worst_v = max(pair_vias, key=lambda pt: min(dist(pt, gv) for gv in gnd_return_points))
                ret_mm = round(min(dist(worst_v, gv) for gv in gnd_return_points), 4)
            else:
                worst_v = pair_vias[0]
                ret_mm = float("inf")
            if pr.max_return_via_mm is not None and ret_mm > pr.max_return_via_mm + EPS:
                pair_ok = False
                issues.append(Issue(
                    "DIFF_RETURN_VIA", pr.name, "换层信号过孔缺少就近回流地孔",
                    _loc(worst_v), None, None if ret_mm == float("inf") else ret_mm, pr.max_return_via_mm,
                ))
            if ret_mm == float("inf"):
                ret_mm = -1.0
        else:
            ret_mm = 0.0

        raw_pairs.append(dict(
            rule=pr, connected=conn, positive_mm=round(pos_mm, 4), negative_mm=round(neg_mm, 4),
            skew_mm=round(skew, 4), vias_positive=vp, vias_negative=vn,
            layers_positive=lp, layers_negative=ln, termination_mm=term_mm,
            adjacent_ground_coverage=adj_cov, any_ground_coverage=any_cov,
            return_via_mm=ret_mm, passed=pair_ok,
        ))

    bus_by_group = {b.name: b for b in rules.buses}
    mean_by_name = {
        row["rule"].name: (row["positive_mm"] + row["negative_mm"]) / 2
        for row in raw_pairs
    }
    diff_results: list[DiffPairResult] = []
    for row in raw_pairs:
        pr: DiffPairRule = row["rule"]
        vs_ref: float | None = None
        passed = row["passed"]
        bus = bus_by_group.get(pr.group)
        if bus is not None:
            vs_ref = round(((row["positive_mm"] + row["negative_mm"]) / 2) - mean_by_name[bus.reference], 4)
            if bus.max_skew_mm is not None and abs(vs_ref) > bus.max_skew_mm + EPS:
                passed = False
                issues.append(Issue(
                    "BUS_SKEW", pr.name, f"相对参考时钟对 {bus.reference} 的组间线长偏差超限",
                    None, bus.reference, round(abs(vs_ref), 6), bus.max_skew_mm,
                ))
        diff_results.append(DiffPairResult(
            name=pr.name, positive=pr.positive, negative=pr.negative, group=pr.group,
            connected=row["connected"], positive_mm=row["positive_mm"], negative_mm=row["negative_mm"],
            skew_mm=row["skew_mm"], vs_reference_mm=vs_ref,
            vias_positive=row["vias_positive"], vias_negative=row["vias_negative"],
            layers_positive=row["layers_positive"], layers_negative=row["layers_negative"],
            termination_mm=row["termination_mm"],
            adjacent_ground_coverage=row["adjacent_ground_coverage"],
            any_ground_coverage=row["any_ground_coverage"],
            return_via_mm=row["return_via_mm"], passed=passed,
        ))

    # 10. Evaluate power rails
    rail_results: list[RailResult] = []
    for rr in rules.rails:
        r_ok = True
        segs = tracks_by_net.get(rr.net, [])
        p_arr = pad_groups.get(rr.net, [])
        pad_roots = {p.label: root for root, p in p_arr}
        conn = len(p_arr) >= 2 and rr.net not in open_net_set
        if rr.endpoints:
            missing_eps = [ep for ep in rr.endpoints if ep not in pad_roots]
            if missing_eps or len({pad_roots[ep] for ep in rr.endpoints}) != 1:
                conn = False
                r_ok = False
                issues.append(Issue(
                    "RAIL_DISCONNECTED", rr.net,
                    f"电源网关键端点未在同一连通铜岛：{', '.join(missing_eps or rr.endpoints)}",
                ))
        elif not conn:
            r_ok = False
            issues.append(Issue("RAIL_DISCONNECTED", rr.net, "电源网尚未全部连通"))

        by_w: dict[float, float] = defaultdict(float)
        for _, _, _, w, seg_len, _ in segs:
            by_w[round(w, 3)] += seg_len
        total_mm = round(sum(s[4] for s in segs), 4)
        min_w = round(min(s[3] for s in segs), 4) if segs else None
        narrow_mm = round(
            sum(s[4] for s in segs if rr.target_width_mm is not None and s[3] + 1e-6 < rr.target_width_mm),
            4,
        )
        if rr.min_width_mm is not None and (min_w is None or min_w + 1e-6 < rr.min_width_mm):
            r_ok = False
            issues.append(Issue("RAIL_MIN_WIDTH", rr.net, "电源网存在低于最小线宽的走线",
                                None, None, min_w, rr.min_width_mm))
        if rr.max_narrow_mm is not None and narrow_mm > rr.max_narrow_mm + EPS:
            r_ok = False
            issues.append(Issue("RAIL_NARROW_LENGTH", rr.net,
                                f"电源网低于目标线宽 {rr.target_width_mm:g} mm 的细颈总长超限",
                                None, None, narrow_mm, rr.max_narrow_mm))
        rail_results.append(RailResult(
            net=rr.net, connected=conn, segments=len(segs), total_mm=total_mm,
            min_width_mm=min_w, narrow_mm=narrow_mm,
            length_by_width_mm={f"{k:g}": round(v, 3) for k, v in sorted(by_w.items())},
            passed=r_ok,
        ))

    # 11. Evaluate IC decoupling loops (power pin -> connected bypass cap -> IC ground pin)
    comp_by_ref = {c.ref: c for c in board.components}
    pad_root_by_label = {pad.label: dsu.find(idx) for idx, pad in pad_indices.items() if pad.label}
    decoupling_results: list[DecouplingPinResult] = []
    for dr in rules.decoupling:
        comp = comp_by_ref.get(dr.ic)
        if comp is None:
            issues.append(Issue("DECOUPLING_MISSING", dr.ic, "板面未找到指定去耦核查芯片"))
            continue
        ic_gnds = [p for p in comp.pads if p.net and matches_ground(p.net, rules.ground_nets)]
        target_nets = set(dr.nets)
        ic_pwrs = [p for p in comp.pads if p.net in target_nets]
        if not ic_pwrs:
            issues.append(Issue("DECOUPLING_MISSING", dr.ic, f"芯片未找到指定电源焊盘 {', '.join(dr.nets)}"))
            continue
        for p in sorted(ic_pwrs, key=lambda pad: (pad.net, pad.number)):
            p_root = pad_root_by_label.get(p.label)
            candidates = [
                cp for root, cp in pad_groups.get(p.net, ())
                if root == p_root and cp.label.split(".", 1)[0] != dr.ic
                and cp.label.split(".", 1)[0].startswith(dr.capacitor_prefix)
            ]
            if not candidates:
                issues.append(Issue("DECOUPLING_MISSING", p.label, f"电源脚 {p.net} 未连通任何本地去耦电容",
                                    _loc(p.center)))
                decoupling_results.append(DecouplingPinResult(p.label, p.net, None, None, None, False))
                continue
            nearest = min(candidates, key=lambda cp: dist(p.center, cp.center))
            cap_ref = nearest.label.split(".", 1)[0]
            pwr_mm = round(dist(p.center, nearest.center), 4)
            pin_ok = True
            if pwr_mm > dr.max_power_mm + EPS:
                pin_ok = False
                issues.append(Issue("DECOUPLING_DISTANCE", p.label, "电源脚到最近已连通去耦电容过远",
                                    _loc(p.center), nearest.label, pwr_mm, dr.max_power_mm))
            ret_mm: float | None = None
            cap_comp = comp_by_ref.get(cap_ref)
            if cap_comp is not None and ic_gnds:
                cap_gnds = [
                    gp for gp in cap_comp.pads
                    if gp.net and matches_ground(gp.net, rules.ground_nets)
                ]
                if cap_gnds:
                    cg = cap_gnds[0]
                    cg_root = pad_root_by_label.get(cg.label)
                    same_gnds = [ig for ig in ic_gnds if pad_root_by_label.get(ig.label) == cg_root]
                    if same_gnds:
                        ret_mm = round(min(dist(cg.center, ig.center) for ig in same_gnds), 4)
                        if dr.max_return_mm is not None and ret_mm > dr.max_return_mm + EPS:
                            pin_ok = False
                            issues.append(Issue(
                                "DECOUPLING_RETURN", p.label, "去耦电容地端回到芯片地脚的距离过远",
                                _loc(cg.center), cap_ref, ret_mm, dr.max_return_mm,
                            ))
                    elif dr.max_return_mm is not None:
                        pin_ok = False
                        issues.append(Issue("DECOUPLING_RETURN", p.label, f"去耦电容 {cap_ref} 地端与芯片地未连通",
                                            _loc(cg.center), cap_ref))
            decoupling_results.append(DecouplingPinResult(
                pin=p.label, net=p.net, capacitor=nearest.label,
                power_mm=pwr_mm, return_mm=ret_mm, passed=pin_ok,
            ))

    return CopperReport(
        pcb=board.name,
        stack_layers=stack,
        pads=pad_count,
        segments=n_segments,
        vias=len(via_items),
        pours=len(pours),
        connected_nets=connected_nets,
        single_pad_nets=single_pad_nets,
        open_nets=tuple(open_nets),
        open_links=tuple(open_links),
        diff_pairs=tuple(diff_results),
        rails=tuple(rail_results),
        decoupling=tuple(decoupling_results),
        issues=tuple(issues),
    )
