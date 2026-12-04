"""Read pinned documents without silently conflating the package, pin names and firmware selectors."""

from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen

from ..eda import InputError


BGA_ROWS = "A B C D E F G H J K L M N P R T U V W Y AA AB AC AD AE AF AG AH AJ AK AL AM AN AP".split()
GPIO = re.compile(r"(?<![A-Z0-9])GPIO[0-4]_[A-D][0-7](?=_[udz](?:/|$)|/|$)")


def demand(condition, error):
    if not condition:
        raise InputError(error)


def json_read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def json_write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def profile(path):
    data = json_read(path)
    demand(isinstance(data, dict) and data.get("schema") == 1, "不支持的建库资料配置版本")
    demand(all(re.fullmatch(r"[a-z0-9_-]+", data[k]) for k in ("id", "mpn")), "配置 id 和 mpn 只能用英文小写、数字和连接符")
    demand(data["layout"] in ("bga-dual", "qfn-lead"), "未实现该资料版式")
    return data


def sources(spec, directory, *, download=False):
    need = [spec["datasheet"], spec["crosscheck"]] + [
        spec[k] for k in ("pinout", "reference", "unused", "package_length") if k in spec
    ]
    if download:
        directory.mkdir(parents=True, exist_ok=True)
    result = {}
    for entry in need:
        name = entry["file"]
        demand(Path(name).name == name and "/" not in name and "\\" not in name, "资料文件名不得包含路径")
        path = directory / name
        if download and not path.exists():
            req = Request(entry["url"], headers={"User-Agent": "pcb-revcheck/1 PDF evidence"})
            with urlopen(req, timeout=35) as reply:
                raw = reply.read(32_000_001)
            demand(len(raw) <= 32_000_000 and sha256(raw).hexdigest() == entry["sha256"],
                   f"{name} 下载结果与锁定原件不同，不写入")
            path.write_bytes(raw)
        demand(path.is_file(), f"缺少 {name}，先运行 factory fetch，或提供锁定原件")
        digest = sha256(path.read_bytes()).hexdigest()
        demand(digest == entry["sha256"], f"{name} 的 SHA-256 不符，不使用其他版本代替")
        result[name] = {"url": entry["url"], "sha256": digest, "revision": entry["revision"]}
    return result


def _pdf():
    try:
        import pymupdf
    except ImportError as e:
        raise InputError("请安装建库依赖 pip install .[factory]") from e
    return pymupdf


@dataclass(frozen=True, slots=True)
class Pin:
    number: str
    label: str
    direction: str | None
    page: int
    row: int
    name_box_pt: tuple[float, ...]
    number_box_pt: tuple[float, ...]


def _baseline_spans(p):
    m = _pdf()
    return [(s["origin"], s["text"].strip())
            for b in p.get_text("dict", flags=m.TEXTFLAGS_DICT & ~m.TEXT_PRESERVE_IMAGES)["blocks"]
            for l in b.get("lines", []) if l["dir"] == (1.0, 0.0)
            for s in l["spans"] if s["text"].strip()]


def _cell(spans, box):
    l, top, r, bottom = box
    ordered = [(round(y, 1), x, s) for (x, y), s in spans if l - .18 <= x < r - .18 and top <= y < bottom]
    return re.sub(r"\s+", "", "".join(s for _, _, s in sorted(ordered)))


def _bbox(box):
    return tuple(round(v, 2) for v in box)


def ball_index(ball):
    match = re.fullmatch(r"([A-Z]{1,2})([1-9][0-9]?)", ball)
    demand(match and match[1] in BGA_ROWS and 1 <= int(match[2]) <= 34, f"非法球号 {ball}")
    return BGA_ROWS.index(match[1]), int(match[2]) - 1


def qfn_index(pin):
    demand(re.fullmatch(r"[1-9][0-9]?", pin) and 1 <= int(pin) <= 69, f"非法 QFN68 脚号 {pin}")
    return int(pin)


