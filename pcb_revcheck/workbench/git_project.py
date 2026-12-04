"""Manage the one authoritative Git work directory of an EDA project."""

import os
from pathlib import Path
import shutil
import stat
import subprocess
from tempfile import NamedTemporaryFile

from ..eda import InputError, locate_index, read_index, structured_index


# Do not let an inherited environment silently redirect operations.
_REPO_ENV={"GIT_DIR","GIT_WORK_TREE","GIT_COMMON_DIR","GIT_INDEX_FILE","GIT_NAMESPACE",
           "GIT_OBJECT_DIRECTORY","GIT_ALTERNATE_OBJECT_DIRECTORIES","GIT_PREFIX"}


def git(root, *args, check=True, binary=False):
    env={k:v for k,v in os.environ.items() if k.upper() not in _REPO_ENV}
    # check-ignore takes literal paths and rejects the global pathspec magic flag.
    mode=[] if args[0]=='check-ignore' else ['--literal-pathspecs']
    p=subprocess.run(["git","-C",str(root),*mode,*map(str,args)],
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,check=False)
    if check and p.returncode:
        reason=p.stderr.decode("utf-8",errors="replace").strip() or p.stdout.decode("utf-8",errors="replace").strip()
        raise InputError(f"Git {args[0]} 未完成，{reason}")
    return p.stdout if binary else p.stdout.decode("utf-8",errors="surrogateescape")


def _link(p):
    if p.is_symlink():
        return True
    if os.name!="nt":
        return False
    try:
        return p.lstat().st_reparse_tag==stat.IO_REPARSE_TAG_MOUNT_POINT
    except FileNotFoundError:
        return False


def _actual(path):
    p=Path(os.path.abspath(path))
    if any(_link(q) for q in (p,*p.parents)):
        raise InputError(f"请使用原工程实际路径，不沿文件链接或目录联接写入 {p}")
    return p.resolve()


def _branch(root, explicit, current):
    found=set(git(root,"for-each-ref","--format=%(refname:short)","refs/heads").splitlines())
    remote=git(root,"symbolic-ref","--quiet","--short","refs/remotes/origin/HEAD",check=False).strip()
    origin=remote.removeprefix("origin/") if remote.startswith("origin/") else None
    configured=git(root,"config","--local","--get","pcb-revcheck.mainBranch",check=False).strip()
    certain=configured or (origin if origin in found else None)
    defaults=found & {"main","master"}
    certain=certain or (next(iter(defaults)) if len(defaults)==1 else None)
    if certain:
        if explicit and explicit!=certain:
            raise InputError(f"工程主分支已确定为 {certain}，不接受改用 {explicit}")
        return certain
    if explicit:
        if explicit not in found|{current}:
            raise InputError(f"指定主分支 {explicit} 不存在")
        return explicit
    if not found and current in ("main","master"):
        return current
    raise InputError("无法唯一识别主分支，请使用 --main 指定现有主分支")


