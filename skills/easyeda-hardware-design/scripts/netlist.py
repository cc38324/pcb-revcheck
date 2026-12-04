"""Normalize reference-design nets, bind reviewed pins, or compare generated connectivity."""

import argparse
import copy
import csv
import io
import json
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

from _shared import read_json, require_text, unique_object, write_json

SCHEMA = "reviewed-pin-net/v1"


@dataclass
class Netlist:
    source: str
    parts: dict = field(default_factory=dict)
    pins: dict = field(default_factory=dict)
    unresolved: list = field(default_factory=list)

    def part(self, ref, **metadata):
        ref = require_text(ref, "位号")
        saved = self.parts.setdefault(ref, {})
        for key, value in metadata.items():
            if isinstance(value, str) and value:
                if saved.setdefault(key, value) != value:
                    raise ValueError(f"{ref} 有不一致的 {key}")
        return ref

    def add(self, ref, pin, net, evidence):
        ref = self.part(ref)
        pin = require_text(pin, f"{ref} 脚号")
        if net is not None:
            net = require_text(net, f"{ref}.{pin} 网络")
        evidence = require_text(evidence, f"{ref}.{pin} 来源")
        known = self.pins.setdefault((ref, pin), (net, evidence))
        if known[0] != net:
            raise ValueError(f"{ref}.{pin} 有冲突的网络分配")

    def connected(self):
        return {pin: n for pin, (n, _) in self.pins.items() if n is not None}

    def to_dict(self):
        return {"schema": SCHEMA, "source": self.source,
                "parts": [{"ref": ref, **self.parts[ref]} for ref in sorted(self.parts)],
                "pins": [{"ref": ref, "pin": pin, "net": n, "evidence": where}
                         for (ref, pin), (n, where) in sorted(self.pins.items())],
                "unresolved": self.unresolved}


def _enet(obj, result: Netlist):
    if not isinstance(obj.get("components"), dict) or not obj["components"]:
        raise ValueError("ENET 缺少 components 对象")
    for uid, part in obj["components"].items():
        attrs = part["props"]
        ref = result.part(attrs.get("Designator"), value=attrs.get("Value"),
                          footprint=attrs.get("FootprintName"), manufacturer=attrs.get("Manufacturer"),
                          mpn=attrs.get("Manufacturer Part"), supplier_part=attrs.get("Supplier Part"))
        pins = part.get("pinInfoMap", part.get("pins"))
        if not isinstance(pins, dict):
            raise ValueError(f"{uid} 缺少 pinInfoMap")
        for key, pad in pins.items():
            pin = pad.get("number", key)
            net = pad["net"]
            if not isinstance(net, str):
                raise ValueError(f"{ref}.{pin} 的 ENET net 须是字符串")
            result.add(ref, pin, net or None, f"{result.source} components.{uid}.pinInfoMap.{key}")


def _reviewed(obj, result: Netlist):
    result.source = require_text(obj.get("source"), "source")
    unresolved = obj.get("unresolved")
    if not isinstance(unresolved, list):
        raise ValueError("需要显式 unresolved 数组，空数组表示无待确认项")
    result.unresolved = unresolved
    for entry in obj.get("parts", []):
        result.part(entry["ref"], **{k: v for k, v in entry.items() if k != "ref"})
    if not isinstance(obj.get("pins"), list):
        raise ValueError("缺少 pins 数组")
    for item in obj["pins"]:
        result.add(item["ref"], item["pin"], item["net"], item["evidence"])


def _csv(text, result: Netlist):
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    if not reader.fieldnames or not {"Net", "Designator", "Pin"}.issubset(reader.fieldnames):
        raise ValueError("CSV 需要 EasyEdaTool 的 Net,Designator,Pin 列")
    if len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("CSV 含重复列名")
    for row in reader:
        if None in row or any(row[k] is None for k in ("Net", "Designator", "Pin")):
            raise ValueError(f"CSV 第 {reader.line_num} 行列数不符")
        result.add(row["Designator"], row["Pin"], row["Net"] or None, f"{result.source} 第 {reader.line_num} 行")