def read_pins(source, entry, layout):
    pins = {}
    with _pdf().open(source) as file:
        pages = range(entry["pin_pages"][0], entry["pin_pages"][1] + 1)
        for n in pages:
            page = file[n - 1]
            stamp = " ".join(page.get_text().split())[:220]
            demand(re.search(r"\bRev\s+" + re.escape(entry["revision"]) + r"\b", stamp),
                   f"{source.name} PDF {n} 页的版次页眉不符")
            spans = _baseline_spans(page)
            tables = []
            for t in page.find_tables().tables:
                for i, r in enumerate(t.extract()[:3]):
                    header = " ".join(x or "" for x in r).upper()
                    if ("PIN NO" in header and "PIN NAME" in header and "PIN DESCRIPTION" in header
                            if layout == "qfn-lead" else header.count("PIN NAME") == 2):
                        tables.append((t, i))
            demand(len(tables) == 1, f"{source.name} PDF {n} 页未唯一找到脚表")
            table, header = tables[0]
            for row_no, row in enumerate(table.rows[header + 1:], header + 2):
                if layout == "bga-dual":
                    cells = [c for c in row.cells if c is not None]
                    demand(len(cells) == 4, f"{source.name} PDF {n} 页球表 {row_no} 行列不完整")
                    entries = [(cells[j + 1], cells[j], None) for j in (0, 2)]
                    check = ball_index
                else:
                    if row.cells[0] is None:
                        # Some PDFs have a second physical row only in the description cell.
                        continue
                    demand(row.cells[1] is not None and row.cells[-1] is not None,
                           f"{source.name} PDF {n} 页脚表 {row_no} 行列不完整")
                    name_box = row.cells[1]
                    if "pin_name_right_pt" in entry:
                        # The Rev 1.2 table detector sets its inferred separator
                        # several points into the description text on PDF p14.
                        a,b,c,d=name_box
                        name_box=(a,b,min(c,entry["pin_name_right_pt"]),d)
                    entries = [(row.cells[0], name_box, row.cells[-1])]
                    check = qfn_index
                for box_num, box_name, box_dir in entries:
                    num, label = _cell(spans, box_num), _cell(spans, box_name)
                    if not num and not label:
                        continue
                    direction = _cell(spans, box_dir) if box_dir else None
                    if num.upper() == "EXPOSED" and layout == "qfn-lead":
                        demand(label.casefold() == "epad", f"{source.name} 找不到 EPAD 行")
                        num, direction = "69", "G"
                    check(num)
                    demand(label and num not in pins, f"{source.name} PDF {n} 页出现空标签或重复引脚 {num}")
                    demand(layout != "qfn-lead" or direction in ("I", "O", "I/O", "G"),
                           f"{source.name} {num} 的方向无法判定")
                    pins[num] = Pin(num, label, direction, n, row_no, _bbox(box_name), _bbox(box_num))
    expected = 1088 if layout == "bga-dual" else 69
    demand(len(pins) == expected, f"{source.name} 表格 {len(pins)} 脚，预期 {expected}")
    return pins


def _cavity(mask, n):
    # Flood outside of a cell. Only closed ring interiors identify solder balls.
    outside = {(x, y) for x in range(n) for y in range(n)
               if (x in (0, n - 1) or y in (0, n - 1)) and (x, y) not in mask}
    walk = deque(outside)
    while walk:
        x, y = walk.popleft()
        for p in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= p[0] < n and 0 <= p[1] < n and p not in mask and p not in outside:
                outside.add(p)
                walk.append(p)
    return n * n - len(outside) - len(mask)


