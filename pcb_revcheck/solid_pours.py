"""Decode saved solid GND pours and their voids for the four-layer Main profile.

Imported only by consumers with the optional Shapely dependency.
"""

import json
import math
from functools import lru_cache

import shapely as sh
from shapely.geometry import Polygon

# One POURED coordinate unit is 10 mil. eda_paths consumes mil and has a
# 0.002 mm arc tolerance. Oversample to 0.0002 mm for clearance checks.
_SCALE = 10


def _rings(paths):
    from .geometry import eda_paths

    if not paths or any(not isinstance(r, list) or not r for r in paths):
        raise ValueError("Missing native GND fill paths")
    converted = []
    for path in paths:
        tokens = []
        for i, value in enumerate(path):
            if isinstance(value, str):
                if value not in ("ARC", "L"):
                    raise ValueError(f"Unsupported POURED token {value!r}")
                tokens.append(value)
            elif isinstance(value, (float, int)) and math.isfinite(value):
                # The sweep after ARC is in degrees.
                tokens.append(value if i and path[i - 1] == "ARC" else value * 10 * _SCALE)
            else:
                raise ValueError("Invalid native GND coordinate")
        converted.append(tokens)
    return [[(x / _SCALE, y / _SCALE) for x, y in ring] for ring in eda_paths(converted)]


@lru_cache(maxsize=4)
def _decode(source):
    from .geometry import eda_paths

    result = []
    for layer, path, bodies in json.loads(source):
        rings = eda_paths(path)
        if len(rings) != 1:
            raise ValueError("Unexpected Main GND outline")
        boundary = Polygon(rings[0])
        if not boundary.is_valid or boundary.is_empty or not bodies:
            raise ValueError(f"Missing or invalid GND region on layer {layer}")
        for fill in bodies:
            if fill.get("fill") is not True or fill.get("strokeWidth") != 0:
                raise ValueError("Expected a solid native polygon without a stroke")
            rings = _rings(fill["path"])
            shape = Polygon(rings[0], rings[1:])
            if shape.is_empty or not shape.is_valid or not boundary.covers(shape):
                raise ValueError(f"Invalid GND geometry on L{layer}: {sh.is_valid_reason(shape)}")
            sh.prepare(shape)
            result.append(("GND", (layer,), shape, None))
    return tuple(result)


def inner_ground(g, layers=(15, 16)):
    """One independent electrical node for each solid polygon, including holes."""
    bounds = {r.id: r.body for r in g.doc.active("POUR")}
    fills = {}
    for row in g.doc.active("POURED"):
        key = json.loads(row.id)
        if not isinstance(key, list) or len(key) != 2 or key[0] != "POURED" or key[1] in fills:
            raise ValueError(f"Unexpected poured-copper ID {row.id}")
        fills[key[1]] = row.body["pourFill"]
    if not bounds and not fills:
        return ()
    if g.name != "Main" or bounds.keys() != fills.keys():
        raise ValueError("Missing or stale native pours. Rebuild both GND layers.")
    rows = []
    for key, envelope in bounds.items():
        layer = envelope["layerId"]
        if (
            envelope["netName"] != "GND"
            or envelope.get("keepIsland") is not False
            or envelope["pourType"]["pourType"] != "SOLID"
        ):
            raise ValueError(f"Expected a solid GND reference region on L{layer}")
        rows.append((layer, envelope["path"], fills[key]))
    if sorted(x[0] for x in rows) != list(layers):
        raise ValueError("Expected one Main GND region on each inner layer")
    return _decode(json.dumps(rows, separators=(",", ":"), allow_nan=False))
