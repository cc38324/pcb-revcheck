"""Prepare local Altium Designer review projects from BenchScope's official offline export."""

import csv
import hashlib
import io
import json
import re
import subprocess
import zipfile
from collections import Counter, defaultdict
from configparser import ConfigParser
from dataclasses import dataclass
from itertools import pairwise
from math import dist
from pathlib import Path, PureWindowsPath
from uuid import NAMESPACE_URL, uuid5

import shapely as sh

from .board import read_geometry
from .solid_pours import inner_ground


@dataclass(frozen=True)
class Project:
    """One original BenchScope project and its private conversion workspace."""

    root: Path
    work: Path
    reader: Path

    @property
    def src(self):
        return self.root / "hardware/BenchScope/BenchScope.eprj3"

    @property
    def power(self):
        return self.root / "hardware/power"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def crlf(s):
    return ("\r\n".join(s.splitlines()) + "\r\n").encode("utf8")


def fields(line):
    return dict(token.split("=", 1) for token in line.split("|") if "=" in token)


def record(d):
    return "".join("|" + k + "=" + str(v) for k, v in d.items())


def ini(data):
    obj = ConfigParser(interpolation=None)
    obj.read_string(data.decode("utf-8-sig"))
    return obj


def require(ok, *details):
    if not ok:
        raise ValueError(details)


def sch_nets(project, doc, key, data):
    sub = project.work / key
    sub.mkdir(parents=True, exist_ok=True)
    source = sub / (doc + ".SchDoc")
    netlist = sub / (doc + ".csv")
    source.write_bytes(data)
    res = subprocess.run(
        [str(project.reader), "altium", str(source), "--netlist", str(netlist)],
        cwd=project.root,
        check=False,
        capture_output=True,
        timeout=60,
        encoding="utf8",
        errors="replace",
    )
    require(res.returncode == 0, doc, res.stderr[:200])
    rows = table(netlist)
    nets = {(row["ref"], row["pin"]): row["net"] for row in rows}
    require(len(nets) == len(rows), doc, "duplicated pin")
    return nets


def pins_of(rows):
    parts = {int(r["OWNERINDEX"]): r["TEXT"] for r in rows if r.get("RECORD") == "34"}
    pins = {}
    for r in rows:
        if r.get("RECORD") != "2":
            continue
        x, y = int(r["LOCATION.X"]), int(r["LOCATION.Y"])
        dx, dy = [(1, 0), (0, 1), (-1, 0), (0, -1)][int(r["PINCONGLOMERATE"]) % 4]
        length = int(r["PINLENGTH"])
        pin = parts[int(r["OWNERINDEX"])], r["DESIGNATOR"]
        require(pin not in pins, pin)
        pins[pin] = (x + length * dx, y + length * dy)
    return pins


def wires_of(rows):
    for r in rows:
        if r.get("RECORD") != "27":
            continue
        pts = [(int(r["X" + str(i)]), int(r["Y" + str(i)])) for i in range(1, int(r["LOCATIONCOUNT"]) + 1)]
        yield from pairwise(pts)