def _protel(text, result: Netlist):
    records = []
    block, content, at = None, [], 0
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if block is None and not line:
            continue
        if block is None:
            if line not in ("[", "("):
                raise ValueError(f"Protel 第 {lineno} 行缺少组件 [ 或网络 (")
            block, content, at = line, [], lineno
        elif line == {"[": "]", "(": ")"}[block]:
            records.append((block, at, content))
            block = None
        elif line in ("[", "]", "(", ")"):
            raise ValueError(f"Protel 第 {lineno} 行意外的块边界")
        else:
            content.append(line)
    if block is not None:
        raise ValueError(f"Protel 第 {at} 行的块未闭合")
    for kind, line, props in records:
        if kind == "[":
            if not props:
                raise ValueError(f"Protel 第 {line} 行组件块为空")
            result.part(props[0], footprint=props[1] if len(props) > 1 else "",
                        value=props[2] if len(props) > 2 else "")
    for kind, line, props in records:
        if kind != "(":
            continue
        if len(props) < 2:
            raise ValueError(f"Protel 第 {line} 行网络没有端点")
        for raw in filter(None, props[1:]):
            candidates = [raw[:m.start()] for m in re.finditer("-", raw) if raw[:m.start()] in result.parts]
            if len(candidates) != 1:
                raise ValueError(f"Protel 端点 {raw} 无法无歧义匹配已声明位号")
            ref = candidates[0]
            result.add(ref, raw[len(ref) + 1:], props[0], f"{result.source} 网络块第 {line} 行")


def _xml(text, result: Netlist):
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I):
        raise ValueError("KiCad XML 网表不需要外部声明或实体")
    root = ElementTree.fromstring(text)
    if root.tag != "export" or root.find("nets") is None or root.find("components") is None:
        raise ValueError("不是包含 components 和 nets 的 KiCad XML 网表")
    for part in root.findall("./components/comp"):
        result.part(part.get("ref"), value=part.findtext("value"), footprint=part.findtext("footprint"))
    declared = set(result.parts)
    for net in root.findall("./nets/net"):
        for node in net.findall("node"):
            if node.get("ref") not in declared:
                raise ValueError(f"KiCad XML 端点的位号未声明：{node.get('ref')}")
            result.add(node.get("ref"), node.get("pin"), require_text(net.get("name"), "网络名"),
                       f"{result.source} XML net code={net.get('code')}")


_TOKEN = re.compile(r'\s+|;[^\n]*|[()]|"(?:[^"\\]|\\.)*"|[^\s();"]+')


def sexpr(text):
    stack, root, end = [], None, 0
    for m in _TOKEN.finditer(text):
        if m.start() != end:
            raise ValueError("KiCad 网表含无法解析的符号")
        end = m.end()
        token = m.group()
        if token.isspace() or token.startswith(";"):
            continue
        if token == "(":
            if stack:
                obj = []
                stack[-1].append(obj)
            elif root is None:
                root = obj = []
            else:
                raise ValueError("KiCad 网表有多份顶级列表")
            stack.append(obj)
        elif token == ")":
            if not stack:
                raise ValueError("KiCad 网表有多余右括号")
            stack.pop()
        elif stack:
            stack[-1].append(json.loads(token) if token.startswith('"') else token)
        else:
            raise ValueError("KiCad 顶级列表外存在文本")
    if end != len(text) or stack or not root:
        raise ValueError("不是完整的 KiCad S 表达式")
    return root


