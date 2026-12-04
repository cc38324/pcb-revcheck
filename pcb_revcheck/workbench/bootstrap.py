"""Initialize a blank native project directly in its own main-branch directory."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from uuid import uuid4

from ..eda import InputError, locate_pcb, read_documents, read_index, structured_index
from .git_project import ProjectRepo, git, init_directory


INSTRUCTIONS = """# 嘉立创工程维护约定

- 当前目录是唯一编辑工作目录。AI 发起变更之前核对该目录、主分支、工作区和提交关系。
- 禁止复制、克隆、镜像、导出整工程去另一目录修改，也禁止用 Git 分支或 worktree 作为编辑副本。
- 在原工程目录直接改动。跨项目复用只读取来源，按明确位号和端口把选中的功能块或局部图元写入本工程。
- 保护未授权的器件、铜、板边、规则及其他人未提交的工作。需要同时改动的原生文件出现未提交冲突时先说明，不覆盖。
- 在原目录读回已改文件并在同一主分支按功能提交。只暂存本次相关文件，不擅自推送。
- 对比基线从 Git 对象或历史读出，不另建工程副本。生产结论以所需的工程验证为准。
- 需求与验收放 `spec/`，符号及封装放 `library/`，唯一原生工程放 `hardware/`。运行输出统一放 `out/`，不提交。
- 制造资料从干净的主分支 HEAD 用 `project-release` 导出。每次先整目录清除 `out/release/` 中的旧资料，不复用旧文件。Gerber ZIP、BOM、贴片坐标与报告必须可追到同一个完整 Git hash。生成失败不留看似可用的半包。
"""

TYPES = "*.eprj3 text eol=lf\n*.epcb2 text eol=lf\n*.esch2 text eol=lf\n*.esym text eol=lf\n*.efoo text eol=lf\n"
IGNORE = "/out/\n.eda-local/\n.DS_Store\nThumbs.db\n*.tmp\n"


def _write(target,text):
    with target.open("x",encoding="utf-8",newline="\n") as f:
        f.write(text)


def _json(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"))


def _key():
    return uuid4().hex[:16]


def write_structure(root,label):
    docs={
        'README.md': f'# {label}\n\n需求与验收见 `spec/`，库文件见 `library/`，可编辑原生工程见 `hardware/`。\n每次运行的产物在 `out/`，不进 Git。\n',
        'spec/requirements.md': f'# {label}需求说明\n\n记录用途、供电、接口、机械边界和明确不做的事项。尚未确认的内容标为待定。\n',
        'spec/acceptance.md': '# 验收口径\n\n按功能列出预期行为、检查方法和通过条件。记录所用工程的 Git 提交和实测证据。\n',
        'library/footprints/README.md': '# 封装库\n\n保存工程自建或明确纳入版本的封装与尺寸、脚号和来源记录。\n',
        'library/symbols/README.md': '# 原理图符号库\n\n保存工程自建或明确纳入版本的符号与脚号依据。\n',
        'hardware/README.md': '# 原生硬件工程\n\n打开子目录内同名 `.eprj3`。在原目录修改并提交，不维护另一份可写工程。\n',
    }
    result=[]
    for name,content in docs.items():
        path=root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        _write(path,content)
        result.append(path)
    (root/'out').mkdir()
    return result


def write_blank_project(root,name,with_pcb):
    pid,bid,sid,uid=(_key() for _ in range(4))
    d=datetime.now(timezone.utc)
    stamp=int(d.timestamp()*1000)
    dt=d.strftime("%Y-%m-%d %H:%M:%S")
    version={"source":"","version":str(stamp),"updateTime":stamp}
    meta={"name":name,"owner_uuid":pid,"creator_uuid":pid,"modifier_uuid":pid,"created_at":dt,"updated_at":dt,
          "content":"","archive":False,"cbb_project":0,"thumb":"","ticket":3,"g_ticket":3,"boards":[],
          "block_symbol_attrs_groups":{},"default_sheet":uid,"branch_uuid":pid,"pcb_count":0,"format":"folder",
          "config":{"defaultSheet":uid,"settings":{}},"profile":{"boards":{bid:{"uuid":bid,"title":"Board1","zIndex":1}},
          "schematics":{sid:{"uuid":sid,"name":"Schematic1","board":bid,**version}},
          "sheets":{uid:{"uuid":uid,"title":"P1","schematic_uuid":sid,"zIndex":1,**version}},
          "pcbs":{},"panels":{},"blockSymbols":{},"owner":{"username":""},"simSchematics":{},"simulations":{}}}
    index=root/(root.name+".eprj3")
    sheet=root/"sch"/"Schematic1"/"P1.esch2"
    sheet.parent.mkdir(parents=True)
    rows=[
        ({"type":"DOCHEAD","ticket":1},{"docType":"SCH_PAGE","client":uid,"uuid":uid,"version":str(stamp),
                                          "updateTime":stamp,"editVersion":"4.1.69","user":{}}),
        ({"type":"CANVAS","id":"CANVAS","ticket":2},{"originX":0,"originY":0,"yAxisDirection":"up"}),
        ({"type":"META","id":"META","ticket":3},{"title":"P1","schematic":sid,"source":"","zIndex":1}),
    ]
    _write(sheet,"".join(_json(h)+"||"+_json(b)+"|\n" for h,b in rows))
    pcb=None
    pcb_uid=None
    if with_pcb:
        pcb_uid=_key()
        meta["profile"]["pcbs"][pcb_uid]={"uuid":pcb_uid,"board":bid,"parent_uuid":"","title":"PCB1",**version}
        meta["pcb_count"]=1
        pcb=root/"pcb"/"PCB1.epcb2"
        pcb.parent.mkdir()
        board_rows=[
            ({"type":"DOCHEAD","ticket":1},{"docType":"PCB","client":pcb_uid,"uuid":pcb_uid,
                      "version":str(stamp),"updateTime":stamp,"editVersion":"4.1.69","user":{}}),
            ({"type":"CANVAS","id":"CANVAS","ticket":2},{"originX":0,"originY":0,"unit":"mil","gridXSize":5,
                 "gridYSize":5,"snapXSize":5,"snapYSize":5,"altSnapXSize":1,"altSnapYSize":1,"gridType":"OUTLETS",
                 "multiGridType":"NONE","multiGridRatio":5,"highlightValue":.5,"layerBrightness":"NORMAL"}),
            ({"type":"META","id":"META","ticket":3},{"title":"PCB1","board":bid,"parent":"","source":"","zIndex":None}),
        ]
        for s,(layer,type_,label,color) in enumerate((
                (1,"TOP","Top Layer","#ff0000"),(2,"BOTTOM","Bottom Layer","#0000ff"),
                (11,"OUTLINE","Board Outline Layer","#ff00ff"),(12,"MULTI","Multi-Layer","#c0c0c0"),
                (47,"DRILL","Hole Layer","#222222")),4):
            board_rows.append(({"type":"LAYER","id":_json(["LAYER",layer]),"ticket":s},
                               {"layerId":layer,"layerType":type_,"layerName":label,"use":True,"show":True,
                                "locked":False,"activeColor":color,"activateTransparency":1,
                                "inactiveColor":color,"inactiveTransparency":.5}))
        _write(pcb,"".join(_json(h)+"||"+_json(b)+"|\n" for h,b in board_rows))
    _write(index,json.dumps(meta,ensure_ascii=False,indent=2)+"\n")
    return index,sheet,uid,pcb,pcb_uid


def verify_native_pcb(index,uid,pcb_uid,cli,scripts,logs):
    sys.path.insert(0,str(scripts))
    try:
        from native import Bridge
    finally:
        sys.path.remove(str(scripts))
    logs.mkdir(parents=True)
    b=Bridge(cli,logs)
    with b.session(index):
        ctx=b.open_page(uid,1)
        got=b.on(ctx,uid,"""