def bga_raster(source, entry):
    try:
        from PIL import Image
    except ImportError as e:
        raise InputError("请安装建库依赖 pip install .[factory]") from e
    p = entry["bottom_picture"]
    with _pdf().open(source) as doc:
        pictures = [x for x in doc[p["page"] - 1].get_image_info(xrefs=True)
                    if [x["width"], x["height"]] == p["pixels"]]
        demand(len(pictures) == 1, "底图未唯一匹配，不猜测正反面")
        data = doc.extract_image(pictures[0]["xref"])["image"]
    image = Image.open(BytesIO(data)).convert("RGB")
    x0, y0 = p["a1_px"]
    x33, y33 = p["last_px"]
    ball_set, marks = set(), []
    for r, name in enumerate(BGA_ROWS):
        for c in range(34):
            x = round(x0 + (x33 - x0) * c / 33)
            y = round(y0 + (y33 - y0) * r / 33)
            mask = set()
            for j in range(9):
                for i in range(9):
                    red, g, b = image.getpixel((x + i - 4, y + j - 4))
                    if red > 100 and red > g + 36 and red > b + 36:
                        mask.add((i, j))
            holes = _cavity(mask, 9)
            ball = f"{name}{c+1}"
            demand(holes == 0 or (8 <= holes <= 12 and len(mask) >= 14),
                   f"底图 {ball} 轮廓不清，需人工确认")
            if holes:
                ball_set.add(ball)
            elif len(mask) > 9:
                marks.append(ball)
    return ball_set, marks


def qfn_dimensions(path):
    # The locked V1.4 mechanical table has a page break after b.
    expected = {"A", "A1", "b", "b1", "D", "E", "D2", "E2", "e", "Nd", "Ne", "L", "L1", "L2", "k"}
    dimensions = {}
    with _pdf().open(path) as doc:
        for n in (13, 14):
            for t in doc[n - 1].find_tables().tables:
                for box, row in zip(t.rows,t.extract()):
                    if row[0] in expected:
                        demand(row[0] not in dimensions, f"尺寸 {row[0]} 重复")
                        if n==13:
                            top, bottom=box.bbox[1],box.bbox[3]
                            # Page 13's last column is missed on the A row by
                            # the inferred table. Use the vertical text baselines.
                            raw=[(x,z) for (x,y),z in _baseline_spans(doc[n-1])
                                 if top<=y<bottom and 240<=x<450]
                            values=[z for _,z in sorted(raw)]
                            demand(len(values)==3,"机械尺寸三列不全")
                        else:
                            values=[x.replace("\n","") for x in row[1:] if x is not None]
                        dimensions[row[0]] = {"pdf_page": n, "values": values}
    demand(set(dimensions) == expected, f"机械尺寸缺行 {sorted(expected-dimensions.keys())}")
    return dimensions


def read_pinout(path, inventory):
    try:
        import openpyxl
    except ImportError as e:
        raise InputError("请安装建库依赖 pip install .[factory]") from e
    w = openpyxl.load_workbook(path, data_only=True)
    try:
        m = w["04.Ball Map"]
        demand([m.cell(i, 1).value for i in range(2, 36)] == BGA_ROWS
               and [m.cell(1, i).value for i in range(2, 36)] == list(range(1, 35)), "PinOut 球图坐标轴不符")
        bm = {f"{name}{c}": m.cell(r, c+1).value for r, name in enumerate(BGA_ROWS, 2) for c in range(1, 35)}
        demand(all(isinstance(v, str) and v for v in bm.values()), "PinOut 球图中有未标号的空格")
        demand({b for b,v in bm.items() if not re.fullmatch(r"NP_\d+", v)} == inventory,
               "PinOut 球图与 PDF 球位不同")
        data = {}
        s = w["05.PinOut List"]
        domain = {}
        for rect in s.merged_cells.ranges:
            if rect.min_col == rect.max_col == 3 and rect.min_row > 2:
                domain.update({n: s.cell(rect.min_row, 3).value for n in range(rect.min_row, rect.max_row+1)})
        group = None
        for i, row in enumerate(s.iter_rows(min_row=3, max_col=7, values_only=True), 3):
            b, label, name, voltage, kind, default, pull = row
            if isinstance(b, str) and re.fullmatch(r"Part [A-Z]", b):
                group = " ".join(label.split())
            if b in inventory:
                demand(b not in data and isinstance(label, str) and group, f"PinOut 第 {i} 行重复或缺字段")
                data[b] = {"label": label, "domain_raw": domain.get(i, name), "group": group, "row": i,
                           "type": kind, "reset_type": default, "reset_pull": pull, "functions": []}
        demand(set(data) == inventory, "PinOut 清单缺少球位")
        s = w["06.PinOut Information"]
        merged = {}
        for rect in s.merged_cells.ranges:
            if rect.min_col == rect.max_col == 1 and rect.min_row > 2:
                merged.update({n: s.cell(rect.min_row,1).value for n in range(rect.min_row + 1, rect.max_row+1)})
        for i, row in enumerate(s.iter_rows(min_row=3,max_col=6,values_only=True), 3):
            b, _, index, signal, direction, _ = row
            if signal is None:
                continue
            b = b or merged.get(i)
            demand(b in data and type(index) is int and isinstance(signal, str),
                   f"PinOut 功能表第 {i} 行没有可定位的球位")
            data[b]["functions"].append({"worksheet_number": index, "name": signal, "direction": direction, "row": i})
        demand(all(d["functions"] for d in data.values()), "PinOut 功能表缺球位")
        return data
    finally:
        w.close()