def _kicad_net(text, result: Netlist):
    root = sexpr(text)
    if root[0] != "export":
        raise ValueError("不是 KiCad (export …) 网表")

    def items(obj, tag):
        return [row for row in obj if isinstance(row, list) and row and row[0] == tag]

    def first(obj, tag):
        matches = items(obj, tag)
        if len(matches) > 1:
            raise ValueError(f"KiCad 重复 {tag} 字段")
        return matches[0] if matches else []

    def value(obj, tag):
        row = first(obj, tag)
        return row[1] if len(row) == 2 else None

    components, nets = first(root, "components"), first(root, "nets")
    if not components or not nets:
        raise ValueError("KiCad 网表缺少 components 或 nets")
    for part in items(components, "comp"):
        result.part(value(part, "ref"), value=value(part, "value"), footprint=value(part, "footprint"))
    declared = set(result.parts)
    for net in items(nets, "net"):
        name = require_text(value(net, "name"), "网络名")
        for node in items(net, "node"):
            ref = value(node, "ref")
            if ref not in declared:
                raise ValueError(f"KiCad 端点的位号未声明：{ref}")
            result.add(ref, value(node, "pin"), name, f"{result.source} net code={value(net, 'code')}")


def load(path: Path, fmt="auto") -> Netlist:
    text = path.read_text(encoding="utf-8-sig")
    start = text.lstrip()
    kicad = re.match(r"\(\s*export\b", start) is not None
    if fmt == "auto":
        if start.startswith("{"):
            fmt = "json"
        elif start.startswith("<"):
            fmt = "kicad-xml"
        elif kicad:
            fmt = "kicad-net"
        elif start.startswith("[") or path.suffix.lower() == ".net":
            fmt = "protel"
        elif path.suffix.lower() == ".csv":
            fmt = "csv"
        else:
            raise ValueError("未识别网表格式。PDF/位图请先准备证据和审核后的 JSON，不能直接当网表")
    result = Netlist(path.name)
    if fmt in ("json", "enet"):
        obj = json.loads(text, object_pairs_hook=unique_object)
        if not isinstance(obj, dict):
            raise ValueError("网表 JSON 须为对象")
        if fmt == "json" and obj.get("schema") == SCHEMA:
            _reviewed(obj, result)
        else:
            _enet(obj, result)
    else:
        {"csv": _csv, "protel": _protel, "kicad-xml": _xml, "kicad-net": _kicad_net}[fmt](text, result)
    if not (result.parts or result.unresolved):
        raise ValueError("网表没有可核对器件")
    return result


def design_data(path: Path):
    doc = (tomllib.loads(path.read_text(encoding="utf-8-sig")) if path.suffix.lower() == ".toml"
           else read_json(path))
    if not isinstance(doc, dict):
        raise ValueError("设计须为 TOML 表或 JSON 对象")
    return doc


def design_parts(doc):
    require_text(doc.get("project", {}).get("name"), "project.name")
    blocks = {}
    for block in doc["blocks"]:
        name = require_text(block.get("name"), "功能块 name")
        if name in blocks:
            raise ValueError(f"功能块名称重复：{name}")
        blocks[name] = require_text(block.get("title"), f"{name}.title")
    parts = {}
    for part in doc["parts"]:
        ref = require_text(part.get("ref"), "位号")
        if ref in parts or part.get("group") not in blocks:
            raise ValueError(f"{ref} 重复或未指派已定义的功能块")
        if not (part.get("sym") and part.get("fp") or part.get("part") or part.get("lcsc")):
            raise ValueError(f"{ref} 需指定已核验的 sym + fp、part 或 lcsc")
        parts[ref] = part
    if not parts or not blocks:
        raise ValueError("设计需要功能块和实际器件")
    empty = sorted(blocks.keys() - {part["group"] for part in parts.values()})
    if empty:
        raise ValueError(f"功能块无器件：{', '.join(empty)}")
    return blocks, parts


def intended(doc):
    _, parts = design_parts(doc)
    expected = Netlist(f"design/{doc['project']['name']}")
    for ref, part in parts.items():
        expected.part(ref)
        nc = part.get("nc", [])
        if not isinstance(nc, list):
            raise ValueError(f"{ref}.nc 须是数组")
        for pin in nc:
            expected.add(ref, str(pin) if type(pin) is int else pin, None, f"{ref}.nc")
        for pin, net in part.get("nets", {}).items():
            expected.add(ref, pin, require_text(net, f"{ref}.{pin} 网络"), f"{ref}.nets")
    return expected


