"""从锁定的 RK3588 参考电气数据重建裸芯片级嘉立创原理图。"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess
import sys

from car_display_library import add_device


SAMPLE = Path(__file__).resolve().parents[1]
ROOT = SAMPLE.parents[1]
PROJECT = "RK3588-DisplayBoard"
TITLE = "RK3588 芯片级显示主板"
HARDWARE = SAMPLE / "hardware" / PROJECT
SPEC = SAMPLE / "spec" / "chipboard"
TABLE = SPEC / "terminals.tsv"
SOURCE_SHA = "beddf1a76a9265840500b31f046dc11c9dd6a938ab118acf87e478f8daa1d76b"

sys.path.insert(0, str(ROOT / "skills" / "easyeda-cli-schematic" / "scripts"))
from circuit_input import symbol_pins
from layout import plan
from native import Bridge, draw_layout, verify_project
from read_eda import attributes, documents, json_write, page_rows, pages, project_index
from pmic_sheet import arrange_pmic_detail


# Page numbers are from the reference's printed titles, not the PDF viewer.
GROUPS = [
    ("input", "12 V 输入与系统电源 / DC input", (20, 21)),
    ("pmic", "RK806-1 与核心降压 / Power management", (22, 23)),
    ("soc-power", "RK3588 供电域与去耦 / SoC rails", (10,)),
    ("clock", "主时钟、复位和 RTC / Clock & reset", (11, 24)),
    ("ddr-a", "LPDDR4X 通道 A / CH0 A", ()),
    ("ddr-b", "LPDDR4X 通道 B / CH0 B", ()),
    ("ddr-c", "LPDDR4X 通道 C / CH1 C", ()),
    ("ddr-d", "LPDDR4X 通道 D / CH1 D", ()),
    ("ddr-power", "LPDDR4X 电源、端接和去耦 / Memory supplies", (12, 38)),
    ("emmc", "板载 eMMC 5.1 与启动 SD / Boot storage", (13, 40, 42)),
    ("usb-phy", "RK3588 USB PHY 与偏置 / USB controllers", (14,)),
    ("usb-host", "USB 2.0 / USB 3.x Type-A 主口 / USB host", (25,)),
    ("usb-typec", "USB Type-C OTG 与 CC 控制 / USB-C data", (26,)),
    ("wifi", "板载 AP6275P Wi-Fi 与蓝牙 / WLAN & BT", (63,)),
    ("display", "HDMI 输出与显示 PHY / HDMI output", (17, 50)),
    ("mipi", "MIPI DSI、背光和触控 / Panel interface", (16, 52, 59)),
    ("ethernet", "RTL8211F 千兆以太网 / GbE", (67,)),
    ("gpio", "接口复用与电平域 / Pin mux & PCIe PHY", (15, 18, 19)),
    ("debug", "上电、恢复按键和调试串口 / Bring-up", (92, 93)),
]
BY_SHEET = {p: group for group, _, sheets in GROUPS for p in sheets}
DDR_CHANNEL = re.compile(r"DDR_CH[01]_.+_([ABCD])$")
POWER = re.compile(r"^(?:GND|VSS|VDD|VCC|VREF|PWR)")
FIELDS = ("sheet", "ref", "unit", "value", "package", "fit", "pin", "name", "type", "net", "state")

# Standard AP6275P leaves pad 48 open. The coupling/bias options on printed
# sheet 63 only apply to AP6275PR3. Omit the second reference USB2 socket.
OMIT = {"C6307", "C6308", "J2501", "R2502", "R2504", "R2507", "R2509",
        *(f"R130{i}" for i in range(6))}
VALUES = {
    "U3800": "LPDDR4X x32 BGA200", "U3801": "LPDDR4X x32 BGA200",
    "U4000": "eMMC 5.1 BGA153", "U6300": "AP6275P",
}
# The converted library does not preserve some mixed-case OrCAD occurrence
# properties. These values were checked in the original DSN and PDF.
SOURCE_DNP = {"R2503", "R2512", "R5018", "R5039"}


def natural(s):
    return tuple((0, int(x)) if x.isdigit() else (1, x) for x in re.split(r"(\d+)", s))


def clean(value):
    return " ".join(str(value or "").split())


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def extract(source, edi, netlist):
    """Retain pins and membership only. No placed coordinates, drawing or libraries."""
    if digest(source) != SOURCE_SHA:
        raise ValueError("参考 DSN 与锁定的 SHA-256 不一致")
    with netlist.open(encoding="utf-8-sig", newline="") as f:
        raw = list(csv.DictReader(f))
    nets = {(r["ref"], r["pin"]): r["net"] for r in raw}
    if len(nets) != len(raw):
        raise ValueError("源网表存在重复位号/引脚")
    result = []
    seen_sheets = set()
    for title, _, path in pages(project_index(edi)):
        number = int(title.split(".")[0])
        if number not in BY_SHEET:
            continue
        if number in seen_sheets:
            raise ValueError(f"重复来源图页 {number}")
        seen_sheets.add(number)
        docs = documents(path)
        rows = page_rows(docs)
        attrs = attributes(rows)
        for kind, cid, body in rows:
            if kind != "COMPONENT":
                continue
            a = {k: b.get("value") for k, b in attrs[cid].items()}
            ref, sym, unit = a.get("Designator"), a.get("Symbol"), body.get("partId")
            if not ref or ref in OMIT:
                continue
            if not sym or sym not in docs or not unit:
                raise ValueError(f"没有可验证的符号 {title} {ref}")
            lib = docs[sym][1]
            meta = attributes(lib)
            value = clean(a.get("Value") or a.get("Name"))
            fit = "DNP" if ref in SOURCE_DNP or value.upper() == "DNP" or any(
                key.casefold() == "option" and clean(v).upper() == "DNP" for key, v in a.items()
            ) else ""
            for pad, (pin_id, _) in symbol_pins(lib, unit).items():
                m = meta[pin_id]
                nc = attrs[f"{cid}-{pin_id}"].get("NO_CONNECT", {}).get("value") == "yes"
                net = nets.get((ref, pad), "")
                if (ref, pad) == ("U6300", "48"):
                    if net != "N18483767":
                        raise ValueError("AP6275P.48 源配置发生变化")
                    nc, net = True, ""
                if nc and net:
                    raise ValueError(f"源引脚同时有网络和 NC {ref}.{pad}")
                result.append(dict(zip(FIELDS, (
                    str(number), ref, unit, VALUES.get(ref, value), clean(a.get("PCB Footprint")), fit,
                    pad, clean(m.get("Pin Name", {}).get("value")) or pad,
                    clean(m.get("Pin Type", {}).get("value")) or "Passive",
                    net, "wire" if net else ("NC" if nc else "open"),
                ), strict=True)))
    if seen_sheets != BY_SHEET.keys():
        raise ValueError(f"缺参考图页 {sorted(BY_SHEET.keys() - seen_sheets)}")
    return sorted(result, key=lambda p: (natural(p["ref"]), natural(p["pin"])))


def read(path=TABLE):
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError("不支持的引脚证据表")
        return list(reader)


def write(path, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, delimiter="\t", fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def part_map(rows):
    seen = defaultdict(dict)
    for r in rows:
        ref, pin = r["ref"], r["pin"]
        if not ref or not pin or pin in seen[ref] or r["state"] not in {"wire", "NC", "open"}:
            raise ValueError(f"无效或重复引脚 {ref}.{pin}")
        if bool(r["net"]) != (r["state"] == "wire"):
            raise ValueError(f"连通状态与网络不一致 {ref}.{pin}")
        seen[ref][pin] = r
    return seen


def coverage(rows):
    """Reject visually present but electrically missing mandatory board functions."""
    parts = part_map(rows)

    def net(ref, pin):
        return parts[ref][pin]["net"]

    def bond(label, *ends, through=()):
        for a, b in zip(ends, ends[1:]):
            aa, bb = net(*a), net(*b)
            if aa == bb and aa:
                continue
            if aa and bb and any({aa, bb} == {p["net"] for p in parts[r].values()}
                                 and len(parts[r]) == 2
                                 and all(p["fit"] != "DNP" for p in parts[r].values()) for r in through):
                continue
            raise ValueError(f"{label}: {'.'.join(a)} 与 {'.'.join(b)} 未连接")

    if len(parts.get("U1000", ())) != 1088 or len(parts.get("U2200", ())) != 69:
        raise ValueError("RK3588 1088 球或 RK806-1 68+EP 脚表不全")
    if any(len(parts.get(r, ())) != 200 for r in ("U3800", "U3801")):
        raise ValueError("两颗板载 LPDDR4X 颗粒的 200 球定义不全")
    if any(ref in parts for ref in ("U3900", "U3901", "U6200", "J2700", "J2501")):
        raise ValueError("混入了互斥参考配置")
    if net("U2200", "69") != "GND":
        raise ValueError("RK806-1 裸露焊盘未接地")
    bond("12 V 分路", ("U2000", "1"), ("U2100", "1"))
    bond("PMIC 输入", ("U2000", "5"), ("U2200", "52"))
    bond("Type-C 控制器供电", ("U2100", "5"), ("U2602", "12"))
    for conn, switch, bypass in [("J2500", "U2500", "R2503"), ("J2502", "U2501", "R2512")]:
        bond("USB Host VBUS 限流", (conn, "1"), (switch, "1"))
        if not all(p["fit"] == "DNP" for p in parts[bypass].values()):
            raise ValueError(f"{bypass} 不可绕过 VBUS 限流开关")
    bond("LPDDR4X VDDQ", ("U2200", "67"), ("U3800", "B3"), ("U3801", "B3"), through=("R3808",))
    soc = {p["net"] for p in parts["U1000"].values()}
    for channel in "ABCD":
        target = "U3800" if channel in "AB" else "U3801"
        prefix = "DDR_CH0" if channel in "AB" else "DDR_CH1"
        ram = {p["net"] for p in parts[target].values()}
        wanted = {f"{prefix}_{signal}_{channel}" for signal in
                  [*(f"DQ{i}" for i in range(16)), *(f"A{i}" for i in range(6)),
                   "CLKP", "CLKN", "DM0", "DM1"]}
        if wanted - (soc & ram):
            raise ValueError(f"DDR 通道 {channel} 不完整：{sorted(wanted - (soc & ram))}")
    for a, b, r in zip(("Y33", "W33", "V32", "AA33", "Y32", "AA32", "W32", "V33", "W34", "V34", "AA34"),
                       ("A3", "A4", "A5", "B2", "B3", "B4", "B5", "B6", "M5", "M6", "K5"),
                       (1306, 1307, 1308, 1309, 1314, 1315, 1311, 1316, 1310, 1317, 1318), strict=True):
        bond("eMMC D0..D7 / CMD / CLK / RST", ("U1000", a), ("U4000", b), through=(f"R{r}",))
    bond("eMMC strobe", ("U1000", "Y34"), ("U4000", "H5"), through=("R4003",))
    for a, b, r1, r2 in [("AL12", "A6", "R2631", "R2605"), ("AM12", "A7", "R2630", "R2604")]:
        bond("Type-C USB2 数据", ("U1000", a), (r2, "1"), through=(r1,))
        bond("Type-C 口 USB2 数据", (r2, "2"), ("J2600", b))
    for a, b in [("A5", "10"), ("B5", "1"), ("A4", "2")]:
        bond("Type-C CC / VBUS", ("J2600", a), ("U2602", b))
    for a, b, part in [
        ("AP14", "A2", "C2603"), ("AN14", "A3", "C2602"),
        ("AP16", "B2", "C2605"), ("AN16", "B3", "C2604"),
        ("AN13", "B11", "R2607"), ("AP13", "B10", "R2606"),
        ("AN15", "A11", "R2609"), ("AP15", "A10", "R2608"),
    ]:
        bond("Type-C SuperSpeed", ("U1000", a), ("J2600", b), through=(part,))
    for a, b, part in [("AN9", "8", "C2507"), ("AP9", "9", "C2508"),
                       ("AP8", "5", "R2515"), ("AN8", "6", "R2516")]:
        bond("USB 3.x Type-A SuperSpeed", ("U1000", a), ("J2502", b), through=(part,))
    for a, b, r1, r2 in [("AK6", "3", "R2506", "R2500"), ("AL6", "2", "R2508", "R2501")]:
        bond("USB 2.0 Host", ("U1000", a), (r2, "2"), through=(r1,))
        bond("USB 2.0 Type-A", (r2, "1"), ("J2500", b))
    for a, b in [("AC30", "40"), ("AD31", "41"), ("AB33", "42"), ("AB34", "43")]:
        bond("蓝牙 UART", ("U1000", a), ("U6300", b))
    for a, b, c in [("K34", "44", "C6341"), ("K33", "45", "C6340"),
                    ("J34", "46", "C6312"), ("J33", "47", "C6311")]:
        bond("Wi-Fi PCIe", ("U1000", a), ("U6300", b), through=(c,))
    for a, b, c in [("H32", "35", "C6319"), ("H33", "33", "C6320"),
                    ("R30", "15", "R6300"), ("T29", "38", "R6303")]:
        bond("无线参考时钟与使能", ("U1000", a), ("U6300", b), through=(c,))
    bond("Wi-Fi 32 kHz 时钟", ("R2400", "2"), ("U6300", "31"))
    if parts["U6300"]["48"]["state"] != "NC":
        raise ValueError("AP6275P 48 脚必须悬空")
    for a, b in zip(("AP27", "AN27", "AP25", "AN25", "AP26", "AN26", "AP24", "AN24", "AP28", "AN28"),
                    ("19", "20", "22", "23", "25", "26", "28", "29", "31", "32"), strict=True):
        bond("MIPI DSI", ("U1000", a), ("LCD5200", b))
    if not all(x in parts for x in ("J2500", "J2502", "J5000", "LCD5200", "J5900", "U6700", "J6700", "J9300")):
        raise ValueError("必选外设缺失")
    return {"parts": len(parts), "connected": sum(p["state"] == "wire" for p in rows),
            "nc": sum(p["state"] == "NC" for p in rows), "open": sum(p["state"] == "open" for p in rows),
            "soc_pins": len(parts["U1000"]), "ddr_channels": 4}


def channel(p):
    m = DDR_CHANNEL.fullmatch(p["net"])
    return "ddr-" + m[1].lower() if m else None


def kind_for(ref, pins):
    if len(pins) != 2:
        return None
    m = re.fullmatch(r"([RCLFD])\d+", ref)
    return {"R": "resistor", "C": "cap", "L": "inductor", "F": "fuse"}.get(m[1]) if m else None


def unit_sort(p):
    if p["net"] and POWER.match(p["net"]):
        return (0, natural(p["net"]), natural(p["pin"]))
    return (1, natural(p["net"] or p["name"]), natural(p["pin"]))


def circuit(rows):
    summary = coverage(rows)
    docs, parts = {}, []
    members, unit_members = defaultdict(list), defaultdict(list)
    net_freq = Counter(p["net"] for p in rows if p["net"])
    soc_nets = {p["net"] for p in rows if p["ref"] == "U1000"}
    ram_nets = {p["net"] for p in rows if p["ref"] in {"U3800", "U3801"}}
    direct_bus = soc_nets & ram_nets & {n for n,count in net_freq.items() if count == 2 and DDR_CHANNEL.fullmatch(n)}
    for ref, by_pin in sorted(part_map(rows).items(), key=lambda x: natural(x[0])):
        pp = list(by_pin.values())
        values = {(p["value"], p["package"], p["fit"]) for p in pp}
        if len(values) != 1:
            raise ValueError(f"{ref} 元件属性不一致")
        value, package, fit = values.pop()
        own = defaultdict(list)
        hits = {g for p in pp if (g := channel(p))}
        for p in pp:
            sheet = int(p["sheet"])
            group = BY_SHEET[sheet]
            if sheet in {12, 38} and (g := channel(p) or (next(iter(hits)) if len(hits) == 1 else None)):
                group = g
            own[group].append(p)
        symbol = {}
        unit_groups = {}
        tag = ref + "_chipboard"
        shape = kind_for(ref, pp)
        for group, pins in own.items():
            # Keep BGA power balls numbered and explicit, spread across small units.
            chunks = [sorted(pins, key=unit_sort)]
            if group.startswith("ddr-") and group != "ddr-power" and ref in {"U1000", "U3800", "U3801"}:
                chunks = [chunks[0][:60], chunks[0][60:]]
            elif len(pins) > 54:
                series = chunks[0]
                chunks = [series[i:i+54] for i in range(0, len(series), 54)]
            for i, block in enumerate(filter(None, chunks), 1):
                label = f"{group}-{i}" if len(own) > 1 or len(chunks) > 1 else "1"
                sidecut = (len(block)+1)//2
                if group in {"ddr-a", "ddr-b", "ddr-c", "ddr-d"} and ref in {"U1000", "U3800", "U3801"}:
                    inner = "R" if ref=="U1000" else "L"
                    outer = "L" if inner=="R" else "R"
                    side = [inner if p["net"] in direct_bus else outer for p in block]
                else:
                    side = ["L" if j < sidecut else "R" for j in range(len(block))]
                symbol[label] = [(p["pin"], p["name"], p["type"], s) for p,s in zip(block, side, strict=True)]
                unit_groups[f"{ref}/{tag}.{label}"] = group
        # Keep conventional two-terminal symbol pin numbers in physical order,
        # not in order of the actual nets.
        if shape:
            symbol["1"] = [(p["pin"], p["name"], p["type"], side) for p,side in
                           zip(sorted(pp, key=lambda p: natural(p["pin"])), ("L", "R"), strict=True)]
        caption = f"{value} (DNP)" if fit and value != fit else value
        units = add_device(docs, tag, caption, symbol, kind=shape, package=package or None, pitch=10,
                           description="参考已锁定的原理图引脚。实际采购型号与焊盘仍需板级核对。")
        parts.append({"ref": ref, "mpn": value, "value": caption, "units": units,
                      "nets": {p["pin"]: p["net"] for p in pp if p["state"] == "wire"},
                      "nc": [p["pin"] for p in pp if p["state"] == "NC"]})
        first = BY_SHEET[int(pp[0]["sheet"])]
        if len(own) == 1:
            members[next(iter(own))].append(ref)
        else:
            members[first].append(ref)
            for item, group in unit_groups.items():
                unit_members[group].append(item)
    groups = [{"id": group, "title": title, "anchors": members[group][:1], "members": members[group][1:],
               "unit_members": unit_members[group], "new_page": group.startswith("ddr-")
               or group in {"emmc", "usb-host", "usb-typec", "wifi", "display", "mipi", "ethernet"}}
              for group, title, _ in GROUPS if members[group] or unit_members[group]]
    return {"schema": 1, "project": PROJECT, "parts": parts}, {"schema": 1, "documents": docs}, {
        "paper": "A3", "groups": groups,
    }, summary


def checked_run(name):
    if Path(name).name != name or name in ("", ".", "..") or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("运行目录只能是样例 out 下的一个英文目录")
    out = SAMPLE / "out"
    run = out / name
    if not run.resolve().is_relative_to(out.resolve()):
        raise ValueError("运行目录越过样例 out")
    run.mkdir(parents=False, exist_ok=False)
    return run


def layout_board(data,catalog,rule):
    result=plan(data,catalog,rule)
    fifth=result["pages"][4]
    if fifth["name"]!="P05" or {b["group"] for b in fifth["blocks"]}!={"pmic"}:
        raise ValueError("RK3588 电源详情页的功能归属发生变化，需要重审")
    result["pages"][4]=arrange_pmic_detail(fifth,{p["ref"]:p for p in data["parts"]},catalog["documents"])
    for field in ("local_wires","visible_labels","power_flags"):
        result[field]=sum(p[field] for p in result["pages"])
    return result


def require_main(*,resume=False):
    def git(*args):
        return subprocess.run(["git", "-C", str(ROOT), *args], check=True,
                              encoding="utf-8", capture_output=True).stdout.strip()
    main = git("symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD").removeprefix("origin/")
    if (SAMPLE / ".git").exists() or git("branch", "--show-current") != main:
        raise ValueError("样例使用父仓库主分支，不在样例内建 Git")
    if HARDWARE.resolve() != HARDWARE:
        raise ValueError("样例工程地址已被重定向")
    if resume:
        path=HARDWARE.relative_to(ROOT).as_posix()
        if git("ls-files","--",path):
            raise ValueError("已提交的工程用 verify，只能继续未提交的首次生成")
    elif HARDWARE.exists():
        raise ValueError(f"只在最终目录创建一次，已有工程请用 verify：{HARDWARE}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    ex = sub.add_parser("extract")
    ex.add_argument("--dsn", type=Path, required=True)
    ex.add_argument("--source-index", type=Path, required=True)
    ex.add_argument("--orcad-netlist", type=Path, required=True)
    ex.add_argument("--run", required=True)
    for name in ("prepare", "draw", "resume", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--run", required=True)
        p.add_argument("--cli", default="lceda-pro")
    a = parser.parse_args()
    try:
        folder = checked_run(a.run)
        if a.action == "extract":
            rows = extract(a.dsn, a.source_index, a.orcad_netlist)
            summary = coverage(rows)
            write(folder / "terminals.tsv", rows)
            json_write(folder / "coverage.json", summary)
            print(summary)
            return 0
        cli = shutil.which(a.cli)
        if a.action in {"draw", "resume", "verify"} and (not cli or Path(cli).name.casefold() not in {"lceda-pro", "lceda-pro.exe"}):
            raise ValueError("未找到嘉立创官方 lceda-pro")
        if a.action in {"draw", "resume"}:
            require_main(resume=a.action=="resume")
        data, catalog, rule, summary = circuit(read())
        layout = layout_board(data, catalog, rule)
        for name, obj in {"circuit": data, "catalog": catalog, "layout": layout, "coverage": summary}.items():
            json_write(folder / (name + ".json"), obj)
        print(f"{summary}。Python 版面 {len(layout['pages'])} 页，{layout['local_wires']} 组实线连接", flush=True)
        if a.action == "prepare":
            return 0
        audit = folder / "cli-audit"
        if a.action in {"draw", "resume"}:
            ok = draw_layout(layout, data, catalog, HARDWARE, cli, audit_dir=audit, contest_title=TITLE, erc=True,
                             resume=a.action=="resume")
        else:
            audit.mkdir()
            report = {"ok": False}
            try:
                verify_project(layout, data, project_index(HARDWARE), Bridge(cli, audit), report,
                               contest_title=TITLE, erc=True)
            finally:
                json_write(audit / "verification.json", report)
            ok = report["ok"]
        return 0 if ok else 1
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.CalledProcessError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