def _direction(kind):
    return {"I": "in", "O": "out", "I/O": "io", "B": "io", "PI": "power", "API": "power",
            "PO": "out", "APO": "out", "CI": "in", "CO": "out", "AI": "in", "AO": "out",
            "AI/O": "io", "G": "ground", "AG": "ground", "A": "analog"}.get(kind)


def workbook_rows(path, spec, inventory):
    # Keep duplicate rows attached to their physical ball instead of collapsing them.
    import openpyxl
    w=openpyxl.load_workbook(path,data_only=True,read_only=True)
    rows=defaultdict(list)
    try:
        sheet=w[spec["sheet"]]
        for n,row in enumerate(sheet.iter_rows(min_row=3,max_col=3,values_only=True),3):
            b,label,value=row
            if not isinstance(b,str) or not re.fullmatch(r"[A-Z]{1,2}[1-9][0-9]?",b):
                continue
            demand(b in inventory,f"{path.name} {n} 行出现球表以外的 {b}")
            rows[b].append({"row":n,"raw_label":label,"value":value})
    finally:
        w.close()
    return rows


QFN_UNITS = [*(f"BUCK{i}" for i in range(1, 11)), "PLDO", "NLDO", "SPI_I2C", "SEQUENCE", "SYS_GND"]


def _qfn_role(pin):
    name = pin.label
    b = re.fullmatch(r"(VCC|VOUT|SW|FB)(10|[1-9])", name)
    if b:
        return "BUCK" + b[2], "power" if b[1] == "VCC" else _direction(pin.direction)
    if name.startswith("PLDO") or name in ("VCC11", "VCC12", "VCCIO"):
        return "PLDO", "power" if name in ("VCC11", "VCC12") else _direction(pin.direction)
    if name.startswith("NLDO") or name in ("VCC13", "VCC14"):
        return "NLDO", "power" if name.startswith("VCC") else _direction(pin.direction)
    if name in ("MOSI/SDA", "MISO/PWRCRTL3", "CLK/SCL", "CS"):
        return "SPI_I2C", _direction(pin.direction)
    if name in ("VCCA", "ePAD"):
        return "SYS_GND", "power" if name == "VCCA" else "ground"
    demand(name in ("PWRON", "SYNC", "SYNC_CLK", "INT", "PWRCRTL1", "PWRCRTL2", "RESETB", "VDC", "EXT_EN"),
           f"{pin.number} {name} 未有已确认的功能分组")
    return "SEQUENCE", _direction(pin.direction)