const p = await eda.dmt_Pcb.getPcbInfo(a.pcb);
if (!p || p.parentBoardName !== 'Board1') throw Error('PCB 没有关联到授权的 Board1');
const t = await eda.dmt_EditorControl.openDocument(a.pcb);
if (!t) throw Error('PCB 未打开');
if (typeof eda.dmt_EditorControl.waitForDocumentReady === 'function' &&
    !(await eda.dmt_EditorControl.waitForDocumentReady(t))) throw Error('PCB 未就绪');
for (let tries=0; tries<12; ++tries) {
  const current = await eda.dmt_Pcb.getCurrentPcbInfo();
  if (current?.uuid===a.pcb) return {uuid:current.uuid};
  await pause(350);
}
throw Error('PCB 页没有切到预期 UUID');
""",{"pcb":pcb_uid})
    pcb,_=locate_pcb(index)
    doc,_=read_documents(pcb.read_text(encoding="utf-8-sig"),pcb)
    entry=read_index(index)["profile"]["pcbs"].get(doc.uuid)
    if got["uuid"]!=doc.uuid or not entry:
        raise InputError("客户端写盘后 PCB 与工程索引未对齐")
    return pcb


def create(folder, *, name=None, main="main", cli=None, scripts=None):
    folder=Path(folder)
    label=folder.name if name is None else name
    if not label.strip() or any(c in label for c in "\r\n\0"):
        raise InputError("请输入真实的单行项目名称")
    root=init_directory(folder,main)
    for filename in ("user.name","user.email"):
        if not git(root,"config","--get",filename,check=False).strip():
            raise InputError(f"请先设置 Git {filename}，空 Git 目录已保留在原路径")
    _write(root/".gitignore",IGNORE)
    _write(root/".gitattributes",TYPES)
    _write(root/"AGENTS.md",INSTRUCTIONS)
    paths=write_structure(root,label.strip())
    native=structured_index(root).parent
    index,sheet,uid,pcb,pcb_uid=write_blank_project(native,label.strip(),cli is not None)
    paths.extend([index,sheet,root/".gitignore",root/".gitattributes",root/"AGENTS.md"])
    if pcb is not None:
        if verify_native_pcb(index,uid,pcb_uid,cli,scripts,root/'out'/'cli-init')!=pcb:
            raise InputError("打开的不是所选工程目录的 PCB")
        paths.append(pcb)
        paths.extend(sorted(native.glob('sch/**/*.ecfg')))
    repo=ProjectRepo(index,main=main)
    result=repo.commit(paths,"创建嘉立创工程基线")
    result.update(initial_commit=result["head"],mode="native_schematic_and_pcb" if cli else "schematic_only")
    return result
