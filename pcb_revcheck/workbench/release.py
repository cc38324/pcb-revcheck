"""Build one clean, Git-addressed manufacturing package from the original project."""

from base64 import b64decode
import csv
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
from zipfile import BadZipFile, ZipFile

from ..eda import InputError, locate_pcb, read_documents, read_index
from .git_project import _actual, _link, git


_ARTIFACTS = {'Gerber':'.zip','BOM':'.csv','Pick_Place':'.csv'}
_GIT_HASH = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z')
_NATIVE = {'.eprj3','.epcb2','.esch2','.ecfg','.evar','.esym','.efoo'}

_OPEN_PCB = """
const a=__CLI__.args;
const pause=t=>new Promise(r=>setTimeout(r,t));
for(let i=0;i<24;i++){
  const p=await eda.dmt_Project.getCurrentProjectInfo();
  if(p?.uuid && (await eda.dmt_Pcb.getPcbInfo(a.board))?.uuid===a.board){
    const tab=await eda.dmt_EditorControl.openDocument(a.board);
    if(!tab) throw Error('cannot open selected PCB');
    for(let j=0;j<20;j++){
      if((await eda.dmt_Pcb.getCurrentPcbInfo())?.uuid===a.board)
        return {project:p.uuid,version:eda.sys_Environment.getEditorCurrentVersion()};
      await pause(400);
    }
    throw Error('selected PCB did not become active');
  }
  await pause(500);
}
throw Error("selected project's PCB is unavailable");
"""

_EXPORT = """
const a=__CLI__.args;
if((await eda.dmt_Project.getCurrentProjectInfo())?.uuid!==a.project ||
   (await eda.dmt_Pcb.getCurrentPcbInfo())?.uuid!==a.board) throw Error('wrong project or board');
const pcb=eda.pcb_ManufactureData;
let f;
if(a.kind==='Gerber') f=await pcb.getGerberFile(a.name);
else if(a.kind==='BOM') f=await pcb.getBomFile(a.name,'csv');
else if(a.kind==='Pick_Place') f=await pcb.getPickAndPlaceFile(a.name,'csv');
if(!f?.size)throw Error(a.kind+' export was empty');
const bytes=await new Promise((resolve,reject)=>{
  const r=new FileReader();
  r.onerror=()=>reject(Error('failed to read '+a.kind));
  r.onload=()=>resolve(String(r.result).split(',')[1]);
  r.readAsDataURL(f);
});
return {size:f.size,bytes};
"""


def official_export(index, uid, outputs, logs, cli, scripts):
    sys.path.insert(0,str(scripts))
    try:
        from native import Bridge
    finally:
        sys.path.remove(str(scripts))
    logs.mkdir()
    b=Bridge(cli,logs)
    with b.session(index):
        ctx=b.invoke(_OPEN_PCB,{'board':uid})
        for kind,path in outputs.items():
            payload=b.invoke(_EXPORT,{'board':uid,'project':ctx['project'],'kind':kind,'name':path.stem},seconds=180)
            raw=b64decode(payload['bytes'],validate=True)
            if not raw or len(raw)!=payload['size']:
                raise InputError(f'{kind} 数据为空或传输不完整')
            with path.open('xb') as f:
                f.write(raw)
    return ctx['version']


def _sha(path):
    with path.open('rb') as f:
        h=sha256()
        for chunk in iter(lambda:f.read(1024*1024),b''):
            h.update(chunk)
    return h.hexdigest()


def _git_snapshot(repo):
    repo.assert_current()
    if not repo.head or not _GIT_HASH.fullmatch(repo.head):
        raise InputError('先提交工程的基线，再生成制造包')
    if git(repo.root,'status','--porcelain=v1','--untracked-files=all'):
        raise InputError('正式导出须使用干净的主分支，先提交或处理影响版本的改动')
    native=repo.index.parent
    sources=[repo.index]
    for name in ('sch','pcb'):
        parent=native/name
        if _link(parent):raise InputError(f'原生资料不得经过外部链接：{parent}')
        if parent.exists():
            for p in parent.rglob('*'):
                if _link(p):raise InputError(f'原生资料不得经过外部链接：{p}')
                if p.is_file() and p.suffix.lower() in _NATIVE:sources.append(p)
    repo.require_clean_files(sources)
    result={}
    for p in sorted(sources):
        rel=repo.relative(p)
        before=git(repo.root,'rev-parse',f'{repo.head}:{rel}').strip()
        actual=git(repo.root,'hash-object',f'--path={rel}','--',p).strip()
        if before!=actual:
            raise InputError(f'{rel} 的内容不是已提交的源文件')
        result[rel]=_sha(p)
    return result


def _safe_output(root, path):
    if _actual(path)!=path or path==root or not path.is_relative_to(root):
        raise InputError(f'输出位置越界或经过链接：{path}')


def _purgeable(out, path):
    _safe_output(out,path)
    if not path.exists():return
    if not path.is_dir():raise InputError(f'发布输出必须是目录：{path}')
    directories=[path]
    while directories:
        for item in directories.pop().iterdir():
            if _link(item):raise InputError(f'发布目录含链接，未递归删除：{item}')
            if item.is_dir():directories.append(item)