def audit(spec, directory):
    locked = sources(spec, directory)
    main, secondary = spec["datasheet"], spec["crosscheck"]
    layout = spec["layout"]
    new = read_pins(directory/main["file"], main, layout)
    old = read_pins(directory/secondary["file"], secondary, layout)
    demand(set(new) == set(old), "两版数据手册有效焊盘集合不同")
    bga = layout == "bga-dual"
    found = {"sources":locked,"pins":{}, "source_label_conflicts":{}, "mode_index_conflicts":{}}
    w = {}
    if bga:
        balls, marks = bga_raster(directory/main["file"], main)
        demand(balls == set(new), f"底图和球表不一致，缺 {sorted(new.keys() - balls)}，多 {sorted(balls - new.keys())}")
        w = read_pinout(directory/spec["pinout"]["file"], set(new))
        found["ball_picture"] = {"grid":1156, "populated":len(balls), "vacant":1156-len(balls), "not_balls":marks}
    else:
        found["observed_dimensions"] = qfn_dimensions(directory/main["file"])
        dims=found["observed_dimensions"]
        p=spec["package"]
        demand(dims["e"]["values"]==[f'{p["pitch_mm"]:.2f}BSC']
               and float(dims["D"]["values"][1])==float(dims["E"]["values"][1])==p["body_mm"]
               and [float(x) for x in dims["D2"]["values"]]==[float(x) for x in dims["E2"]["values"]]==p["ep_mm"],
               "QFN 机械尺寸实读值与配置不符")
    unit_counts = Counter()
    for b in sorted(new, key=ball_index if bga else qfn_index):
        pin = new[b]
        candidate = None
        if bga:
            t = w[b]
            g = t["group"]
            d = re.fullmatch(r"DDR_CH[01]_.*_([ABCD])", pin.label)
            if d and g.startswith("DDR_"):
                g += "_" + d[1]
            if t["label"] == pin.label:
                if re.fullmatch(r"A?VSS_\d+", pin.label) and g in ("AVSS", "VSS"):
                    candidate = "ground"
                elif pin.label != "NC":
                    candidate = _direction(t["type"])
            display = GPIO.search(pin.label)
            display = display[0] if display else pin.label
            repeated = Counter(f["worksheet_number"] for f in t["functions"])
            if any(n > 1 for n in repeated.values()):
                found["mode_index_conflicts"][b] = sorted(i for i, n in repeated.items() if n > 1)
            if t["label"] != pin.label:
                found["source_label_conflicts"][b] = {"pdf":pin.label,"pinout":t["label"]}
        else:
            g, candidate = _qfn_role(pin)
            display = pin.label
        if (old[b].label, old[b].direction) != (pin.label,pin.direction):
            found["source_label_conflicts"].setdefault(b, {"pdf":pin.label})["earlier_pdf"] = asdict(old[b])
        unit_counts[g] += 1
        number = (unit_counts[g]-1)//48+1
        found["pins"][b] = {"evidence":asdict(pin), "crosscheck":asdict(old[b]), "display":display,
                            "erc_candidate":candidate, "group":g, "unit_chunk":number,
                            "workbook": w.get(b)}
    found["electrical_review"] = [b for b,row in found["pins"].items() if row["erc_candidate"] is None]
    found["function_rows"] = sum(len(t["functions"]) for t in w.values())
    found["numeric_mux_download_allowed"] = False
    for field in ("unused","package_length"):
        if field in spec:
            entry=spec[field]
            report=workbook_rows(directory/entry["file"],entry,set(new))
            found[field]={"sheet":entry["sheet"],"rows":report,
                          "duplicate_balls":sorted(p for p,v in report.items() if len(v)>1),
                          "missing_balls":sorted(new.keys()-report.keys()) if field=="unused" else [],
                          "unit":entry.get("unit"),"population":len(report)}
    if "reference" in spec:
        ref = spec["reference"]
        with _pdf().open(directory/ref["file"]) as doc:
            words = doc[ref["page"] - 1].get_text()
            demand(all(re.search(r"\b" + re.escape(t) + r"\b", words) for t in ref["anchors"]),
                   "参考图中的器件或功能块标记未匹配，未绑定任何参考电路")
        found["reference_page"] = {"page": ref["page"], "anchors":ref["anchors"], "full_netlist_verified":False}
    return found
