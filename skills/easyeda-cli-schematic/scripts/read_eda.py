"""Read saved EasyEDA Pro schematic documents without an editor or Rust library."""
from collections import defaultdict
from pathlib import Path
import json


def documents(path):
    """Keep live records, including independent library documents."""
    docs = {}
    records = None
    for row in path.read_text(encoding="utf-8-sig").splitlines():
        if not row.strip():
            continue
        header, body = row.split("||", 1)
        header = json.loads(header)
        body = json.loads(body.removesuffix("|") or "null")
        kind, id_ = header["type"], header.get("id", "")
        if kind == "DOCHEAD":
            records = {}
            docs[body["uuid"]] = (body["docType"], records)
        if records is None:
            raise ValueError(f"{path}: record before DOCHEAD")
        ticket = header.get("ticket") or 0
        if id_ and id_ in records and ticket < records[id_][0]:
            continue
        records[id_ or (kind, len(records))] = (ticket, kind, id_, body)
    return {
        uuid: (kind, [(t, i, b) for _, t, i, b in rs.values() if isinstance(b, dict)])
        for uuid, (kind, rs) in docs.items()
    }


def page_rows(docs):
    return next((r for k, r in docs.values() if k == "SCH_PAGE"))


def attributes(rows):
    result = defaultdict(dict)
    for kind, _, body in rows:
        if kind == "ATTR" and body.get("parentId"):
            result[body["parentId"]][body["key"]] = body
    return result


def api_point(body, key_x="x", key_y="y"):
    y = body[key_y]
    if body.get("yAxisDirection") != "up":
        y = -y
    return body[key_x], y


def project_index(path):
    path = Path(path).resolve()
    if path.is_file() and path.suffix == ".eprj3":
        return path
    matches = sorted(path.glob("*.eprj3"))
    if len(matches) != 1:
        raise ValueError(f"{path}: expected exactly one .eprj3")
    return matches[0]


def pages(index, schematic=None):
    idx = json.loads(index.read_text(encoding="utf-8-sig"))["profile"]
    options = {k: v for k, v in idx["schematics"].items()
               if schematic is None or v["name"] == schematic or k == schematic}
    if len(options) != 1:
        raise ValueError("choose exactly one schematic with --schematic")
    uid, info = next(iter(options.items()))
    rows = [r for r in idx["sheets"].values() if r.get("schematic_uuid") == uid]
    rows.sort(key=lambda r: (r.get("zIndex") or 0, r["title"]))
    if not rows:
        raise ValueError("no schematic pages")
    folder = index.parent / "sch" / info["name"]
    return [(r["title"], r["uuid"], folder / (r["title"] + ".esch2")) for r in rows]


def json_write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")
