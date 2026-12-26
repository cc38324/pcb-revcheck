"""Fetch public EasyEDA STEP geometry by exact part or model ID; cache by content."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.request import Request, urlopen


PART_URL = "https://easyeda.com/api/products/{}/components"
STEP_URL = "https://modules.easyeda.com/qAxj6KHrDKw4blvCG8QJPs7Y/{}"
SEARCH_URL = "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList"
CODE = re.compile(r"C[0-9]+")
UUID = re.compile(r"[0-9a-f]{32}")
HYPHENATED_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
DIGEST = re.compile(r"[0-9a-f]{64}")
SOURCE = "嘉立创EDA/EasyEDA官方库 · https://lceda.cn/ · https://easyeda.com/"


def _read(url, *, body=None, limit=16 << 20):
    headers = {"User-Agent": "pcb-revcheck/0.1", "Accept": "*/*"}
    data = None
    if body is not None:
        headers.update({"Content-Type": "application/json", "Origin": "https://jlcpcb.com",
                        "Referer": "https://jlcpcb.com/parts"})
        data = json.dumps(body).encode()
    with urlopen(Request(url, data=data, headers=headers), timeout=30) as response:
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError(f"response exceeds {limit} bytes: {url}")
    return payload


def validate_step(data):
    """Check the Part 21 envelope, schema, a 3D representation and its geometry."""
    text = data.strip()
    if not text.startswith(b"ISO-10303-21;") or not text.endswith(b"END-ISO-10303-21;"):
        raise ValueError("missing STEP Part 21 header or terminator")
    # Ignore descriptions, quoted product names and comments when locating records.
    records = re.sub(rb"/\*.*?\*/|'(?:''|[^'])*'", b"''", text, flags=re.S)
    section = re.fullmatch(rb"ISO-10303-21;\s*HEADER\s*;(.*?)ENDSEC\s*;\s*DATA\s*;"
                           rb"(.*?)ENDSEC\s*;\s*END-ISO-10303-21;", records, re.S | re.I)
    if not section or not re.search(rb"\bFILE_SCHEMA\s*\(", section[1], re.I):
        raise ValueError("invalid STEP header or data section")
    if not (re.search(rb"#\d+\s*=\s*(?:MANIFOLD_SOLID_BREP|BREP_WITH_VOIDS|FACETED_BREP|"
                      rb"SHELL_BASED_SURFACE_MODEL|TESSELLATED_SOLID)\s*\(", section[2], re.I)
            and re.search(rb"#\d+\s*=\s*(?:CARTESIAN_POINT|CARTESIAN_POINT_LIST_3D)\s*\(", section[2], re.I)):
        raise ValueError("STEP contains no supported 3D body or coordinates")
    return hashlib.sha256(data).hexdigest()


def _check_solid(path):
    try:
        import cadquery as cq
    except ImportError as exc:
        raise ValueError('install pcb-revcheck[assembly] to validate STEP solids') from exc
    try:
        shape = cq.importers.importStep(str(path)).val()
        if not shape.Solids() or not shape.isValid() or not shape.Volume() > 0:
            raise ValueError('no valid solid volume')
    except Exception as exc:
        raise ValueError('OpenCascade could not validate solid geometry') from exc


def _numbers(value, count):
    values = [float(n) for n in str(value).split(",")]
    if len(values) != count or not all(math.isfinite(n) for n in values):
        raise ValueError(f"invalid model transform: {value!r}")
    return values


def _lookup_part(code):
    url = PART_URL.format(code)
    reply = json.loads(_read(url))
    part = reply.get("result") or {}
    if not reply.get("success") or (part.get("lcsc") or {}).get("number") != code:
        raise ValueError(f"catalog did not return the requested LCSC part {code}")
    spec = part["dataStr"]["head"]["c_para"]
    footprint = part["packageDetail"]
    cad = footprint["dataStr"]
    models = [json.loads(shape.split("~", 1)[1])["attrs"] for shape in cad["shape"]
              if shape.startswith("SVGNODE~")]
    models = [m for m in models if m.get("c_etype") == "outline3D"]
    if len(models) != 1:
        raise ValueError(f"{code}: expected one placed 3D model, found {len(models)}")
    model = models[0]
    uid = str(model["uuid"]).lower()
    mpn = spec.get("Manufacturer Part")
    if not UUID.fullmatch(uid) or not mpn:
        raise ValueError(f"{code}: missing manufacturer part or model UUID")
    head = cad["head"]
    x,y = _numbers(model["c_origin"], 2)
    origin = [round((x-float(head["x"]))*0.254, 5), round((float(head["y"])-y)*0.254, 5)]
    size = [round(_numbers(model[key], 1)[0]*10, 5) for key in ("c_width","c_height")]
    if min(size) <= 0 or not all(math.isfinite(n) for n in origin):
        raise ValueError(f"{code}: invalid placement or footprint dimensions")
    return {"code":code, "mpn":mpn, "manufacturer":spec.get("Manufacturer", ""),
            "package":footprint["title"], "footprint_uuid":footprint["uuid"],
            "owner":footprint["owner"]["uuid"], "lands":sum(s.startswith("PAD~") for s in cad["shape"]),
            "size_mil":size, "model":{"uuid":uid, "title":model["title"], "origin":origin,
                "z":round(_numbers(model["z"], 1)[0]*0.254, 5), "rotation":_numbers(model["c_rotation"], 3)},
            "catalog_url":url}


def _lookup_mpn(mpn):
    matches = set()
    for page in range(1, 6):
        reply = json.loads(_read(SEARCH_URL, body={"keyword":mpn,"currentPage":page,"pageSize":50}))
        info = (reply.get("data") or {}).get("componentPageInfo")
        if not isinstance(info, dict) or not isinstance(info.get("list"), list):
            raise ValueError("missing JLCPCB search results")
        for part in info["list"]:
            code = str(part.get("componentCode", ""))
            if str(part.get("componentModelEn", "")).casefold() == mpn.casefold() and CODE.fullmatch(code):
                matches.add(code)
        if page >= int(info["pages"]):
            break
    else:
        raise ValueError(f"too many catalog results for {mpn!r}; specify an exact LCSC code")
    if len(matches) != 1:
        raise ValueError(f"{mpn}: {len(matches)} exact matches {sorted(matches)}; specify an exact LCSC code")
    return matches.pop()


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    f = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(f.name)
    try:
        with f:
            f.write(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def fetch_step(identifier, cache, *, expected_mpn=None, refresh=False):
    """Return the verified content path, hash, source URL and available catalog placement."""
    cache = Path(cache)
    token = identifier.strip()
    if not token or len(token) > 160 or any(ord(c) < 32 for c in token):
        raise ValueError("an exact LCSC code, MPN or model UUID is required")
    code = token.upper() if CODE.fullmatch(token.upper()) else None
    token_id = token.lower()
    if HYPHENATED_UUID.fullmatch(token_id):
        token_id = token_id.replace("-", "")
    uid = token_id if not code and UUID.fullmatch(token_id) else None
    verify_mpn = expected_mpn or (token if not code and not uid else None)
    if uid and expected_mpn:
        raise ValueError("a model UUID alone cannot verify a manufacturer part")
    if not uid and not code and expected_mpn and token.casefold() != expected_mpn.casefold():
        raise ValueError("the two supplied manufacturer parts differ")
    key = code or uid or "mpn-" + hashlib.sha256(token.casefold().encode()).hexdigest()
    manifest = cache/"records"/(key+".json")

    def cached(path):
        if not path.is_file():
            return None
        row = json.loads(path.read_bytes())
        digest = row["sha256"]
        if not DIGEST.fullmatch(digest):
            raise ValueError("invalid cached STEP digest")
        blob = cache/"objects"/(digest+".step")
        if validate_step(blob.read_bytes()) != digest:
            raise ValueError(f"STEP cache checksum mismatch: {blob}")
        if row.get('validation') != 'OpenCascade solid':
            _check_solid(blob)
        return row

    row = None if refresh else cached(manifest)
    if row is None:
        if uid:
            part = {"model":{"uuid":uid}}
        else:
            part = _lookup_part(code or _lookup_mpn(token))
            wanted = expected_mpn if code else token
            if wanted and wanted.casefold() != part["mpn"].casefold():
                raise ValueError(f"catalog MPN {part['mpn']!r} differs from {wanted!r}")
        uid = part["model"]["uuid"]
        url = STEP_URL.format(uid)
        uuid_record = cache/"records"/(uid+".json")
        known = None if refresh else cached(uuid_record)
        if known:
            if known["model"]["uuid"] != uid:
                raise ValueError("cached STEP UUID mismatch")
            digest = known["sha256"]
        else:
            raw = _read(url, limit=128 << 20)
            digest = validate_step(raw)
            with TemporaryDirectory() as folder:
                local = Path(folder)/'supplier.step'
                local.write_bytes(raw)
                _check_solid(local)
            blob = cache/"objects"/(digest+".step")
            if not blob.is_file() or hashlib.sha256(blob.read_bytes()).hexdigest() != digest:
                _atomic_write(blob, raw)
        base = {"sha256":digest,"step_url":url,"source":SOURCE,"validation":"OpenCascade solid"}
        row = {**base, **part}
        def save(path, record):
            _atomic_write(path, (json.dumps(record, ensure_ascii=False, indent=2)+"\n").encode("utf-8"))
        save(uuid_record, {**base,"model":{"uuid":uid}})
        if "code" in row:
            code_record = cache/"records"/(row["code"]+".json")
            save(code_record, row)
            if manifest != code_record:
                save(manifest, row)
    if (code and row.get("code") != code) or (uid and row["model"]["uuid"] != uid):
        raise ValueError("cached STEP identifier mismatch")
    if verify_mpn and verify_mpn.casefold() != (row.get("mpn") or "").casefold():
        raise ValueError(f"cached part does not match {verify_mpn!r}")
    return {**row, "path":str((cache/"objects"/(row["sha256"]+".step")).resolve())}


def main(argv):
    parser = argparse.ArgumentParser(prog="pcb-revcheck model-fetch",
        description="按精确立创编号、制造商料号或公开 3D UUID 拉取并校验 STEP")
    parser.add_argument("identifier")
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--mpn", help="核对立创编号对应的完整制造商料号")
    parser.add_argument("--refresh", action="store_true", help="重新拉取并校验远端文件")
    args = parser.parse_args(argv)
    try:
        row = fetch_step(args.identifier, args.cache, expected_mpn=args.mpn, refresh=args.refresh)
    except (ValueError, OSError, KeyError, TypeError) as e:
        print(f"STEP acquisition failed: {e}", file=sys.stderr)
        return 2
    print(json.dumps(row, ensure_ascii=False, indent=2))
    return 0