class ProjectRepo:
    def __init__(self, project, *, main=None):
        chosen=_actual(project)
        if chosen.is_dir():
            chosen=_actual(locate_index(chosen))
        if chosen.suffix.lower()!=".eprj3" or not chosen.is_file() or _link(chosen):
            raise InputError("须指定原工程目录或普通 .eprj3 工程索引")
        read_index(chosen)
        folder=chosen.parent
        if len(chosen.parents)>=3:
            root=chosen.parents[2]
            if chosen==structured_index(root):
                folder=root
        self.root,self.index=folder,chosen
        gdir=folder/".git"
        if _link(gdir) or not gdir.is_dir():
            raise InputError("原工程目录没有独立的 .git，或它是链接工作区，不能在镜像或 worktree 修改")
        top=Path(git(folder,"rev-parse","--show-toplevel").strip()).resolve()
        actual=Path(git(folder,"rev-parse","--absolute-git-dir").strip()).resolve()
        if top!=folder.resolve() or actual!=gdir.resolve():
            raise InputError("Git 根目录不是所选工程目录")
        recorded=git(folder,"config","--local","--get","pcb-revcheck.projectDirectory",check=False).strip()
        if recorded and Path(recorded).resolve()!=folder:
            raise InputError(f"Git 记录的原工程目录是 {recorded}，不在此镜像修改")
        self.branch=git(folder,"symbolic-ref","--quiet","--short","HEAD",check=False).strip()
        if not self.branch:
            raise InputError("当前是分离 HEAD，不修改工程")
        self.main=_branch(folder,main,self.branch)
        if self.branch!=self.main:
            raise InputError(f"当前在 {self.branch}，主分支是 {self.main}，保留现有改动并停止")
        self.head=git(folder,"rev-parse","--verify","HEAD",check=False).strip() or None
        if any((gdir/n).exists() for n in ("MERGE_HEAD","CHERRY_PICK_HEAD","REVERT_HEAD","rebase-merge","rebase-apply","sequencer")):
            raise InputError("Git 正在合并、变基或应用提交，先完成该操作")
        if git(folder,"ls-files","--unmerged"):
            raise InputError("工程内有未解决的 Git 冲突")
        self.marker=gdir

    def relative(self,path):
        p=_actual(path)
        try:
            parts=p.relative_to(self.root).parts
        except ValueError as e:
            raise InputError(f"工程文件越出了所选目录 {p}") from e
        probe=self.root
        if not parts or any(x.lower() in (".git","..") for x in parts):
            raise InputError("目标不是工程目录中的设计文件")
        for part in parts:
            probe/=part
            if _link(probe) or not probe.resolve().is_relative_to(self.root.resolve()):
                raise InputError(f"工程文件经过外部链接 {probe}")
        return Path(*parts).as_posix()

    def report(self):
        upstream=git(self.root,"rev-parse","--abbrev-ref","--symbolic-full-name","@{upstream}",check=False).strip() or None
        relation=None
        if upstream:
            behind,ahead=map(int,git(self.root,"rev-list","--left-right","--count",f"{upstream}...HEAD").split())
            relation={"ahead":ahead,"behind":behind}
        return {"project":str(self.index),"root":str(self.root),"branch":self.branch,"main":self.main,
                "head":self.head,"upstream":upstream,"relation":relation,
                "status":git(self.root,"-c","core.quotepath=false","status","--porcelain=v1","--untracked-files=all").splitlines()}

    def assert_current(self):
        check=ProjectRepo(self.index,main=self.main)
        if check.head!=self.head:
            raise InputError("工程提交在操作期间变化，请重新读取差异")
        return check

    def require_clean_files(self, paths):
        rel=[self.relative(path) for path in paths]
        if not self.head:
            raise InputError("先提交原工程的基线版本，再修改原生工程文件")
        for name in rel:
            entry=git(self.root,"ls-files","-v","--",name).strip()
            if not entry:
                raise InputError(f"{name} 尚未纳入 Git，先建立基线")
            if not entry.startswith("H "):
                raise InputError(f"{name} 的 Git 标志不允许可靠检查工作区")
        if git(self.root,"status","--porcelain=v1","--untracked-files=all","--",*rel):
            raise InputError("将要编辑的文件已有未提交改动，请先处理这些文件；其他文件可保留原状")

    def blob(self, ref, path):
        if not ref or str(ref).startswith("-") or ":" in ref:
            raise InputError("基线应为 Git 提交、标签或分支")
        rev=git(self.root,"rev-parse","--verify","--end-of-options",f"{ref}^{{commit}}").strip()
        return rev,git(self.root,"cat-file","blob",rev+":"+self.relative(path),binary=True)

    def commit(self, paths, message):
        rel=[self.relative(p) for p in paths]
        if not rel or len(rel)!=len(set(rel)) or not message.strip():
            raise InputError("提交时需要非重复的明确文件清单和提交说明")
        if rel!=[self.relative(self.root/name) for name in rel]:
            raise InputError("提交路径不在项目内")
        if any((self.root/name).is_dir() for name in rel):
            raise InputError("请指定具体文件，避免提交目录内不相关的改动")
        self.assert_current()
        staged=set(git(self.root,"diff","--cached","--name-only","-z").split("\0"))-{""}
        overlap=staged.intersection(rel)
        if overlap:
            raise InputError(f"文件已有暂存内容，不覆盖原暂存 {', '.join(sorted(overlap))}")
        if self.head is None and staged:
            raise InputError("初始提交有其他暂存文件，请先核对")
        git(self.root,"add","-A","--",*rel)
        git(self.root,"commit","--only","-m",message,"--",*rel)
        return ProjectRepo(self.index,main=self.main).report()


def init_directory(folder, main="main"):
    root=_actual(folder)
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise InputError("新工程须为新路径或空目录，不覆盖已有工程，也不对目录联接写入")
    if shutil.which("git") is None:
        raise InputError("找不到 Git")
    root.mkdir(parents=True,exist_ok=True)
    git(root,"check-ref-format","--branch",main)
    git(root,"init",f"--initial-branch={main}","--template=")
    git(root,"config","--local","pcb-revcheck.mainBranch",main)
    git(root,"config","--local","pcb-revcheck.projectDirectory",root.as_posix())
    return root


def _same_file_replace(path, data):
    # One staged byte stream for atomic file replacement, never a project mirror.
    with NamedTemporaryFile(prefix=f".{path.stem}-",suffix=".tmp",dir=path.parent,delete=False) as f:
        scratch=Path(f.name)
        f.write(data)
    try:
        scratch.chmod(stat.S_IMODE(path.stat().st_mode))
        os.replace(scratch,path)
    finally:
        scratch.unlink(missing_ok=True)


def replace_project_files(repo, changes):
    """Replace only the stated paths and compare actual readback, without a shadow tree."""
    repo.assert_current()
    repo.require_clean_files([p for p,_,_ in changes])
    for p,before,_ in changes:
        if p.read_bytes()!=before:
            raise InputError(f"{p.name} 已被其他进程修改，请重新读取")
    written=[]
    try:
        for p,before,after in changes:
            repo.relative(p)
            if p.read_bytes()!=before:
                raise InputError(f"{p.name} 写入前发生变化")
            if before!=after:
                _same_file_replace(p,after)
                written.append((p,before,after))
        if any(p.read_bytes()!=after for p,_,after in changes):
            raise InputError("原目录写入后读回不一致")
        repo.assert_current()
    except BaseException:
        for p,before,after in reversed(written):
            repo.relative(p)
            if p.is_file() and p.read_bytes()==after:
                _same_file_replace(p,before)
        raise
    return [repo.relative(p) for p,_,_ in written]
