"""Small synthetic EasyEDA journals, expressed in millimetres."""

import json

MILS = 0.0254
PCB_ID = "1000000000000001"


def rec(kind, ticket, key, body):
    header = {"type": kind, "ticket": ticket}
    if key is not None:
        header["id"] = key
    payload = "" if body is None else json.dumps(body)
    return json.dumps(header) + "||" + payload + "|\n"


def head(kind, key=PCB_ID, client="fixture"):
    return rec("DOCHEAD", 1, None, {"docType": kind, "uuid": key, "client": client})


def attr(ticket, part, key, value):
    return rec("ATTR", ticket, f"{part}-{key}", {"parentId": part, "key": key, "value": value})


def place(part, ref, footprint, x, y, angle=0, side=1, ticket=1):
    return (rec("COMPONENT", ticket, part, {"x": x / MILS, "y": y / MILS, "angle": angle, "layerId": side})
            + attr(ticket + 1, part, "Designator", ref) + attr(ticket + 2, part, "Footprint", footprint))


def pad(pin="1", x=0, y=0, width=1, height=1, drill=0, plated=True, layer=None, **extra):
    return {
        "num": pin, "centerX": x / MILS, "centerY": y / MILS, "layerId": layer or (12 if drill else 1),
        "padAngle": 0, "defaultPad": {"padType": "ELLIPSE", "width": width / MILS, "height": height / MILS},
        "hole": {"holeType": "ROUND", "width": drill / MILS, "height": drill / MILS} if drill else None,
        "plated": plated, **extra,
    }


def net(ticket, part, pin, element, value):
    return rec("PAD_NET", ticket, json.dumps(["PAD_NET", part, pin, element]), {"padNet": value})


def rect(x, y, w, h):
    return ["R", x / MILS, (y + h) / MILS, w / MILS, h / MILS, 0, 0]


def outline(x=-10, y=-10, w=40, h=30, ticket=100):
    return rec("POLY", ticket, "board-outline",
               {"layerId": 11, "polyType": "BOARD_OUTLINE", "path": rect(x, y, w, h)})
