"""Offline Altium export from the saved, original EasyEDA Pro folder project."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from .eda import InputError, read_index, structured_index
from .workbench.git_project import ProjectRepo


def cli(*args):
    exe = shutil.which("lceda-pro")
    if not exe:
        raise InputError("找不到嘉立创 EDA 专业版官方命令 lceda-pro")
    proc = subprocess.run([exe, *args], capture_output=True, timeout=120, check=False)
    for line in reversed(proc.stdout.decode("utf-8-sig", errors="replace").splitlines()):
        if not line.startswith("{"):
            continue
        result = json.loads(line)
        if not result.get("ok"):
            raise InputError(str(result.get("error", "编辑器命令未完成")))
        return result["value"]
    raise InputError(proc.stderr.decode("utf8", errors="replace")[:400] or "未收到编辑器响应")


# Compare the saved document IDs, including repeated sheet titles, before
# invoking the project-wide export. Only the BenchScope profile needs stacks.
EXPORT = """
const a=__CLI__.args, ed=eda.dmt_EditorControl;
const same=(docs,expected)=>docs?.length===Object.keys(expected).length &&
    docs.every(d=>expected[d.uuid]===d.name);
let ready=false;
for(let i=0;i<60;i++){
    if(await eda.dmt_Project.getCurrentProjectInfo()){
        const pcbs=await eda.dmt_Pcb.getAllPcbsInfo();
        const pages=(await eda.dmt_Schematic.getAllSchematicsInfo())?.flatMap(s=>s.page || []);
        if(same(pcbs,a.pcbs) && same(pages,a.sheets)){
            ready=true;
            break;
        }
    }
    await new Promise(resolve=>setTimeout(resolve,400));
}
if(!ready) throw Error("Project index does not match the saved source");
const result={stacks:{}};
for(const uuid of a.open){
    const tab=await ed.openDocument(uuid);
    if(!tab || !await ed.waitForDocumentReady(tab) || !await ed.activateDocument(tab))
        throw Error("Editor not ready");
    if((await eda.dmt_Pcb.getCurrentPcbInfo())?.uuid!==uuid)
        throw Error("Unexpected active PCB");
    if(a.review) result.stacks[a.pcbs[uuid]]=await eda.pcb_Layer.getStackup();
    if(uuid===a.open[0]){
        const zip=await eda.pcb_ManufactureData.getAltiumDesignerFile(a.name);
        if(!zip?.size) throw Error("Export failed");
        await eda.sys_FileSystem.saveFileToFileSystem(a.target,zip);
        result.size=zip.size;
    }
}
return result;
"""


def export_request(index, target, review):
    profile = read_index(index)["profile"]
    args = {k: {uid: row["title"] for uid, row in profile[k].items()} for k in ("pcbs", "sheets")}
    if not args["pcbs"]:
        raise InputError("原工程没有 PCB，无法调用 AD 导出")
    if review:
        lookup = {name: uid for uid, name in args["pcbs"].items()}
        if len(args["pcbs"]) != 2 or set(lookup) != {"Main", "Base"}:
            raise InputError("BenchScope 评审版要求原工程内有 Main、Base 两块板")
        order = [lookup["Main"], lookup["Base"]]
    else:
        order = [next(iter(args["pcbs"]))]
    return dict(args, name=index.stem, target=target.as_posix(), open=order, review=review)


def native_export(index, work, *, review=True):
    archive = work / "official.zip"
    if archive.exists():
        raise FileExistsError(archive)
    args = export_request(index, archive, review)
    sessions = cli("session", "list")
    for session in sessions:
        if session["status"] != "closed" and session.get("path") and Path(session["path"]).resolve() == index:
            raise InputError("原工程已在编辑器打开，请先保存并关闭对应窗口")
    opened = cli("open", "--path", str(index), "--mode", "offline")
    sid = opened["sessionId"]
    if not opened.get("headless") or any(s["sessionId"] == sid for s in sessions):
        raise InputError("未取得新的后台会话，已保留现有窗口")
    try:
        if opened["mode"] != "OFFLINE" or Path(opened["path"]).resolve() != index:
            raise InputError("编辑器打开的工程或工作模式不符")
        info = cli(
            "invoke", "--session", sid, "--code", EXPORT, "--args", json.dumps(args), "--timeout", "90000"
        )
        if archive.stat().st_size != info["size"] or not info["size"]:
            raise InputError("嘉立创 AD 导出不完整")
        with zipfile.ZipFile(archive) as z:
            if z.testzip() is not None or not any(p.lower().endswith(".pcbdoc") for p in z.namelist()):
                raise InputError("AD 压缩包校验失败或缺少 PcbDoc")
        if review:
            for board in ("Main", "Base"):
                (work / f"{board}-native.json").write_text(
                    json.dumps({"name": board, "stack": info["stacks"][board]}), encoding="utf8"
                )
    finally:
        cli("session", "close", "--session", sid)
    return archive


def next_output(out, name="BenchScope"):
    """Keep both the extracted work and all previous archives intact."""
    i = 1
    while True:
        dest = out / (name + "-AD" + ("" if i == 1 else f"-{i}"))
        if not any(
            p.exists() or p.is_symlink()
            for p in (dest, dest.with_name(dest.name + ".zip"), dest.with_name(dest.name + "-original.zip"))
        ):
            return dest
        i += 1


def fingerprint(index):
    files = [index]
    for subdir in ("pcb", "sch"):
        files.extend(
            p for p in (index.parent / subdir).rglob("*") if p.suffix.lower() in {".epcb2", ".esch2", ".ecfg"}
        )
    return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def default_project():
    cwd = Path.cwd()
    for path in (cwd, *cwd.parents):
        if structured_index(path).is_file():
            return path
    if any(cwd.glob("*.eprj3")):
        return cwd
    # Short command from this tool checkout in the shared local workspace.
    tool = Path(__file__).resolve().parents[1]
    if cwd == tool:
        sibling = tool.parent / "ESP32Projects/BenchScope"
        if structured_index(sibling).is_file():
            return sibling
    raise InputError("请指定原工程根目录或 .eprj3 路径")


def reader_for(root):
    if path := os.environ.get("EASYEDATOOL"):
        return Path(path).resolve()
    name = "easyedatool.exe" if os.name == "nt" else "easyedatool"
    for folder in (root.parent.parent, Path(__file__).resolve().parents[2]):
        path = folder / "EasyEdaTool/target/release" / name
        if path.is_file():
            return path
    return Path(shutil.which(name) or name).resolve()


def run(source, out=None, *, raw=False, check=False):
    repo = ProjectRepo(source)
    index = repo.index
    out = out.resolve() if out is not None else repo.root / "out"
    if not raw and index != repo.root / "hardware/BenchScope/BenchScope.eprj3":
        raise InputError("此工程请用 --raw 导出原始 AD 包；双板校正仅用于 BenchScope")
    if (
        out == index.parent
        or out.is_relative_to(index.parent / "pcb")
        or out.is_relative_to(index.parent / "sch")
    ):
        raise InputError("请将输出目录放在原生文档目录之外")
    before = fingerprint(index)
    print("原工程", index)
    print("输出目录", out)
    if not raw:
        from . import benchscope_ad as ad

        reader = reader_for(repo.root)
        if not reader.is_file():
            raise InputError(f"请用 EASYEDATOOL 指定支持 Altium 网表的 EasyEdaTool，未找到 {reader}")
        project = ad.Project(repo.root, repo.root / "build", reader)
        snapshot = ad.source_state(project)
        print("双板评审版", snapshot[0])
    if not shutil.which("lceda-pro"):
        raise InputError("缺少 lceda-pro 官方命令")
    if check:
        export_request(index, out / "official.zip", not raw)
        print("输入检查通过，未打开编辑器或写入导出文件。")
        return
    build = repo.root / "build"
    build.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="ad-export-", dir=build) as folder:
        work = Path(folder)
        official = native_export(index, work, review=not raw)
        if not raw:
            project = ad.Project(repo.root, work, reader)
            files = ad.prepare(project, official)
            if ad.source_state(project) != snapshot:
                raise InputError("导出期间原理图或 PCB 的读回记录已变化")
        if fingerprint(index) != before:
            raise InputError("导出期间原工程已被修改，请保存后重新导出")
        dest = next_output(out, index.stem)
        if raw:
            target = dest.with_name(dest.name + "-original.zip")
            out.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as f, official.open("rb") as stream:
                shutil.copyfileobj(stream, f)
            print(target)
        else:
            ad.publish(files, official, dest)


def main(argv=None, *, project=None):
    parser = argparse.ArgumentParser(
        prog="pcb-revcheck export-ad",
        description="从嘉立创专业版已保存的原工程离线导出 Altium Designer 文件。",
    )
    parser.add_argument("source", nargs="?", type=Path, help="原工程根目录或 .eprj3 文件")
    parser.add_argument("--out", type=Path, help="输出目录，默认使用原工程 out/，同名文件自动递增编号")
    parser.add_argument("--raw", action="store_true", help="仅保留官方原始 ZIP，不执行 BenchScope 专用校正")
    parser.add_argument("--check", action="store_true", help="检查输入、读回记录与依赖，不启动编辑器")
    args = parser.parse_args(argv)
    try:
        run(args.source or project or default_project(), args.out, raw=args.raw, check=args.check)
    except (
        ImportError,
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
    ) as exc:
        print(f"AD 导出失败，{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
