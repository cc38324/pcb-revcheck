"""The new-project and original-directory rules are executable, not just prose."""

import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pcb_revcheck.cad import map_layers, read_drawing, select_geometry
from pcb_revcheck.cad_import import import_geometry
from pcb_revcheck.eda import InputError
from pcb_revcheck.workbench.bootstrap import create, write_blank_project
from pcb_revcheck.workbench.git_project import ProjectRepo, git, init_directory, replace_project_files
from pcb_revcheck.workbench.project_cli import scope_review


@unittest.skipUnless(shutil.which("git"),"Git required")
class TestGitProject(unittest.TestCase):
    def setUp(self):
        self.temp=self.enterContext(TemporaryDirectory())
        self.root=Path(self.temp).resolve()/"FinalBoard"
        self.enterContext(patch.dict(os.environ,{
            "GIT_AUTHOR_NAME":"EDA Test","GIT_AUTHOR_EMAIL":"eda-test@example.invalid",
            "GIT_COMMITTER_NAME":"EDA Test","GIT_COMMITTER_EMAIL":"eda-test@example.invalid",
            "GIT_CONFIG_GLOBAL":str(Path(self.temp)/"gitconfig"),"GIT_CONFIG_NOSYSTEM":"1"}))
        Path(os.environ["GIT_CONFIG_GLOBAL"]).write_text(
            "[user]\nname=EDA Test\nemail=eda-test@example.invalid\n",encoding="utf-8")

    def test_create_initial_commit_in_final_directory(self):
        data=create(self.root,name="测试板",main="main")
        i=self.root/"hardware/FinalBoard/FinalBoard.eprj3"
        self.assertEqual(data["head"],data["initial_commit"])
        self.assertEqual(data["branch"],"main")
        self.assertEqual(data["status"],[])
        self.assertEqual(Path(data["project"]),i)
        self.assertEqual({"AGENTS.md",".gitattributes",".gitignore","README.md","hardware/README.md",
                         "hardware/FinalBoard/FinalBoard.eprj3","hardware/FinalBoard/sch/Schematic1/P1.esch2",
                         "library/footprints/README.md","library/symbols/README.md",
                         "spec/requirements.md","spec/acceptance.md"},
                         set(git(self.root,"diff-tree","--root","--no-commit-id","-r","--name-only","HEAD").splitlines()))
        self.assertEqual(ProjectRepo(self.root).index,i)
        self.assertEqual(ProjectRepo(i.parent).root,self.root)
        self.assertTrue((self.root/"out").is_dir())
        self.assertTrue(git(self.root,'check-ignore','--','out/release/Gerber.zip').strip())
        self.assertEqual([p.name for p in Path(self.temp).iterdir() if p.is_dir()],["FinalBoard"])
        with self.assertRaisesRegex(InputError,"不覆盖"):
            create(self.root)
        with self.assertRaisesRegex(InputError,"已确定"):
            ProjectRepo(i,main="work")
        with self.assertRaisesRegex(InputError,"越出"):
            ProjectRepo(i).relative(Path(self.temp)/"mirror.epcb2")

    def test_commit_does_not_include_unrelated_staged_work(self):
        create(self.root)
        repo=ProjectRepo(self.root)
        staged=self.root/"someone-else.txt"
        staged.write_text("preserve my staging\n",encoding="utf-8")
        git(self.root,"add","--",staged.name)
        i=repo.index
        content=i.read_bytes()+b"\n"
        replace_project_files(repo,[(i,i.read_bytes(),content)])
        repo.commit([i],"edit just the project index")
        self.assertEqual(git(self.root,"show","--pretty=format:","--name-only","HEAD").strip(),repo.relative(i))
        self.assertEqual(git(self.root,"diff","--cached","--name-only").strip(),staged.name)
        self.assertEqual(i.read_bytes(),content)

    def test_uncommitted_file_is_not_overwritten(self):
        create(self.root)
        repo=ProjectRepo(self.root)
        i=repo.index
        original=i.read_bytes()
        i.write_bytes(original+b"\n")
        with self.assertRaisesRegex(InputError,"未提交改动"):
            replace_project_files(repo,[(i,original,b"not a project")])
        self.assertEqual(i.read_bytes(),original+b"\n")

    def test_read_git_blob_and_import_in_place(self):
        init_directory(self.root)
        index,sch,_,pcb,_=write_blank_project(self.root,"CAD lifecycle",True)
        ProjectRepo(index).commit([index,sch,pcb],"native baseline")
        origin=index.read_bytes()
        repo=ProjectRepo(index)
        old=repo.head
        src=Path(__file__).parent/"fixtures"/"cad"/"mechanical.dxf"
        if not src.is_file():
            src=Path(__file__).resolve().parents[1]/"examples"/"mechanical.dxf"
        doc=read_drawing(src,None,None)
        geometry=select_geometry(doc,map_layers(doc,dict.fromkeys(("OUTLINE","PTH","NPTH")),explicit=False),.01)
        with self.assertRaisesRegex(InputError,"不接受输出副本"):
            import_geometry(geometry,index,self.root/"mirror",in_place=True)
        report=import_geometry(geometry,index,in_place=True)
        self.assertEqual(report.eprj3,str(index))
        self.assertEqual((report.pth_written,report.npth_written),(1,1))
        self.assertNotEqual(index.read_bytes(),origin)
        self.assertEqual({line.strip().split(" ",1)[-1] for line in repo.report()["status"]},
                         {index.name,"pcb/PCB1.epcb2"})
        self.assertTrue(scope_review(repo,old)["ok"])
        with self.assertRaisesRegex(InputError,"未提交"):
            import_geometry(geometry,index,in_place=True)
        repo.commit([index,pcb],"checked mechanic geometry")
        self.assertTrue(scope_review(ProjectRepo(index),old)["ok"])
        self.assertEqual(ProjectRepo(index).report()["status"],[])
        self.assertFalse((self.root/"mirror").exists())

    def test_baseline_not_taken_from_a_second_directory(self):
        create(self.root)
        mirror=Path(self.temp)/"Mirror"
        mirror.mkdir()
        (mirror/"Mirror.eprj3").write_text(json.dumps({"name":"sample"}),encoding="utf-8")
        with self.assertRaisesRegex(InputError,"没有独立"):
            ProjectRepo(mirror)
        git(self.root,"config","--local","pcb-revcheck.projectDirectory",mirror.as_posix())
        with self.assertRaisesRegex(InputError,"不在此镜像修改"):
            ProjectRepo(self.root)