def _csv_rows(path):
    raw=path.read_bytes()
    encoding='utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig'
    text=raw.decode(encoding)
    header=next((line for line in text.splitlines() if line.strip()),'')
    rows=[r for r in csv.reader(StringIO(text),delimiter='\t' if '\t' in header else ',')
          if any(field.strip() for field in r)]
    if len(rows)<2 or len(rows[0])<2:
        raise InputError(f'{path.name} 没有可用表头和数据行')
    return len(rows)-1


def _gerber_members(path):
    try:
        with ZipFile(path) as z:
            entries={}
            for item in z.infolist():
                p=PurePosixPath(item.filename)
                if p.is_absolute() or '..' in p.parts or '\\' in item.filename or ':' in item.filename:
                    raise InputError(f'Gerber 压缩包内存在无效路径：{item.filename}')
                if item.is_dir():continue
                if item.filename in entries:raise InputError('Gerber 压缩包内存在重复文件名')
                data=z.read(item)
                entries[item.filename]={'bytes':len(data),'sha256':sha256(data).hexdigest()}
            names=[PurePosixPath(n).name.lower() for n in entries if entries[n]['bytes']]
            if not any(n.endswith(('.gtl','.gbl')) or n.endswith('.gbr') and 'copper' in n for n in names):
                raise InputError('Gerber 压缩包没有铜层文件')
            if not any(n.endswith(('.gko','.gm1')) or n.endswith('.gbr') and 'outline' in n for n in names):
                raise InputError('Gerber 压缩包没有板框文件')
            return entries
    except BadZipFile as exc:
        raise InputError('Gerber 压缩包损坏') from exc


def release(repo, *, cli, scripts, board=None, exporter=official_export):
    """Fresh stage -> validated package. Never expose a partial package or reuse old files."""
    root=repo.root
    pcb,_=locate_pcb(repo.index,board)
    repo.relative(pcb)
    document,_=read_documents(pcb.read_text(encoding='utf-8-sig'),pcb)
    if document.uuid not in read_index(repo.index).get('profile',{}).get('pcbs',{}):
        raise InputError('所选 PCB 不在当前工程索引中')
    sources=_git_snapshot(repo)
    out=root/'out'
    _safe_output(root,out)
    if git(root,'ls-files','--','out') or not git(root,'check-ignore','--','out/',check=False).strip():
        raise InputError('请先在工程 .gitignore 忽略 /out/ 并提交；不清理任何已经纳入 Git 的文件')
    out.mkdir(exist_ok=True)
    final=out/'release'
    work=out/'.release-work'
    lock=out/'.release-lock'
    _safe_output(out,lock)
    try:
        lock.touch(exist_ok=False)
    except FileExistsError as exc:
        raise InputError('已有制造导出占用 out/.release-lock；不要并发打包') from exc
    try:
        for path in (final,work):_purgeable(out,path)
        for path in (final,work):
            if path.exists():shutil.rmtree(path)
        stage=work/'package'
        stage.mkdir(parents=True)
        name=re.sub(r'[^0-9A-Za-z._-]+','-',f'{root.name}-{pcb.stem}').strip('-._')[:54] or 'PCB'
        stem=f'{name}_{repo.head}'
        outputs={kind:stage/f'{stem}_{kind}{ext}' for kind,ext in _ARTIFACTS.items()}
        try:
            version=exporter(repo.index,document.uuid,outputs,work/'cli',cli,scripts)
            if not version or set(stage.iterdir())!=set(outputs.values()):
                raise InputError('正式打包缺少预期文件或生成了未登记的文件')
            files={}
            for kind,path in outputs.items():
                if not path.is_file() or _link(path) or not path.stat().st_size:
                    raise InputError(f'{kind} 文件丢失、为空或不是普通文件')
                files[kind]={'file':path.name,'bytes':path.stat().st_size,'sha256':_sha(path),'git_commit':repo.head}
                if kind=='Gerber':files[kind]['members']=_gerber_members(path)
                else:files[kind]['rows']=_csv_rows(path)
            report={'schema':1,'project':repo.index.stem,'board':repo.relative(pcb),'git_commit':repo.head,
                    'branch':repo.main,'editor_version':version,'utc':datetime.now(timezone.utc).isoformat(),
                    'sources_sha256':sources,'artifacts':files}
            manifest=stage/f'{stem}_manifest.json'
            manifest.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
            if _git_snapshot(repo)!=sources:
                raise InputError('导出过程中源文件发生变化，不发布该批输出')
            if any(_sha(stage/d['file'])!=d['sha256'] for d in files.values()):
                raise InputError('导出文件写后复核失败')
            _purgeable(out,final)
            if final.exists():raise InputError('导出期间发布目录被其他进程创建')
            _purgeable(work,stage)
            stage.rename(final)
        except BaseException:
            _purgeable(work,stage)
            if stage.exists():shutil.rmtree(stage)
            raise
        return {'ok':True,'git_commit':repo.head,'output':str(final),'manifest':str(final/manifest.name),
                'artifacts':{kind:str(final/p.name) for kind,p in outputs.items()}}
    finally:
        lock.unlink(missing_ok=True)
