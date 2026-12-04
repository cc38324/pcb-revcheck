"""Compile a reviewed land-pattern drawing and check a native PartsLib footprint."""

import argparse
import json
import math
import sys
from pathlib import Path

from _shared import read_json, require_text, write_json
from netlist import sexpr

MIL = 0.0254
UNIT = {"mm": 1.0, "mil": MIL, "in": 25.4}
SHAPES = {"RECT", "OVAL", "ELLIPSE"}
DECODER = json.JSONDecoder()


def num(value, field, *, positive=False):
    if type(value) not in (float, int) or not math.isfinite(value) or positive and value <= 0:
        raise ValueError(f"{field} 需要{'正' if positive else '有限'}数值")
    return float(value)


def pair(value, field, *, positive=False):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{field} 需要两个坐标或尺寸")
    return tuple(num(x, field, positive=positive) for x in value)


def evidence(path: Path):
    src = read_json(path)
    if not isinstance(src, dict) or src.get("schema") != "reviewed-land-pattern/v1":
        raise ValueError("需要 reviewed-land-pattern/v1 格式")
    for key in ("name", "manufacturer", "mpn", "package", "source", "drawing_locator"):
        require_text(src.get(key), key)
    if src.get("unresolved") != []:
        raise ValueError("尺寸或方向还有待确认项，不能生成可用封装")
    if src.get("unit") not in UNIT:
        raise ValueError("unit 只接受 mm、mil 或 in")
    scale = UNIT[src["unit"]]
    view, mirror, angle = src.get("view"), src.get("mirror"), src.get("rotation", 0)
    if view not in ("top", "bottom") or (view == "top" and mirror is not None) or (
        view == "bottom" and mirror not in ("x", "y")
    ):
        raise ValueError("必须明确 top 或 bottom。底视要指定镜像坐标 x 或 y，顶视不能再镜像")
    if type(angle) is not int or angle not in (0, 90, 180, 270):
        raise ValueError("rotation 是镜像后逆时针旋转的角，只接受 0/90/180/270")
    origin = pair(src.get("origin", [0, 0]), "origin")
    expected = src.get("expected_pins")
    if not isinstance(expected, list) or not expected:
        raise ValueError("expected_pins 必须列全芯片脚号和实际存在的 EP")
    pins = [require_text(pin, "脚号") for pin in expected]
    if len(set(pins)) != len(pins) or src.get("pin1") not in pins:
        raise ValueError("脚号重复或未明确 Pin 1 / A1")

    def converted(p):
        x, y = (p[0] - origin[0]) * scale, (p[1] - origin[1]) * scale
        x, y = (-x if mirror == "x" else x), (-y if mirror == "y" else y)
        for _ in range(angle // 90):
            x, y = -y, x
        return round(x, 8), round(y, 8)

    layout = {}
    rows = src.get("pads")
    if not isinstance(rows, list):
        raise ValueError("缺少 pads")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("焊盘记录应为对象")
        pin = require_text(row.get("pin"), "pads[].pin")
        if pin in layout:
            raise ValueError(f"重复焊盘 {pin}")
        xy = converted(pair(row.get("at"), f"{pin}.at"))
        w, h = (v * scale for v in pair(row.get("size"), f"{pin}.size", positive=True))
        if angle % 180:
            w, h = h, w
        shape = row.get("shape", "RECT")
        if shape not in SHAPES or (shape == "ELLIPSE" and abs(w - h) > 1e-8):
            raise ValueError(f"{pin} 只支持矩形、长圆或正圆，不推断特殊焊盘")
        radius = num(row.get("radius", 0), "radius") * scale
        if radius < 0 or radius > min(w, h) / 2 or radius and shape != "RECT":
            raise ValueError(f"{pin} 圆角半径无效")
        hole = num(row.get("drill", 0), "drill") * scale
        plated = row.get("plated", True)
        if hole < 0 or hole > min(w, h) or type(plated) is not bool or (not hole and not plated):
            raise ValueError(f"{pin} 孔径或金属化声明无效")
        layout[pin] = {"at": xy, "size": (w, h), "shape": shape, "radius": radius,
                       "drill": hole, "plated": plated if hole else None}
    if set(layout) != set(pins):
        raise ValueError(f"数据手册脚号不匹配，缺 {sorted(set(pins) - layout.keys())}，多 {sorted(layout.keys() - set(pins))}")

    body = [v * scale for v in pair(src.get("body"), "body", positive=True)]
    if angle % 180:
        body.reverse()
    silk = []
    for items in src.get("silk", []):
        if not isinstance(items, list) or len(items) < 2:
            raise ValueError("丝印路径至少需要两点")
        silk.append([converted(pair(p, "silk point")) for p in items])
    return src, layout, body, silk


def compile_footprint(src, expected, body, silk):
    pads, patches = [], {}
    for pin in src["expected_pins"]:
        p = expected[pin]
        w, h = p["size"]
        pads.append([pin, *p["at"], w, h, *([p["drill"]] if p["drill"] else [])])
        base = {"padType": p["shape"], "width": round(w / MIL, 6), "height": round(h / MIL, 6)}
        if p["shape"] == "RECT":
            base["radius"] = round(p["radius"] / MIL, 6)
        patch = {"defaultPad": base}
        if p["plated"] is not None:
            patch["plated"] = p["plated"]
        patches[pin] = patch
    obj = {"name": src["name"], "designator": src.get("designator", "U"),
           "description": f"{src['manufacturer']} {src['mpn']} {src['package']}",
           "unit": "mm", "outline": [-body[0] / 2, -body[1] / 2, *body],
           "pads": pads, "patch": patches}
    if silk:
        obj["silk"] = silk
    return obj


def read_native(path: Path):
    """Read ordinary pads from an EasyEdaTool PartsLib footprint or .efoo/.efoo2."""
    if path.suffix.lower() == ".json":
        v = read_json(path)
        rows = v.get("footprintDoc") if isinstance(v, dict) else None
        if not isinstance(rows, list):
            raise ValueError("JSON 需要 PartsLib 原生 footprintDoc")
    else:
        rows = path.read_text(encoding="utf-8-sig").splitlines()

    active = {}
    scope = None
    clients = ""
    uuid = None
    for line in rows:
        if not line.strip():
            continue
        h, end = DECODER.raw_decode(line.strip())
        payload = line.strip()[end:].lstrip()
        if not payload.startswith("||"):
            raise ValueError("封装记录缺少 ||")
        raw = payload[2:].rstrip("|")
        v = json.loads(raw) if raw else None
        kind = h["type"]
        if kind == "DOCHEAD":
            scope = v.get("docType")
            if scope == "FOOTPRINT":
                if uuid is not None and uuid != v.get("uuid"):
                    raise ValueError("请逐个提供封装文件")
                uuid, clients = v.get("uuid"), v.get("client", "")
            continue
        if scope != "FOOTPRINT" or "id" not in h:
            continue
        ident = h["id"]
        rank = h.get("ticket", 0), clients
        if ident not in active or rank > active[ident][0]:
            active[ident] = rank, kind, v
        elif rank == active[ident][0] and (kind, v) != active[ident][1:]:
            raise ValueError(f"封装记录 {ident} 有相同 ticket 的冲突版本")
    if uuid is None:
        raise ValueError("找不到 FOOTPRINT 文档")
    source = [(kind, v) for _, kind, v in active.values() if isinstance(v, dict)]
    canvas = next((v for kind, v in source if kind == "CANVAS"), {})
    anchor = num(canvas.get("originX", 0), "originX"), num(canvas.get("originY", 0), "originY")
    result = {}
    for kind, v in source:
        if kind != "PAD":
            continue
        pin = require_text(v.get("num"), "焊盘号")
        p = v.get("defaultPad", {})
        shape = p.get("padType")
        angle = num(v.get("padAngle", 0), "padAngle") % 360
        if (shape not in SHAPES or angle not in (0, 90, 180, 270) or v.get("specialPad")
                or v.get("layerId") not in (1, 12)):
            raise ValueError(f"{pin} 是特殊形状、分层或非正交焊盘，请叠图逐层核对")
        sizes = [num(p.get(k), k, positive=True) * MIL for k in ("width", "height")]
        if angle % 180:
            sizes.reverse()
        hole = v.get("hole") or {}
        drill = max(num(hole.get("width", 0), "hole.width"), num(hole.get("height", 0), "hole.height")) * MIL
        if drill and (hole.get("holeType") != "ROUND" or any(v.get(k) for k in ("padOffsetX", "padOffsetY"))):
            raise ValueError(f"{pin} 有槽孔或偏心孔，请按原图检查")
        if pin in result:
            raise ValueError(f"封装有重复 {pin}，不能按脚号一对一核对")
        result[pin] = {"at": tuple((num(v.get(k), k) - a) * MIL
                                 for k, a in zip(("centerX", "centerY"), anchor)),
                       "size": tuple(sizes), "shape": shape,
                       "radius": num(p.get("radius", 0), "radius") * MIL,
                       "drill": drill, "plated": v.get("plated") if drill else None}
    if not result:
        raise ValueError("封装没有可核对焊盘")
    return result


def read_kicad(path: Path):
    """Read pad geometry only, leaving artwork and bindings in the downloaded file."""
    root = sexpr(path.read_text(encoding="utf-8-sig"))
    if root[0] not in ("footprint", "module"):
        raise ValueError("不是 KiCad .kicad_mod 封装")
    result = {}
    for pad in root:
        if not isinstance(pad, list) or not pad or pad[0] != "pad":
            continue
        _, pin, kind, shape, *items = pad
        pin = require_text(pin, "KiCad 焊盘号")
        if pin in result:
            raise ValueError(f"KiCad 有重复焊盘 {pin}，请手工核对多图元焊盘")
        props = {x[0]: x[1:] for x in items if isinstance(x, list) and x}
        at, size, layers = props["at"], props["size"], props["layers"]
        angle = num(float(at[2]), "padAngle") % 360 if len(at) > 2 else 0
        if (angle not in (0, 90, 180, 270) or kind not in ("smd", "thru_hole", "np_thru_hole")
                or kind == "smd" and "F.Cu" not in layers or "padstack" in props):
            raise ValueError(f"{pin} 有特殊层、类型或角度，请在原 CAD 工具内核对")
        mapping = {"rect": "RECT", "roundrect": "RECT", "oval": "OVAL", "circle": "ELLIPSE"}
        if shape not in mapping:
            raise ValueError(f"{pin} 有特殊形状 {shape}，请在原 CAD 工具内核对")
        w, h = pair([float(x) for x in size], "size", positive=True)
        if angle % 180:
            w, h = h, w
        ratio = num(float(props["roundrect_rratio"][0]), "roundrect_rratio") if shape == "roundrect" else 0
        if not 0 <= ratio <= 0.5:
            raise ValueError(f"{pin} 的圆角比例无效")
        drill = props.get("drill", [])
        if kind != "smd" and (len(drill) != 1 or drill[0] == "oval"):
            raise ValueError(f"{pin} 存在槽孔或偏移，请在原 CAD 工具内核对")
        d = num(float(drill[0]), "drill", positive=True) if kind != "smd" else 0.0
        x, y = pair([float(v) for v in at[:2]], "at")
        result[pin] = {"at": (x, -y), "size": (w, h), "shape": mapping[shape],
                       "radius": ratio * min(w, h), "drill": d,
                       "plated": (kind == "thru_hole") if d else None}
    if not result:
        raise ValueError("KiCad 封装没有可核对焊盘")
    return result


def align(actual, angle, offset):
    dx, dy = pair(list(offset), "offset")
    for pad in actual.values():
        x, y = pad["at"]
        for _ in range(angle // 90):
            x, y = -y, x
        pad["at"] = x + dx, y + dy
        if angle % 180:
            pad["size"] = pad["size"][::-1]
    return actual


def compare(expected, actual, tolerance):
    num(tolerance, "tolerance", positive=True)
    differences = []
    for pin in sorted(expected.keys() & actual.keys()):
        before, after = expected[pin], actual[pin]
        fields = [k for k in ("shape", "plated") if before[k] != after[k]]
        fields += [k for k in ("radius", "drill") if abs(before[k] - after[k]) > tolerance]
        fields += [k for k in ("at", "size") if max(abs(x - y) for x, y in zip(before[k], after[k])) > tolerance]
        if fields:
            differences.append({"pin": pin, "fields": fields, "expected": before, "actual": after})
    missing, extra = sorted(expected.keys() - actual.keys()), sorted(actual.keys() - expected.keys())
    return {"ok": not (differences or missing or extra), "checked_pads": len(expected.keys() & actual.keys()),
            "tolerance_mm": tolerance, "missing": missing, "extra": extra, "differences": differences,
            "scope": "只核对普通焊盘几何；Pin 1 丝印、阻焊钢网、本体外形、装配朝向须另看图"}


def main(argv=None):
    parser = argparse.ArgumentParser(description="把已核对的手册焊盘图转换为封装定义，或比对网站下载件")
    sub = parser.add_subparsers(dest="cmd", required=True)
    build = sub.add_parser("build", help="生成可放进 EasyEdaTool design.footprints 的 JSON 对象")
    build.add_argument("evidence", type=Path)
    build.add_argument("--out", type=Path, required=True)
    verify = sub.add_parser("check", help="用手册数据逐脚对比原生或 KiCad 封装焊盘")
    verify.add_argument("evidence", type=Path)
    verify.add_argument("actual", type=Path, help="PartsLib footprintDoc JSON、.efoo2 或 .kicad_mod")
    verify.add_argument("--tol-mm", type=float, default=0.02)
    verify.add_argument("--rotate-deg", type=int, choices=(0, 90, 180, 270), default=0,
                        help="实际封装已知的逆时针旋转，不自动拟合")
    verify.add_argument("--offset-mm", type=float, nargs=2, default=(0, 0),
                        help="实际封装旋转后的已知 XY 平移")
    args = parser.parse_args(argv)
    try:
        src, layout, body, silk = evidence(args.evidence)
        if args.cmd == "build":
            write_json(args.out, compile_footprint(src, layout, body, silk))
            print(args.out)
            return 0
        read = read_kicad if args.actual.suffix.lower() == ".kicad_mod" else read_native
        report = compare(layout, align(read(args.actual), args.rotate_deg, args.offset_mm), args.tol_mm)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
        print(f"封装输入错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