def label_pos(pts, segs, text):
    # Only walk electrically joined vertices. Avoid other wires at crossings.
    seen = set(pts)
    while True:
        before = len(seen)
        for a, b in segs:
            if a in seen or b in seen:
                seen.update((a, b))
        if before == len(seen):
            break
    candidates = []
    for a, b in segs:
        if a not in seen or b not in seen or a == b:
            continue
        vert = int(a[0] == b[0])
        require(vert or a[1] == b[1], a, b)
        length = abs(a[vert] - b[vert])
        x, y = ((p + q) // 2 for p, q in zip(a, b))
        for c, d in segs:
            if c in seen or d in seen:
                continue
            if min(c[0], d[0]) <= x <= max(c[0], d[0]) and min(c[1], d[1]) <= y <= max(c[1], d[1]):
                break
        else:
            score = (length >= len(text) * 5 + 3, not vert, length)
            candidates.append((score, (x, y, vert)))
    require(candidates, "No safe wire for net label", text)
    return max(candidates)[1]


def schematic(project, pg, raw, target, ids, doc_id):
    lines = raw.decode("utf8").splitlines()
    header, rows = fields(lines[0]), list(map(fields, lines[1:]))
    require(header["UNIQUEID"] == doc_id and int(header["WEIGHT"]) == len(rows), pg, "header")
    require(rows[0]["RECORD"] == "31", pg)
    # The project's automatic scope makes net labels global only in the
    # absence of sheet entries and ports. Do not silently change that scope.
    require(not any(r["RECORD"] in {"15", "16", "18"} for r in rows), pg, "review cross-sheet scope")
    require(
        any(
            a.get("RECORD") == "10" and a.get("CORNER.X") == "1647" and a.get("CORNER.Y") == "1162"
            for a in rows
        ),
        pg,
        "Unexpected A3 frame",
    )
    # The saved native page is 1655 by 1170 editor units. Its title block is drawn.
    rows[0].update(CUSTOMX="1655", CUSTOMY="1170", USECUSTOMSHEET="T", BORDERON="F")
    lines[1] = record(rows[0])
    coords = pins_of(rows)
    require(coords.keys() == target.keys(), pg, "pin designators")
    nc = {coords[k] for k, net in target.items() if net == "NC"}
    require(
        nc == {(int(r["LOCATION.X"]), int(r["LOCATION.Y"])) for r in rows if r.get("RECORD") == "22"},
        pg,
        "no-connect markers",
    )
    component_ids = {
        r["TEXT"]: rows[int(r["OWNERINDEX"])]["UNIQUEID"] for r in rows if r.get("RECORD") == "34"
    }
    require(not ids.keys() & component_ids.keys(), pg, "duplicate part")
    require(len(component_ids) == sum(r.get("RECORD") == "1" for r in rows), pg, "part count")
    ids.update(component_ids)
    # Recover unnamed wire nets only when both netlists have exactly the same members.
    expected = {k: v for k, v in target.items() if v != "NC"}
    nets = sch_nets(project, pg, "raw", raw)
    require(expected.keys() == nets.keys(), pg, "missing pins")
    missing = {}
    for k, v in expected.items():
        if v != nets[k]:
            require(nets[k].startswith("Net"), pg, v, nets[k])
            missing[v] = nets[k]
    index = max(int(r.get("INDEXINSHEET", -1)) for r in rows) + 1
    segments = list(wires_of(rows))
    for i, (net, other) in enumerate(sorted(missing.items())):
        keys = {p for p in expected if expected[p] == net}
        require(keys == {p for p in nets if nets[p] == other}, pg, net, "connection changed")
        x, y, direction = label_pos([coords[p] for p in sorted(keys)], segments, net)
        lines.append(
            f"|RECORD=25|INDEXINSHEET={index + i}|LOCATION.X={x}|LOCATION.Y={y}"
            f"|ORIENTATION={direction}|COLOR=16711680|FONTID=11|TEXT={net}|JUSTIFICATION=1"
        )
    lines[0] = record(dict(header, WEIGHT=len(lines) - 1))
    fixed = crlf("\n".join(lines))
    check = sch_nets(project, pg, "corrected", fixed)
    require(check == expected, pg, "net mismatch", list(set(check.items()) ^ set(expected.items()))[:6])
    return fixed, {
        "parts": len(component_ids),
        "connected": len(expected),
        "nc": len(nc),
        "labels": sorted(missing),
    }


COPPER = {1: "TOP", 2: "BOTTOM", 15: "MID1", 16: "MID2", 12: "MULTILAYER"}


def legacy_stack(project, bn):
    """Editor layer IDs and mechanical 1.60 mm review envelope. No impedance assumption."""
    native = read(project.work / f"{bn}-native.json")
    stack = native["stack"]
    require(stack["unit"] == "mil", bn, "stack units")
    layers = {r["layerId"]: r for r in stack["layers"]}
    sig = [k for k, r in layers.items() if r["kind"] == "copper"]
    require(sig == ([1, 15, 16, 2] if bn == "Main" else [1, 2]), bn, sig)
    # In this folder export, Main reports two 0.48 mm dielectrics for four copper
    # layers. Complete the missing outer PP symmetrically for mechanical review.
    d = [k for k, r in layers.items() if r["kind"] == "dielectric"]
    if bn == "Main":
        require(
            d == [361, 362]
            and layers[362]["material"] == "PP"
            and abs((stack["totalThickness"] + layers[362]["thickness"]) * 0.0254 - 1.6) < 0.001,
            bn,
            "stack changed",
        )
        d.insert(0, 362)
    else:
        require(d == [361] and abs(stack["totalThickness"] * 0.0254 - 1.6) < 0.001, bn, "stack changed")
    return [layers[k] for k in sig], [layers[k] for k in d], layers[5]


def mil(n):
    return f"{n:.6f}mil"


def dielectric(row):
    return {
        "DIELTYPE": 2 if row["material"] == "PP" else 0,
        "DIELCONST": row["permittivity"],
        "DIELHEIGHT": mil(row["thickness"]),
        "DIELMATERIAL": row["material"],
    }


def layer_header(line, copper, laminate, mask):
    """Keep the v8/v9 stack and the old chained copper indices in agreement."""
    items = fields(line)
    # Legacy headers repeat master/substack keys. Keep their order and values intact.
    groups = defaultdict(dict)
    for k, v in items.items():
        m = re.fullmatch(r"V9_STACK_LAYER(\d+)_(.*)", k)
        if m:
            groups[int(m[1])][m[2]] = v
    require(
        len(groups) == 9 and groups[3]["NAME"] == "Top" and groups[5]["NAME"] == "Bottom",
        "unrecognized stack in official file",
    )
    for n in (2, 6):
        groups[n].update(
            DIELHEIGHT=mil(mask["thickness"]), DIELCONST=mask["permittivity"], DIELMATERIAL="Solder Resist"
        )
    groups[3]["COPTHICK"] = mil(copper[0]["thickness"])
    groups[5]["COPTHICK"] = mil(copper[-1]["thickness"])
    stack = [groups[i] for i in range(4)]

    # Preserve the source IDs, including the existing dielectric (core).
    def guid(name):
        return "{" + str(uuid5(NAMESPACE_URL, items["V9_MASTERSTACKID"] + "/" + name)).upper() + "}"

    for i, d in enumerate(laminate):
        core = d["layerId"] == 361
        n = 1 if core else 2 if i == 0 else 3
        stack.append(
            dict(
                groups[4],
                ID=groups[4]["ID"] if core else guid("D" + str(n)),
                NAME=f"Dielectric {n}",
                LAYERID=17039360 + n,
                **dielectric(d),
            )
        )
        if i + 1 < len(laminate):
            mid = copper[i + 1]
            stack.append(
                dict(
                    groups[3],
                    ID=guid(mid["layerName"]),
                    NAME=mid["layerName"],
                    LAYERID=16777218 + i,
                    COMPONENTPLACEMENT=0,
                    COPTHICK=mil(mid["thickness"]),
                )
            )
    stack.extend(groups[i] for i in range(5, 9))
    output = []
    inserted = set()
    for item in line.split("|")[1:]:
        k, v = item.split("=", 1)
        m = re.fullmatch(r"(V9_STACK_LAYER|LAYER_V8_)(\d+)(.*)", k)
        if not m:
            output.append(item)
            continue
        family, n, field = m[1], int(m[2]), m[3]
        if n >= len(groups):
            require(family == "LAYER_V8_", k)
            output.append(f"{family}{n + len(stack) - len(groups)}{field}={v}")
        elif family not in inserted:
            sep = "_" if family == "V9_STACK_LAYER" else ""
            for i, layer in enumerate(stack):
                for key, value in layer.items():
                    output.append(f"{family}{i}{sep}{key}={value}")
            inserted.add(family)
    require(len(inserted) == 2, "missing layer definitions")
    return "|" + "|".join(output)


def restore_stack(project, lines, bn):
    copper, laminate, mask = legacy_stack(project, bn)
    lines[1] = layer_header(lines[1], copper, laminate, mask)
    order = [1, *range(2, len(copper)), 32]
    for j, line in enumerate(lines):
        if not line.startswith("|RECORD=Board|LAYER"):
            continue
        r = fields(line)
        require(line == record(r), "ambiguous layer field")
        for i, n in enumerate(order):
            prefix = f"LAYER{n}"
            if prefix + "NAME" not in r:
                continue
            r[prefix + "PREV"] = order[i - 1] if i else 0
            r[prefix + "NEXT"] = order[i + 1] if i + 1 < len(order) else 0
            r[prefix + "COPTHICK"] = mil(copper[i]["thickness"])
            if i < len(laminate):
                r.update({prefix + k: v for k, v in dielectric(laminate[i]).items()})
        lines[j] = record(r)
    return len(copper)


def xy_mil(p, offset):
    return tuple(round((n - lo) / 0.0254 + 3000, 4) for n, lo in zip(p, offset))


def polygon_region(polygon, id_, layer, offset):
    # PcbDoc pour vertices are in 1/10,000 mil, unlike outline records.
    # Including each interior ring is essential for the via antipads.
    row = {"RECORD": "Region", "POLYGON": id_, "LAYER": layer}

    def ring(points, prefix, count):
        coords = [tuple(round(v * 10000) for v in xy_mil(p, offset)) for p in points]
        row[count] = len(coords)
        for i, (x, y) in enumerate(coords):
            row[f"{prefix}VX{i}"] = x
            row[f"{prefix}VY{i}"] = y

    ring(polygon.exterior.coords, "M", "MAINCONTOURVERTEXCOUNT")
    row["HOLECOUNT"] = len(polygon.interiors)
    for i, hole in enumerate(polygon.interiors):
        ring(hole.coords, f"H{i}", f"HOLE{i}VERTEXCOUNT")
    return record(row)


def read_region(r, offset):
    def path(prefix, n):
        return [
            tuple(
                (float(r[f"{prefix}V{axis}{i}"]) / 10000 - 3000) * 0.0254 + lo
                for axis, lo in zip("XY", offset)
            )
            for i in range(int(n))
        ]

    shape = sh.Polygon(
        path("M", r["MAINCONTOURVERTEXCOUNT"]),
        [path(f"H{i}", r[f"HOLE{i}VERTEXCOUNT"]) for i in range(int(r["HOLECOUNT"]))],
    )
    return shape


def cutout(points):
    r = {
        "RECORD": "Region",
        "LAYER": "MULTILAYER",
        "TEARDROP": "FALSE",
        "KEEPOUT": "FALSE",
        "KIND": 0,
        "ISBOARDCUTOUT": "TRUE",
    }
    for i, (x, y) in enumerate(points):
        for key, n in [
            ("KIND", 0),
            ("VX", mil(x)),
            ("VY", mil(y)),
            ("CX", "0mil"),
            ("CY", "0mil"),
            ("SA", 0),
            ("EA", 0),
            ("R", "0mil"),
        ]:
            r[key + str(i)] = n
    r.update(
        ARCRESOLUTION="0.5000mil",
        POLYGONOUTLINE="FALSE",
        ISSHAPEBASED="TRUE",
        MAINCONTOURVERTEXCOUNT=len(points),
        LOCKED="TRUE",
        SOLDERMASKEXPANSIONMODE="None",
        PASTEMASKEXPANSIONMODE="None",
    )
    return record(r)


def cuts(lines, g, offset):
    rings = [[xy_mil(p, offset) for p in path] for path in g.outline_paths]
    header = fields(lines[0])
    require(vertices(header) == rings[0], g.name, "board perimeter")
    keepout = {}
    for line in lines:
        if not line.startswith("|RECORD=Track|LAYER=KEEPOUT|"):
            continue
        r = fields(line)
        edge = tuple(float(r[k].removesuffix("mil")) for k in ("X1", "Y1", "X2", "Y2"))
        keepout[edge] = r
    expected = {a + b for points in rings for a, b in pairwise(points)}
    require(not keepout.keys() - expected, g.name, "extra outline")
    for ring in rings[1:]:
        require(ring[0] == ring[-1] and sh.Polygon(ring).is_valid, g.name, "open cutout")
        for a, b in pairwise(ring):
            if a + b not in keepout:
                # One closing segment of the smaller contour is < 0.05 mil.
                require(dist(a, b) < 0.05 and b == ring[0], g.name, "unknown opening")
                copy = keepout[ring[0] + ring[1]].copy()
                copy.update(X1=mil(a[0]), Y1=mil(a[1]), X2=mil(b[0]), Y2=mil(b[1]))
                lines.append(record(copy))
        lines.append(cutout(ring))
    return rings


def vertices(row):
    return [
        tuple(float(row[f"V{k}{i}"].removesuffix("mil")) for k in "XY")
        for i in range(int(row["MAINCONTOURVERTEXCOUNT"]))
    ]


def planes(lines, g, offset):
    # Preserve pour IDs, boundaries and order. Restore cached solid faces from
    # native POURED, not from the boundary and not via an automatic repour.
    shapes = defaultdict(list)
    for net, (n,), poly, _ in inner_ground(g):
        require(net == "GND", g.name, n)
        shapes[COPPER[n]].append(poly)
    net_id = next(
        fields(s)["ID"] for s in lines if s.startswith("|RECORD=Net|") and fields(s)["NAME"] == "GND"
    )
    polys = {}
    for line in lines:
        if line.startswith("|RECORD=Polygon|"):
            r = fields(line)
            require(r["NET"] == net_id, g.name, "unexpected pour net")
            polys[r["LAYER"]] = r["ID"]
    require(polys.keys() == shapes.keys(), g.name, "pours")
    before = Counter()
    for i, line in enumerate(lines):
        if not line.startswith("|RECORD=Region|POLYGON="):
            continue
        r = fields(line)
        layer = r["LAYER"]
        require(r["POLYGON"] == polys[layer], g.name, layer)
        poly = shapes[layer][before[layer]]
        lines[i] = polygon_region(poly, polys[layer], layer, offset)
        before[layer] += 1
    require(before == {k: len(p) for k, p in shapes.items()}, "unexpected GND region count")
    return shapes


def length(v):
    return float(v.removesuffix("mil"))


def pos(row, offset):
    return tuple((length(row[k]) - 3000) * 0.0254 + floor for k, floor in zip("XY", offset))


def ad_coords(row, offset):
    return [tuple((x - 3000) * 0.0254 + floor for x, floor in zip(p, offset)) for p in vertices(row)]


def part_map(rows):
    parts = {r["ID"]: r["SOURCEDESIGNATOR"] for r in rows if r["RECORD"] == "Component"}
    nets = {r["ID"]: r["NAME"] for r in rows if r["RECORD"] == "Net"}
    return parts, nets


def repair_anchors(lines, offset):
    # The exporter represents complex lands by a region and a zero-area numbered
    # pad. The uncorrected J1202.2 anchor would sit inside the POSITIVE pad.
    data = [fields(s) for s in lines]
    refs, _nets = part_map(data)
    linked = {}
    for r in data:
        ref = refs.get(r.get("COMPONENT"))
        if r["RECORD"] == "Region" and r["LAYER"] == "TOP" and ref in ("U201", "J1202"):
            linked[ref, r["NET"]] = sh.Polygon(ad_coords(r, offset))
    changed = []
    for i, r in enumerate(data):
        if r["RECORD"] != "Pad" or min(length(r[k]) for k in ("XSIZE", "YSIZE")) > 0:
            continue
        ref = refs[r["COMPONENT"]]
        require(r["NAME"] in {"U201": ("1", "9", "16", "24"), "J1202": ("2",)}.get(ref, ()), ref, r["NAME"])
        shape = linked[ref, r["NET"]]
        if ref == "J1202":
            # Keep the anchor completely inside an existing aperture, without
            # adding an extra spot of paste or copper over the negative ring.
            mask = [
                sh.Polygon(ad_coords(t, offset))
                for t in data
                if t["RECORD"] == "Region"
                and t.get("COMPONENT") == r["COMPONENT"]
                and t["LAYER"] == "TOPSOLDER"
            ]
            require(len(mask) == 4, ref, "negative ring mask")
            center = max(mask, key=lambda p: p.centroid.x + p.centroid.y).centroid.coords[0]
        else:
            center = sh.maximum_inscribed_circle(shape, tolerance=0.0001).coords[0]
        x, y = xy_mil(center, offset)
        # Diameter 0.1524 mm. Keep this entirely inside the original region with
        # zero extra mask/paste expansion. The region retains its own mask rules.
        r.update(
            X=mil(x),
            Y=mil(y),
            XSIZE="6mil",
            YSIZE="6mil",
            PASTEMASKEXPANSIONMODE="Manual",
            PASTEMASKEXPANSION_MANUAL="0mil",
            CPE="0mil",
            SOLDERMASKEXPANSIONMODE="Manual",
            SOLDERMASKEXPANSION_MANUAL="0mil",
            CSE="0mil",
            CSB="0mil",
            CUSE="TRUE",
        )
        require(shape.contains(sh.Point(pos(r, offset)).buffer(0.0762 + 0.01)), ref, "pad outside region")
        lines[i] = record(r)
        changed.append(ref + "." + r["NAME"])
    return sorted(changed)


def check_land_pose(row, p, xy):
    """Compare the oriented copper, not just the two unordered dimensions."""
    from shapely.affinity import rotate, translate

    w, h = [length(row[k]) * 0.0254 / 2 for k in ("XSIZE", "YSIZE")]
    if row["SHAPE"] == "RECTANGLE":
        primitive = sh.box(-w, -h, w, h)
        source = sh.Polygon(p.copper.points)
    else:
        dx, dy = max(w - h, 0), max(h - w, 0)
        primitive = sh.LineString([(-dx, -dy), (dx, dy)]).buffer(min(w, h))
        pts = p.copper.points
        source = (sh.Point(pts[0]) if len(pts) == 1 else sh.LineString(pts)).buffer(p.copper.radius)
    actual = translate(rotate(primitive, float(row["ROTATION"]), origin=(0, 0)), *xy)
    require(actual.hausdorff_distance(source) < 0.001, p.label, "copper rotation or position")


def check_pads(rows, g, offset):
    refs, nets = part_map(rows)
    pads = defaultdict(list)
    extra = defaultdict(list)
    for row in rows:
        if row["RECORD"] == "Region" and "COMPONENT" in row and row["LAYER"] in ("TOP", "BOTTOM"):
            shape = sh.Polygon(ad_coords(row, offset))
            require(shape.is_valid, g.name, "bad custom pad")
            extra[refs[row["COMPONENT"]], nets[row["NET"]]].append(shape)
        if row["RECORD"] == "Pad":
            key = refs.get(row.get("COMPONENT"), ""), row["NAME"], nets.get(row.get("NET"), ""), row["LAYER"]
            pads[key].append(row)
    plated = slots = shaped = 0
    anchors = []
    objects = [("", p) for p in g.standalone] + [(c.ref, p) for c in g.components for p in c.pads]
    for ref, p in objects:
        key = ref, p.number, p.net or "", COPPER[p.layer]
        require(pads[key], g.name, "missing or renamed land", key)
        row = min(pads[key], key=lambda r: dist(p.center, pos(r, offset)))
        pads[key].remove(row)
        raw = p.row.body
        pad = raw["defaultPad"]
        xy = pos(row, offset)
        size = sorted(length(row[k]) for k in ("XSIZE", "YSIZE"))
        require(size[0] > 0, g.name, "empty land", key)
        if pad["padType"] == "POLYGON":
            candidates = extra[ref, p.net]
            copper = sh.Polygon(p.copper.points)
            shape = min(candidates, key=lambda a: a.symmetric_difference(copper).area)
            candidates.remove(shape)
            require(
                shape.symmetric_difference(copper).area < 0.00002
                and row["SHAPE"] == "ROUND"
                and shape.buffer(0.000005).covers(sh.Point(xy).buffer(size[1] * 0.0254 / 2)),
                key,
            )
            shaped += 1
            if dist(xy, p.center) > 0.001:
                anchors.append(p.label)
        else:
            require(dist(xy, p.center) < 0.001, g.name, key, "position", xy, p.center)
            require(dist(size, sorted((pad["width"], pad["height"]))) < 0.001, g.name, key, "size", size, pad)
            require(row["SHAPE"] == ("RECTANGLE" if pad["padType"] == "RECT" else "ROUND"), g.name, key)
            check_land_pose(row, p, xy)
        if raw.get("hole"):
            hole = raw["hole"]
            require(
                dist(
                    sorted((hole["width"], hole["height"])),
                    [length(row["HOLESIZE"]), length(row["HOLEWIDTH"])],
                )
                < 0.001,
                key,
                "drill",
            )
            require((row["PLATED"] == "TRUE") == raw["plated"], key, "plated")
            require((row["HOLETYPE"] == "2") == (hole["holeType"] == "SLOT"), key, "slot")
            slots += hole["holeType"] == "SLOT"
            plated += raw["plated"]
        else:
            require(length(row["HOLESIZE"]) == 0, key, "unexpected drill")
    require(not any(pads.values()) and not any(extra.values()), g.name, "unmatched pad")
    return {
        "lands": len(objects),
        "numbered": sum(bool(ref and p.number) for ref, p in objects),
        "plated": plated,
        "slots": slots,
        "shaped": shaped,
        "anchors": sorted(anchors),
    }


def check_microphone(rows, component, offset, board):
    """Compare the four explicit apertures on each layer to the embedded source footprint."""
    from shapely.affinity import rotate, translate

    from pcb_revcheck.eda import component_attributes, read_documents

    native, docs = read_documents(board.read_text("utf-8-sig"), board)
    refs = component_attributes(native, board, "Designator")
    uid = next(k for k, ref in refs.items() if ref == "J1202")
    fp = docs["FOOTPRINT", component_attributes(native, board, "Footprint")[uid]]
    require(component["PATTERN"] == next(fp.active("META")).body["title"], "J1202 pattern")
    x, y = pos(component, offset)
    own = [r for r in rows if r.get("COMPONENT") == component["ID"]]
    pads = {r["NAME"]: r for r in own if r["RECORD"] == "Pad"}
    nets = part_map(rows)[1]
    require(
        {k: nets[v["NET"]] for k, v in pads.items()} == {"1": "ECM_SIG", "2": "ECM_RET"}, "J1202 polarity"
    )
    (ring,) = [r for r in own if r["RECORD"] == "Region" and r["LAYER"] == "TOP"]
    require(
        ring["NET"] == pads["2"]["NET"]
        and all(
            ring[k + "EXPANSIONMODE"] == "Manual" and length(ring[k + "EXPANSION_MANUAL"]) < -100
            for k in ("PASTEMASK", "SOLDERMASK")
        ),
        "automatic mask on J1202 ring",
    )
    copper = sh.Polygon(ad_coords(ring, offset))
    anchor = sh.Point(pos(pads["2"], offset)).buffer(length(pads["2"]["XSIZE"]) * 0.0254 / 2)
    counts = {}
    for original, layer in [(5, "TOPSOLDER"), (7, "TOPPASTE")]:
        pieces = [
            sh.Polygon(ad_coords(r, offset)) for r in own if r["RECORD"] == "Region" and r["LAYER"] == layer
        ]
        expected = []
        for r in fp.active("FILL"):
            if r.body["layerId"] != original:
                continue
            xy = r.body["path"][0]
            require(xy[2] == "L" and xy[:2] == xy[-2:], "J1202 aperture contour")
            pts = [*xy[:2], *xy[3:]]
            p = sh.Polygon([(u * 0.0254, v * 0.0254) for u, v in zip(pts[::2], pts[1::2])])
            expected.append(translate(rotate(p, float(component["ROTATION"]), origin=(0, 0)), x, y))
        actual = sh.union_all(pieces)
        require(
            len(pieces) == len(expected) == 4
            and actual.contains(anchor)
            and all(p.is_valid and 0.40 < p.area < 0.50 for p in pieces)
            and copper.buffer(0.002).covers(actual)
            and actual.symmetric_difference(sh.union_all(expected)).area < 0.00002,
            "J1202 apertures",
            layer,
        )
        counts[layer] = len(pieces)
    return {
        "center_from_lower_left_mm": [round(x - offset[0], 4), round(y - offset[1], 4)],
        "ring_apertures": counts,
        "part": "SOM4013SL-G423-RC-WX",
        "lcsc": "C50275757",
    }


def verify_board(data, g, offset, rings, shapes, ids, report):
    rows = [fields(line) for line in data.decode("utf8").splitlines()]
    parts, nets = part_map(rows)
    comps = {r["SOURCEDESIGNATOR"]: r for r in rows if r["RECORD"] == "Component"}
    require(set(comps) == {c.ref for c in g.components} and len(parts) == len(comps), g.name, "BOM")
    require(
        set(ids) - set(comps) == set(report["unplaced"]) and set(comps) - set(ids) == set(report["pcb_only"]),
        g.name,
        "unexpected PCB delta",
    )
    for c in g.components:
        r = comps[c.ref]
        if c.ref in ids:
            require(ids[c.ref] == r["SOURCEUNIQUEID"], c.ref, "component link")
        require(
            dist(c.center, pos(r, offset)) < 0.00001
            and r["LAYER"] == COPPER[c.side]
            and abs((float(r["ROTATION"]) - c.angle + 180) % 360 - 180) < 0.0001,
            g.name,
            c.ref,
            "pose",
        )
    check = check_pads(rows, g, offset)
    if g.name == "Main" and comps["J1202"]["PATTERN"] == "MIC-SMD-SOM4013SL-G423-RC-WX":
        check["J1202"] = check_microphone(rows, comps["J1202"], offset, g.path)
    require(check["numbered"] == report["pcb"]["numbered_pads"], g.name, "numbered pads")

    def expected(s):
        net = s["netName"]
        if "viaDiameter" in s:
            x, y = (round(s[k] - (lo / 0.0254 - 3000), 4) for k, lo in zip(("centerX", "centerY"), offset))
            return net, x, y, round(s["viaDiameter"], 4), round(s["holeDiameter"], 4)
        return (
            net,
            COPPER[s["layerId"]],
            *(
                round(s[k] - (offset[i % 2] / 0.0254 - 3000), 4)
                for i, k in enumerate(("startX", "startY", "endX", "endY"))
            ),
            round(s["width"], 4),
        )

    tracks = Counter(
        (nets[r["NET"]], r["LAYER"], *(length(r[k]) for k in ("X1", "Y1", "X2", "Y2", "WIDTH")))
        for r in rows
        if r["RECORD"] == "Track" and "NET" in r
    )
    vias = Counter(
        (nets[r["NET"]], *(length(r[k]) for k in ("X", "Y", "DIAMETER", "HOLESIZE")))
        for r in rows
        if r["RECORD"] == "Via"
    )
    require(tracks == Counter(expected(t.body) for t in g.doc.active("LINE")), g.name, "track mismatch")
    require(vias == Counter(expected(t.body) for t in g.doc.active("VIA")), g.name, "via mismatch")
    require(
        all((r["STARTLAYER"], r["ENDLAYER"]) == ("TOP", "BOTTOM") for r in rows if r["RECORD"] == "Via"),
        g.name,
        "unexpected via",
    )
    cutouts = [vertices(r) for r in rows if r["RECORD"] == "Region" and r.get("ISBOARDCUTOUT") == "TRUE"]
    require([vertices(rows[0])] + cutouts == rings, g.name, "cutouts")
    all_edges = Counter(
        tuple(length(r[k]) for k in ("X1", "Y1", "X2", "Y2"))
        for r in rows
        if r["RECORD"] == "Track" and r["LAYER"] == "KEEPOUT"
    )
    require(all_edges == Counter(a + b for path in rings for a, b in pairwise(path)), g.name, "edge segments")
    layers = {k: v for r in rows if r["RECORD"] == "Board" for k, v in r.items()}
    copper = [1, 2, 3, 32] if g.name == "Main" else [1, 32]
    copper_labels = [layers[f"LAYER{i}NAME"] for i in copper]
    for i, n in enumerate(copper):
        require(
            int(layers[f"LAYER{n}PREV"]) == (copper[i - 1] if i else 0)
            and int(layers[f"LAYER{n}NEXT"]) == (copper[i + 1] if i + 1 < len(copper) else 0),
            g.name,
            n,
        )
    for pattern in ("V9_STACK_LAYER{}_", "LAYER_V8_{}"):
        keys = [pattern.format(i) for i in range(3, 3 + 2 * len(copper) - 1, 2)]
        require([layers[k + "NAME"] for k in keys] == copper_labels, g.name, "stack", keys)
        depth = sum(
            length(layers[pattern.format(j) + ("COPTHICK" if j % 2 else "DIELHEIGHT")])
            for j in range(2, 2 * len(copper) + 3)
        )
        require(abs(depth * 0.0254 - 1.6) < 0.001, g.name, "review thickness", depth * 0.0254)
    planes_out = {}
    for layer, original in shapes.items():
        rebuilt = [read_region(r, offset) for r in rows if r["RECORD"] == "Region" and r["LAYER"] == layer]
        require(len(rebuilt) == len(original) and all(p.is_valid for p in rebuilt), layer, "ground")
        delta = sum(x.symmetric_difference(y).area for x, y in zip(original, rebuilt))
        require(
            delta < 0.001 and all(len(x.interiors) == len(y.interiors) for x, y in zip(original, rebuilt)),
            layer,
            "ground coverage",
            delta,
        )
        planes_out[layer] = {
            "regions": len(rebuilt),
            "holes": sum(len(p.interiors) for p in rebuilt),
            "area_mm2": round(sum(p.area for p in rebuilt), 6),
            "change_mm2": round(delta, 7),
        }
    return dict(
        layers=copper_labels,
        components=len(comps),
        nets=len(nets),
        pairs=len(set(comps) & set(ids)),
        tracks=tracks.total(),
        vias=vias.total(),
        cutouts=len(cutouts),
        planes=planes_out,
        **check,
    )


def pcb(project, bn, raw, ids, report, uid):
    g = read_geometry(project.src, bn)
    offset = tuple(min(axis) for axis in zip(*g.outline_paths[0]))
    lines = raw.decode("utf8").splitlines()
    require(fields(lines[0])["UNIQUEID"] == uid, bn, "pcb doc id")
    require(hashlib.sha256(g.path.read_bytes()).hexdigest() == report["pcb"]["pcb_sha256"], bn, "stale PCB")
    restore_stack(project, lines, bn)
    rings = cuts(lines, g, offset)
    shapes = planes(lines, g, offset)
    changes = repair_anchors(lines, offset)
    # Export rounds drills to 0.1 mil. Retain the editor's 0.30 mm drill.
    for i, line in enumerate(lines):
        if line.startswith("|RECORD=Via|"):
            lines[i] = line.replace("|HOLESIZE=11.8|", "|HOLESIZE=11.8110|")
    data = crlf("\n".join(lines))
    info = verify_board(data, g, offset, rings, shapes, ids, report)
    require(info["anchors"] == changes, bn, "unexpected pad moves")
    return data, info


def source_state(project):
    from pcb_revcheck.workbench.git_project import ProjectRepo, git

    repo = ProjectRepo(project.src)
    require(repo.root == project.root and repo.branch == repo.main, "Use the original master workspace")
    report = read(project.power / "schematic-readback.json")
    files = report["files"]
    for item in (project.src, project.power / "pinmap.csv", project.power / "base-pcb-delta.csv"):
        require(item.relative_to(project.root).as_posix() in files, item)
    for name, digest in files.items():
        if name.startswith(("hardware/BenchScope/", "hardware/power/")):
            require(
                hashlib.sha256((project.root / name).read_bytes()).hexdigest() == digest,
                name,
                "refresh readback",
            )
    clean = not git(project.root, "status", "--porcelain", "--", "hardware/BenchScope").strip()
    commit = (
        git(project.root, "log", "-1", "--format=%H", "--", "hardware/BenchScope").strip()
        if clean
        else "working tree"
    )
    return commit, report["boards"]


def footprint_links(bn, docs, report):
    """Read the actual SchDoc implementation records and PcbDoc patterns."""
    board = docs[f"{bn}/{bn}.PcbDoc"].decode("utf8").splitlines()
    placed = {p["SOURCEDESIGNATOR"]: p["PATTERN"] for p in map(fields, board) if p["RECORD"] == "Component"}
    allowed = {ref for ref, *_ in report["changed_devices_or_footprints"]}
    links = []
    for pg in report["pages"]:
        rows = [fields(s) for s in docs[f"{bn}/Schematic/{pg}.SchDoc"].decode("utf8").splitlines()[1:]]
        refs = {int(r["OWNERINDEX"]): r["TEXT"] for r in rows if r["RECORD"] == "34"}
        models = {}
        for r in rows:
            if r["RECORD"] != "45" or r["MODELTYPE"] != "PCBLIB" or r["ISCURRENT"] != "T":
                continue
            group = rows[int(r["OWNERINDEX"])]
            ref = refs[int(group["OWNERINDEX"])]
            model = r.get("MODELNAME") or r.get("%UTF8%MODELNAME")
            require(group["RECORD"] == "44" and model and ref not in models, bn, pg, "footprint", ref)
            models[ref] = model
        require(set(models) == set(refs.values()), bn, pg, "missing model name")
        for ref, model in sorted(models.items()):
            pcb_name = placed.pop(ref, "")
            require(not pcb_name or pcb_name == model or ref in allowed, bn, ref, "footprint mismatch")
            links.append((bn, pg, ref, model, pcb_name))
    require(set(placed) == set(report["pcb_only"]), bn, "orphan footprint")
    return links + [(bn, "", ref, "", model) for ref, model in sorted(placed.items())]


def compare_pin_nets(bn, data, report, targets):
    """Check the exact PCB vs schematic delta, including missing pins and NCs."""
    rows = [fields(s) for s in data.decode("utf8").splitlines()]
    refs, nets = part_map(rows)
    common = set(refs.values()) - set(report["pcb_only"])
    wanted = {
        (ref, pin): "" if net == "NC" else net
        for pg in report["pages"]
        for (ref, pin), net in targets[pg].items()
        if ref in common
    }
    actual = {}
    for row in rows:
        if row["RECORD"] != "Pad" or not row["NAME"]:
            continue
        ref = refs.get(row.get("COMPONENT"))
        if ref in common:
            key = ref, row["NAME"]
            net = nets.get(row.get("NET"), "")
            require(actual.setdefault(key, net) == net, bn, key, "conflicting repeated pads")
    # A missing pin (None) is different from a pin deliberately left open ("").
    changes = {
        (*key, actual.get(key), wanted.get(key))
        for key in actual.keys() | wanted.keys()
        if actual.get(key) != wanted.get(key)
    }
    require(changes == set(map(tuple, report["changed_pad_nets"])), bn, "unexpected ECO")


def convert_board(project, archive, bn, report, targets):
    prj = archive.read("BenchScope/" + bn + ".PrjPcb")
    content = prj.decode("utf-8-sig")
    cfg = ini(prj)
    docs, ids, pages = {}, {}, {}
    entries = [cfg[s] for s in cfg.sections() if re.fullmatch(r"Document\d+", s)]
    expected = [*report["pages"], bn]
    require([PureWindowsPath(x["DocumentPath"]).stem for x in entries] == expected, bn, "sheet order")
    for e in entries:
        path = PureWindowsPath(e["DocumentPath"])
        require(path.parts[0] == bn and ".." not in path.parts, bn, path)
        raw = archive.read("BenchScope/" + path.as_posix())
        name = path.stem
        if name == bn:
            require(path.suffix.lower() == ".pcbdoc", path)
            dest = bn + ".PcbDoc"
            data, board = pcb(project, bn, raw, ids, report, e["UniqueId"])
            compare_pin_nets(bn, data, report, targets)
        else:
            require(path.suffix.lower() == ".schdoc", path)
            dest = f"Schematic/{name}.SchDoc"
            data, pages[name] = schematic(project, name, raw, targets[name], ids, e["UniqueId"])
        docs[f"{bn}/{dest}"] = data
        content = content.replace("DocumentPath=" + str(path), "DocumentPath=" + str(PureWindowsPath(dest)))
    require(len(ids) == len(set(ids.values())) == report["parts"], bn, "component ids")
    for key, src in (("parts", "parts"), ("connected", "connected_pins"), ("nc", "nc")):
        require(sum(v[key] for v in pages.values()) == report[src], bn, key)
    docs[f"{bn}/{bn}.PrjPcb"] = crlf(content)
    links = footprint_links(bn, docs, report)
    if "J1202" in board:
        mic = board["J1202"]
        page = docs["Main/Schematic/P12.SchDoc"].decode("utf8").splitlines()[1:]
        own = next(
            fields(s)["OWNERINDEX"]
            for s in page
            if fields(s).get("TEXT") == "J1202" and fields(s)["RECORD"] == "34"
        )
        params = {
            r["NAME"]: r["TEXT"]
            for r in map(fields, page)
            if r["RECORD"] == "41" and r.get("OWNERINDEX") == own and "TEXT" in r
        }
        require(
            params.get("ManufacturerPart") == mic["part"] and params.get("LCSC Ordering Code") == mic["lcsc"],
            "P12 J1202 order code",
        )
        mic["pending_nets"] = sorted(
            n for n, *_ in report["pcb"]["ratline_objects"] if n in ("ECM_SIG", "ECM_RET")
        )
    info = {
        "sheets": pages,
        "pcb": board,
        "source_pcb_sha256": report["pcb"]["pcb_sha256"],
        "source_drc": report["pcb"]["drc"],
        "source_ratlines": report["pcb"]["ratlines"],
        "source_erc": report["erc"],
        "source_stack": read(project.work / f"{bn}-native.json")["stack"],
        "part_count": len(ids),
        "missing_pattern_names": sorted({r[3] for r in links} - {r[4] for r in links} - {""}),
    }
    return docs, links, info


GROUP = r"""[ProjectGroup]
Version=1.0

[Project1]
ProjectPath=Main\Main.PrjPcb

[Project2]
ProjectPath=Base\Base.PrjPcb
"""


def review_text(checks, base):
    info = checks["boards"]
    titles = []
    labels = 0
    for bn, b in info.items():
        pcb = b["pcb"]
        titles.append(
            f"{bn}    {len(b['sheets'])} 页原理图，{b['part_count']} 个位号。"
            f"PCB 共 {len(pcb['layers'])} 层铜，{pcb['components']} 个器件，"
            f"{pcb['tracks']} 段布线，{pcb['vias']} 个过孔。"
        )
        labels += sum(len(s["labels"]) for s in b["sheets"].values())
    note = ""
    mic = info["Main"]["pcb"].get("J1202")
    if mic:
        x, y = mic["center_from_lower_left_mm"]
        note = f"""
主板 P12 贴片麦克风 J1202
  共达 {mic["part"]}，采购料号 {mic["lcsc"]}。https://item.szlcsc.com/52862109.html
  主板正面，以板框左下角为原点，中心 X = {x:.2f} mm，Y = {y:.2f} mm。孔位请核对最新面板图与装配记录。
  1 脚中心正极 ECM_SIG，2 脚外环负极 ECM_RET。按原布局保留布线、过孔和网络。
  待手工布线的麦克风网络为 {", ".join(mic["pending_nets"]) or "无"}。请留意旧位置的线尾和过孔。
  2 脚的零尺寸编号已改为原负极开窗内的 6 mil 焊盘。外环铜形和四处阻焊、钢网开窗已核对。
  共达手册图 10-1 的焊盘内孔改为焊盘外引线，外环在下侧留出线口。投板前核对工艺及钢网。
"""
    return b"\xef\xbb\xbf" + crlf(f"""BenchScope 双板工程   |   Altium Designer   |   评审版
嘉立创原生工程版本 {checks["source_revision"]}

打开
  解压整个目录。用 Altium Designer 打开 BenchScope.DsnWrk 可同时载入两板。
  也可分别打开 Main\\Main.PrjPcb 和 Base\\Base.PrjPcb。保留各自的 Schematic 子目录。
  原理图和 PCB 均为嘉立创导出的 Altium ASCII 格式，可在 AD 中另存为二进制格式。

{chr(10).join(titles)}
{note}
底板与原理图的已有差异
  待放置 {len(base["unplaced"])} 个位号，板上另有 {len(base["pcb_only"])} 个旧位号。
  有 {len(base["changed_devices_or_footprints"])} 个器件或封装变化，{len(base["changed_pad_nets"])} 个焊盘网络变化。
  嘉立创底板检查记录中有 {base["pcb"]["drc"].get("Netlist Error", 0)} 项 Netlist Error。差异逐项见 Review\\base-pcb-delta.csv。
  F201、R209 首件留空。请在评审差异和封装后再执行工程变更，避免直接覆盖现有底板布线。

导出处理和核对范围
  图框按原工程 A3 尺寸恢复。根据逐脚连接补回 {labels} 个丢失的局部网名，重读各页网表并核对 NC。
  保留布线、孔位和铜面。修正过孔钻径的导出舍入、主板两处内开槽和内层地铜避空。
  底板 U201 的 1、9、16、24 脚使用原异形铜皮内的 6 mil 编号焊盘，需在 AD 检查阻焊及钢网。
  主板按四层恢复。源 API 只返回两段介质，暂按对称结构补一层 0.48 mm PP，使总厚为 1.60 mm。
  该厚度用于结构评审，生产前应向板厂确认叠层、介质与阻抗。底板按原双层数据导出。
  Review\\checks.json 记录原始叠层、逐页统计、PCB 记录比对和文件校验值。
  Review\\footprint-links.csv 逐位号对照原理图模型名与板上封装名。相同名称仍需检查封装实物尺寸。
  本包未附独立器件库、STEP 模型和完整生产规则。底板有 {len(info["Base"]["missing_pattern_names"])} 种封装名未见于现有 PCB。\n  请核对并关联 AD 封装库。缺少板上实例的名称见 checks.json 中的 missing_pattern_names。

后续检查
  已离线核验文件、网表与几何，未在 Altium Designer 内编译或运行 DRC。此版只供迁移与评审。
  在 AD 中先检查项目编译、跨页网络和器件链接。核实层叠、开槽、异形焊盘及规则后再重铺铜和运行 DRC。
  仅供离线评审，不可直接投板、上电或连接被测设备。嘉立创原生工程仍是设计源。未经上述处理的官方导出另存为同名 -original.zip。
""")


def prepare(project, archive_path):
    rev, reports = source_state(project)
    targets = defaultdict(dict)
    for r in table(project.power / "pinmap.csv"):
        k = r["位号"], r["引脚"]
        require(k not in targets[r["页"]], r["页"], k)
        targets[r["页"]][k] = r["网络 / NC"]
    require(set(targets) == {pg for board in reports.values() for pg in board["pages"]}, "page list")
    files = {"BenchScope.DsnWrk": crlf(GROUP)}
    checks = {
        "source_revision": rev,
        "original_zip_sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
        "altium_compiled": False,
        "ready_for_fabrication": False,
        "main_review_stack": "1.60 mm assuming an extra outer 0.48 mm PP layer",
        "boards": {},
    }
    csv_out = io.StringIO(newline="")
    writer = csv.writer(csv_out)
    writer.writerow(["板", "页", "位号", "原理图封装名", "PCB 封装名"])
    with zipfile.ZipFile(archive_path) as archive:
        require(archive.testzip() is None, "damaged JLC export")
        for name in ("Main", "Base"):
            docs, links, info = convert_board(project, archive, name, reports[name], targets)
            files.update(docs)
            writer.writerows(links)
            checks["boards"][name] = info
    files["Review/footprint-links.csv"] = csv_out.getvalue().encode("utf-8-sig")
    files["Review/base-pcb-delta.csv"] = (project.power / "base-pcb-delta.csv").read_bytes()
    files["README.txt"] = review_text(checks, reports["Base"])
    checks["sha256"] = {path: hashlib.sha256(data).hexdigest() for path, data in files.items()}
    files["Review/checks.json"] = json.dumps(checks, ensure_ascii=False, indent=2).encode("utf8")
    check_files(files)
    return files


def check_files(files):
    """Validate the project group and all case-sensitive document links from the delivery."""
    require(len(files) == len({k.lower() for k in files}) and all(files.values()), "duplicate or empty")
    checks = json.loads(files["Review/checks.json"])
    for name, digest in checks["sha256"].items():
        require(hashlib.sha256(files[name]).hexdigest() == digest, name, "hash")
    group = ini(files["BenchScope.DsnWrk"])
    seen = set()
    for i, bn in enumerate(("Main", "Base"), 1):
        path = PureWindowsPath(group[f"Project{i}"]["ProjectPath"])
        require(path.as_posix() == f"{bn}/{bn}.PrjPcb", path)
        proj = ini(files[path.as_posix()])
        names = []
        for sec in proj.sections():
            if not sec.startswith("Document"):
                continue
            doc = path.parent / proj[sec]["DocumentPath"]
            data = files[doc.as_posix()]
            uid = fields(data.partition(b"\r\n")[0].decode("utf8"))["UNIQUEID"]
            require(uid == proj[sec]["UniqueId"] and uid not in seen, doc, uid)
            names.append(doc.stem)
            seen.add(uid)
        require(names == [*checks["boards"][bn]["sheets"], bn], bn, names)
    require(len(seen) == sum(x.endswith((".SchDoc", ".PcbDoc")) for x in files), "unlinked documents")


def publish(files, archive_path, destination):
    """Never overwrite a previously opened or edited AD project."""
    folder = destination.name
    archive = destination.with_suffix(".zip")
    original = destination.with_name(folder + "-original.zip")
    for path in (archive, original, destination):
        if path.exists():
            raise FileExistsError(path)
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED, compresslevel=8) as bundle:
        for path, data in files.items():
            bundle.writestr(folder + "/" + path, data)
    destination.parent.mkdir(exist_ok=True, parents=True)
    with archive.open("xb") as out:
        out.write(package.getvalue())
    with zipfile.ZipFile(archive) as bundle:
        require(bundle.testzip() is None, "zip crc")
        extracted = {n.removeprefix(folder + "/"): bundle.read(n) for n in bundle.namelist()}
        require(extracted == files, "archive mismatch")
        check_files(extracted)
        destination.mkdir()
        bundle.extractall(destination.parent)
    require(all((destination / n).read_bytes() == b for n, b in files.items()), "on-disk mismatch")
    with original.open("xb") as out:
        out.write(archive_path.read_bytes())
    require(original.read_bytes() == archive_path.read_bytes(), "raw copy")
    print(destination / "BenchScope.DsnWrk")
    print(archive, archive.stat().st_size)
    print(original, original.stat().st_size)
