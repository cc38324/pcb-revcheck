"""Incremental EasyEDA Pro PCB edits. All edits stay in memory until the caller saves."""
import json
from pathlib import Path

from .eda import read_documents


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _line(header, body):
    return _json(header) + "||" + _json(body if body is not None else "") + "|\n"


def _engineering_record(kind, body):
    if kind == "META":
        attrs = body.get("attributes", {})
        return {k:attrs[k] for k in ("Symbol","Footprint") if k in attrs}
    if kind == "CANVAS":
        return {k:body.get(k,0) for k in ("originX","originY")}
    return {k:v for k,v in body.items() if k not in {"zIndex","locked"}}


class NativeEco:
    """Keep unrelated records intact and address changes by native document/record IDs."""

    def __init__(self, text: str, path: Path):
        self.pcb, self.documents = read_documents(text, path)
        self._lines = text.splitlines(keepends=True)
        self._known = set()
        self._signatures = {}
        active = None
        symbol_rows = {}
        for line in self._lines:
            if not line.strip():
                continue
            raw, body = line.split("||", 1)
            head = json.loads(raw)
            if head["type"] == "DOCHEAD":
                data = json.loads(body.rstrip().removesuffix("|"))
                active = data["docType"], data["uuid"]
                client = data.get("client","")
                self._known.add(active)
            elif active and active[0] == "SYMBOL":
                key = head["id"]
                rev = head["ticket"], client
                records = symbol_rows.setdefault(active,{})
                if key not in records or rev > records[key][0]:
                    payload = json.loads(body.rstrip().removesuffix("|") or "null")
                    records[key] = (rev,head["type"],payload)
        for key, rows in symbol_rows.items():
            self._signatures[key] = {(k,i):_engineering_record(k,v) for i,(_,k,v) in rows.items()
                                     if isinstance(v,dict)}
        self._extra_docs = []
        self._added = {}
        self._updated = {}
        self._ticket = self.pcb.max_ticket

    def include(self, rows):
        """Embed a complete native catalog document when its UUID is absent."""
        rows = list(rows)
        kind, _, doc = rows[0]
        if kind != "DOCHEAD":
            raise ValueError("library document must begin with DOCHEAD")
        key = doc["docType"], doc["uuid"]
        signature = {(k,i):_engineering_record(k,v) for k,i,v in rows[1:]}
        if key in self._known:
            if key not in self._signatures:
                previous = self.documents[key]
                self._signatures[key] = {(r.kind,r.id):_engineering_record(r.kind,r.body)
                                         for r in previous.active()}
            if self._signatures[key] != signature:
                raise ValueError(f"existing native library UUID has conflicting content: {key}")
            return
        if key[0] not in {"SYMBOL", "DEVICE", "FOOTPRINT"}:
            raise ValueError(f"unsupported library document {key}")
        self._known.add(key)
        self._signatures[key] = signature
        for ticket, (kind, ident, body) in enumerate(rows, 1):
            header = {"type": kind, "ticket": ticket}
            if kind != "DOCHEAD":
                header["id"] = ident
            self._extra_docs.append(_line(header, body))

    def change(self, row, body):
        """Replace the winning PCB record. None writes a native deletion tombstone."""
        if self.pcb.records.get(row.id) != row:
            raise ValueError(f"record is not the active PCB revision: {row.id}")
        header = json.loads(self._lines[row.line - 1].split("||", 1)[0])
        self._updated[row.line - 1] = _line(header, body)

    def add(self, kind, ident, body):
        if ident in self.pcb.records or ident in self._added:
            raise ValueError(f"native record already exists: {ident}")
        self._ticket += 1
        self._added[ident] = _line({"type": kind, "ticket": self._ticket, "id": ident}, body)

    def render(self):
        result = [self._updated.get(i, line) for i, line in enumerate(self._lines)]
        end = self.pcb.end_line
        if end and not result[end - 1].endswith("\n"):
            result[end - 1] += "\n"
        result[end:end] = self._added.values()
        start = self.pcb.header_lines[0]
        result[start:start] = self._extra_docs
        return "".join(result)