def bind(template, reference: Netlist):
    if reference.unresolved:
        raise ValueError(f"有 {len(reference.unresolved)} 项待确认，不能绑定为定稿")
    doc = copy.deepcopy(template)
    blocks, parts = design_parts(doc)
    if reference.parts.keys() != parts.keys():
        raise ValueError(f"位号范围不一致；缺少 {sorted(reference.parts.keys() - parts.keys())}，额外 {sorted(parts.keys() - reference.parts.keys())}")
    by_part = {ref: {} for ref in parts}
    for (ref, pin), (net, loc) in reference.pins.items():
        nc = {str(item) for item in parts[ref].get("nc", [])}
        if net is None:
            if pin not in nc:
                raise ValueError(f"{ref}.{pin} 在参考网表未连接；确认是 NC 后再写入 nc（{loc}）")
        elif pin in nc:
            raise ValueError(f"{ref}.{pin} 同时作为 NC 和 {net}")
        else:
            by_part[ref][pin] = net
    for ref, part in parts.items():
        if any(by_part[ref].get(pin) != net for pin, net in part.get("nets", {}).items()):
            raise ValueError(f"{ref} 设计预填网络与参考不一致；先在证据里明确记录改动")
        if not by_part[ref] and not part.get("nc"):
            raise ValueError(f"{ref} 无连接且未声明 NC，不能确认")
        part["nets"] = by_part[ref]
    interfaces = {}
    for ref, part in parts.items():
        for pin, net in part["nets"].items():
            interfaces.setdefault(net, {}).setdefault(part["group"], []).append(f"{ref}.{pin}")
    report = {"blocks": [{"name": b, "title": title, "refs": sorted(r for r, p in parts.items() if p["group"] == b)}
                         for b, title in blocks.items()],
              "cross_block_nets": {net: groups for net, groups in sorted(interfaces.items()) if len(groups) > 1}}
    return doc, report


def differences(expected: Netlist, actual: Netlist):
    if expected.unresolved or actual.unresolved:
        raise ValueError("有待确认连线，不能判定网表一致")
    want, got = expected.connected(), actual.connected()
    diff = [{"ref": ref, "pin": pin, "expected": want.get((ref, pin)), "actual": got.get((ref, pin))}
            for ref, pin in sorted(want.keys() | got.keys()) if want.get((ref, pin)) != got.get((ref, pin))]
    return {"ok": not diff, "expected_connected_pins": len(want), "actual_connected_pins": len(got), "changes": diff}


def main(argv=None):
    parser = argparse.ArgumentParser(description="读取参考网表，按已审核的位号和脚号生成或比对设计网络")
    sub = parser.add_subparsers(dest="cmd", required=True)
    normalize = sub.add_parser("normalize")
    normalize.add_argument("netlist", type=Path)
    normalize.add_argument("--format", choices=("auto", "enet", "csv", "protel", "kicad-xml", "kicad-net"), default="auto")
    normalize.add_argument("--out", type=Path)
    binding = sub.add_parser("bind", help="用参考网表填充已分块的 EasyEdaTool 设计")
    binding.add_argument("design", type=Path)
    binding.add_argument("reference", type=Path)
    binding.add_argument("--out", type=Path, required=True)
    binding.add_argument("--blocks-report", type=Path)
    check = sub.add_parser("compare", help="逐位号和脚号比较两个网表")
    check.add_argument("expected", type=Path)
    check.add_argument("actual", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "normalize":
            result = load(args.netlist, args.format).to_dict()
            if args.out:
                write_json(args.out, result)
        elif args.cmd == "bind":
            doc, result = bind(design_data(args.design), load(args.reference))
            write_json(args.out, doc)
            if args.blocks_report:
                write_json(args.blocks_report, result)
        else:
            result = differences(load(args.expected), load(args.actual))
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 1 if result.get("ok") is False else 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, csv.Error, ElementTree.ParseError) as exc:
        print(f"网表输入错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
