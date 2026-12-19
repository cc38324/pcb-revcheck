"""Extract electrical inventory and reusable library documents, not page layout."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from read_eda import attributes, documents, json_write, page_rows, pages, project_index


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def map_nets(native):
    """Import the compact list returned by native SCH_ManufactureData."""
    result = {}
    for ref, pin, net in native["pins"]:
        key = str(ref), str(pin)
        if not net or key in result:
            raise ValueError(f"invalid or repeated native pin {key}")
        result[key] = str(net)
    return result


def native_inventory(netlist):
    """Accept the stock JLCEDA JSON export or the compact CLI readback."""
    if "components" not in netlist:
        return netlist
    parts, pins = [], []
    for comp in netlist["components"].values():
        ref = comp["props"]["Designator"]
        parts.append(ref)
        for pin, row in comp.get("pinInfoMap", {}).items():
            if row.get("net"):
                pins.append([ref, pin, row["net"]])
    return {"parts": parts, "pins": pins}


def symbol_pins(rows, unit):
    """Get terminals only from a symbol definition, never placed pin coordinates."""
    a = attributes(rows)
    found = {}
    for k, i, b in rows:
        if k != "PIN" or b.get("partId") != unit:
            continue
        no = str(a[i].get("Pin Number", {}).get("value") or "").strip()
        if not no:
            if b.get("display") is False:
                continue
            raise ValueError(f"{unit}: symbol pin without a number ({i})")
        if no in found:
            raise ValueError(f"{unit}: repeated pin {no}")
        found[no] = (i, b)
    return found


def extract(project, exported, name, *, schematic=None):
    index = project_index(project)
    notes = native_inventory(read_json(exported))
    expected = {str(x) for x in notes["parts"]}
    connections = map_nets(notes)
    if not expected or len(expected) != len(notes["parts"]):
        raise ValueError("native netlist has no parts or repeated designators")
    defs, parts = {}, {}
    explicit_nc = set()
    for _, _, p in pages(index, schematic):
        docs = documents(p)
        for u, (k, rows) in docs.items():
            if k in ("SYMBOL", "DEVICE", "FOOTPRINT"):
                defs.setdefault(u, {"type": k, "rows": rows})
        rows = page_rows(docs)
        a = attributes(rows)
        for k, i, b in rows:
            if k != "COMPONENT":
                continue
            at = a[i]
            def val(q):
                return at.get(q, {}).get("value")
            ref = val("Designator")
            if ref not in expected:
                continue
            info = {"device": val("Device"), "symbol": val("Symbol"),
                    "footprint": val("Footprint"), "unit": b.get("partId")}
            sym = defs.get(info["symbol"])
            if not sym or not info["device"] or not info["unit"]:
                raise ValueError(f"{ref}: no resolved device/symbol/unit")
            definition = defs.get(info["device"], {})
            meta = next((r for k, _, r in definition.get("rows", []) if k == "META"), {})
            mpn = (meta.get("attributes") or {}).get("Manufacturer Part") or meta.get("title") or ""
            value = val("Value") or (meta.get("attributes") or {}).get("Value") or meta.get("title") or ""
            record = parts.setdefault(ref, {"ref": ref, "units": [], "mpn": mpn,
                                             "value": value, "nets": {}, "nc": []})
            if any(x["unit"] == info["unit"] for x in record["units"]):
                raise ValueError(f"{ref}: repeated symbol unit {info['unit']}")
            record["units"].append(info)
            for pin, (pid, _) in symbol_pins(sym["rows"], info["unit"]).items():
                attr = a.get(f"{i}-{pid}", {}).get("NO_CONNECT", {})
                if attr.get("value") in (True, "yes", "true", "1"):
                    explicit_nc.add((ref, pin))
    if set(parts) != expected:
        raise ValueError(f"missing native devices: {sorted(expected-set(parts))}")
    for (ref, pin), net in connections.items():
        if ref not in parts:
            raise ValueError(f"connection without a device: {ref}.{pin}")
        parts[ref]["nets"][pin] = net
    for ref, pin in explicit_nc:
        if pin in parts[ref]["nets"]:
            raise ValueError(f"{ref}.{pin}: explicitly NC and assigned a net")
        parts[ref]["nc"].append(pin)
    used = {x[k] for part in parts.values() for x in part["units"]
            for k in ("symbol", "device", "footprint") if x.get(k)}
    if not used <= defs.keys():
        raise ValueError(f"missing library definitions: {sorted(used-defs.keys())[:8]}")
    for part in parts.values():
        part["units"].sort(key=lambda x: (x["unit"], x["symbol"]))
        part["nc"].sort()
    manifest = {"schema": 1, "project": name, "parts": [parts[k] for k in sorted(parts)]}
    catalog = {"schema": 1, "documents": {k: defs[k] for k in sorted(used)}}
    return manifest, catalog


def main():
    p = argparse.ArgumentParser(description="提取接线、器件身份和库定义，不传出旧图页、摆放或导线几何")
    p.add_argument("project", type=Path)
    p.add_argument("--schematic", help="多原理图工程指定原理图名称或 UUID，网表须来自同一原理图")
    p.add_argument("--native-netlist", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--name", required=True)
    a = p.parse_args()
    data, lib = extract(a.project, a.native_netlist, a.name, schematic=a.schematic)
    a.out.mkdir(parents=True, exist_ok=False)
    json_write(a.out/"circuit.json", data)
    json_write(a.out/"catalog.json", lib)
    print(f"{len(data['parts'])} 个器件，{sum(len(x['nets']) for x in data['parts'])} 个已接网引脚")


if __name__ == "__main__":
    main()
