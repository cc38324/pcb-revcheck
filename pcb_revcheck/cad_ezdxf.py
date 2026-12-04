"""DXF reader and DWG adapter. ezdxf is imported only when CAD is requested."""

import shutil
import subprocess
from math import dist, tau
from pathlib import Path
from tempfile import TemporaryDirectory

from .cad import ANNOTATIONS, CAD_CHORD_MM, CadEntity, Circle, Drawing
from .eda import InputError
from .geometry import EPS, arc, number

UNIT_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8, "mil": 0.0254}
_COMMON_CODES = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}


def _read_dxf(path: Path, override: str | None, *, name: str, reader: str) -> Drawing:
    try:
        import ezdxf
        from ezdxf import units
    except ImportError as exc:
        raise InputError('CAD 读取需要 ezdxf，请运行 python -m pip install ".[cad]"') from exc

    try:
        doc = ezdxf.readfile(path)
        code = doc.units
        label = override or _COMMON_CODES.get(code)
        if label in UNIT_MM:
            scale = UNIT_MM[label]
        else:
            try:
                scale = units.conversion_factor(code, units.MM)
                label = units.decode(code)
            except (TypeError, ValueError, IndexError) as exc:
                raise InputError(f"{name} 未声明可识别的 CAD 单位（$INSUNITS={code}），请指定 --units") from exc
        layers = {layer.dxf.name.casefold(): layer.dxf.name for layer in doc.layers}
        entities = tuple(_walk(doc.modelspace(), layers, scale, ezdxf.DXFError))
        return Drawing(name, reader, label, scale, tuple(sorted(layers.values(), key=str.casefold)), entities)
    except ezdxf.DXFError as exc:
        raise InputError(f"{name} 不是有效或受支持的 DXF：{exc}") from exc


def read_dxf(path: Path, units: str | None, converter: str | None = None) -> Drawing:
    return _read_dxf(path, units, name=path.name, reader="ezdxf")


def read_dwg(path: Path, units: str | None, converter: str | None = None) -> Drawing:
    executable = shutil.which(converter or "dwg2dxf")
    if not executable:
        raise InputError("DWG 需要 LibreDWG 的 dwg2dxf，在 PATH 安装它或使用 --dwg-converter 指定可执行文件")
    program = Path(executable).resolve()
    source = path.resolve()
    flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    with TemporaryDirectory(prefix="pcb-revcheck-dwg-") as tmp:
        directory = Path(tmp)
        # Short ASCII scratch names also work with Windows converter builds that use narrow argv.
        original, result = directory / "input.dwg", directory / "converted.dxf"
        shutil.copyfile(source, original)
        try:
            command = [str(program), "-o", result.name, original.name]
            completed = subprocess.run(command, cwd=directory, capture_output=True, timeout=45,
                                       check=False, creationflags=flags)
        except subprocess.TimeoutExpired as exc:
            raise InputError("DWG 转换超过 45 秒，请检查图纸或先另存 DXF") from exc
        except OSError as exc:
            raise InputError(f"无法启动 dwg2dxf：{exc}") from exc
        if completed.returncode != 0 or not result.is_file():
            detail = (completed.stderr or completed.stdout).decode("utf-8", errors="replace").strip()
            detail = " ".join(detail.split())[:300]
            raise InputError(f"DWG 转换失败（退出码 {completed.returncode}）{f'：{detail}' if detail else ''}")
        return _read_dxf(result, units, name=path.name, reader="LibreDWG + ezdxf")


def _walk(entities, layers, scale, dxf_error, parent_layer="0", parent_handle="", trail=()):
    def layer_for(e):
        layer = e.dxf.layer if e.dxf.is_supported("layer") else "0"
        if layer == "0":
            layer = parent_layer
        return layers.setdefault(layer.casefold(), layer)

    for i, e in enumerate(entities, 1):
        kind, layer = e.dxftype(), layer_for(e)
        raw_handle = e.dxf.handle or str(i)
        handle = f"{parent_handle}/{raw_handle}" if parent_handle else raw_handle
        try:
            if kind in ANNOTATIONS:
                yield CadEntity(layer, kind, handle)
            elif kind == "INSERT":
                name = e.dxf.name
                if name.casefold() in trail or len(trail) >= 24:
                    raise ValueError(f"块参照循环或嵌套过深：{name}")
                if e.block() is None:
                    raise ValueError(f"缺少块定义 {name}")
                if e.block().block.is_xref or e.block().block.is_xref_overlay:
                    raise ValueError(f"外部参照 {name} 须先绑定为本地块")
                skipped = []
                refs = e.multi_insert() if e.mcount > 1 else (e,)
                for j, ref in enumerate(refs, 1):
                    virtual = ref.virtual_entities(
                        skipped_entity_callback=lambda obj, why: skipped.append((obj, why))
                    )
                    yield from _walk(virtual, layers, scale, dxf_error, layer, f"{handle}-{j}",
                                     (*trail, name.casefold()))
                for obj, why in skipped:
                    yield CadEntity(layer_for(obj) if obj.dxf.layer != "0" else layer,
                                    obj.dxftype(), handle, problem=str(why))
            elif kind == "CIRCLE":
                _plane(e.dxf.extrusion)
                x, y = _xy((e.ocs().to_wcs(e.dxf.center),), scale)[0]
                r = number(e.dxf.radius * scale, "圆半径")
                points = arc((x, y), r, 0, tau, CAD_CHORD_MM)
                yield CadEntity(layer, kind, handle, ((*points[:-1], points[0]),), Circle((x, y), 2 * r))
            elif kind in {"LWPOLYLINE", "POLYLINE"}:
                if kind == "POLYLINE" and not e.is_2d_polyline:
                    raise ValueError("只支持 2D POLYLINE")
                _plane(e.dxf.extrusion)
                paths = tuple(data for part in e.virtual_entities() if (data := _curve(part, scale)))
                if not paths:
                    raise ValueError("折线没有有效边")
                yield CadEntity(layer, kind, handle, paths)
            elif kind in {"LINE", "ARC", "ELLIPSE", "SPLINE"}:
                points = _curve(e, scale)
                if not points:
                    raise ValueError("零长度图元")
                yield CadEntity(layer, kind, handle, (points,))
            else:
                raise ValueError("此图元类型不支持作为板边或安装孔")
        except (ValueError, TypeError, OverflowError, ZeroDivisionError, dxf_error) as exc:
            yield CadEntity(layer, kind, handle, problem=str(exc))


def _plane(normal):
    if max(abs(normal.x), abs(normal.y)) > EPS or abs(normal.z) <= EPS:
        raise ValueError("不在平行于 XY 的平面")


def _xy(points, scale):
    points = tuple(points)
    if not points:
        raise ValueError("图元没有坐标")
    z = number(points[0].z * scale, "Z")
    if any(abs(number(p.z * scale, "Z") - z) > 1e-5 for p in points):
        raise ValueError("图元不是平行于 XY 的平面几何")
    return tuple((number(p.x * scale, "X"), number(p.y * scale, "Y")) for p in points)


def _curve(entity, scale):
    kind = entity.dxftype()
    if kind == "LINE":
        points = _xy((entity.dxf.start, entity.dxf.end), scale)
        return points if dist(*points) > EPS else ()
    if kind in {"ARC", "ELLIPSE"}:
        _plane(entity.dxf.extrusion)
    points = _xy(entity.flattening(CAD_CHORD_MM / scale), scale)
    if len(points) < 2:
        raise ValueError("曲线没有有效边")
    if dist(points[0], points[-1]) <= EPS:
        # Snap closed circles/ellipses after flattening.
        points = (*points[:-1], points[0])
    return points
