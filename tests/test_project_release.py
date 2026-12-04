from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from pcb_revcheck.eda import InputError, locate_pcb, structured_index
from pcb_revcheck.workbench.bootstrap import IGNORE,write_blank_project
from pcb_revcheck.workbench.git_project import ProjectRepo,git,init_directory
from pcb_revcheck.workbench.release import release


def export_test_files(index, uid, outputs, logs, cli, scripts):
    with ZipFile(outputs['Gerber'],'w') as z:
        z.writestr('Gerber_TopLayer.GTL','%FSLAX45Y45*%\nM02*\n')
        z.writestr('Gerber_BoardOutlineLayer.GKO','%FSLAX45Y45*%\nM02*\n')
        z.writestr('Drill_PTH_Through.DRL','M48\nM30\n')
    outputs['BOM'].write_text('Ref,Part\nU1,TEST\n',encoding='utf-8')
    outputs['Pick_Place'].write_text('Ref\tX\tY\nU1\t0\t0\n',encoding='utf-16')
    return 'test exporter'


@unittest.skipUnless(shutil.which('git'),'Git required')
class ManufacturingReleaseTests(unittest.TestCase):
    def setUp(self):
        temp=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,{'GIT_AUTHOR_NAME':'EDA Test','GIT_COMMITTER_NAME':'EDA Test',
                                                 'GIT_AUTHOR_EMAIL':'eda@test.invalid','GIT_COMMITTER_EMAIL':'eda@test.invalid'}))
        self.root=init_directory(temp/'Board')
        (self.root/'.gitignore').write_text(IGNORE,encoding='utf-8')
        native=structured_index(self.root).parent
        self.index,sheet,_,self.pcb,_=write_blank_project(native,'Board',True)
        commit=ProjectRepo(self.index).commit([self.root/'.gitignore',self.index,sheet,self.pcb],'baseline')
        self.assertEqual(commit['status'],[])
        self.out=self.root/'out'
        self.final=self.out/'release'
        self.assertEqual(locate_pcb(self.root),(self.pcb,self.index))

    def pack(self,exporter=export_test_files):
        return release(ProjectRepo(self.root),cli=None,scripts=None,exporter=exporter)

    def test_two_versions_get_new_names_and_remove_stale_artifacts(self):
        a=self.pack()
        old=self.final/'obsolete'/'nested'
        old.mkdir(parents=True)
        (old/'old-report').write_text('old',encoding='utf-8')
        other=self.out/'board-preview.svg'
        other.write_text('keep',encoding='utf-8')
        spec=self.root/'requirements.txt'
        spec.write_text('revision two',encoding='utf-8')
        ProjectRepo(self.root).commit([spec],'version two')
        b=self.pack()
        self.assertNotEqual(a['git_commit'],b['git_commit'])
        self.assertEqual(other.read_text(encoding='utf-8'),'keep')
        self.assertFalse(old.exists())
        self.assertEqual(len(list(self.final.iterdir())),4)
        manifest=json.loads(Path(b['manifest']).read_text(encoding='utf-8'))
        self.assertEqual(manifest['git_commit'],b['git_commit'])
        for path in self.final.iterdir():
            self.assertIn(b['git_commit'],path.name)
            self.assertNotIn(a['git_commit'],path.name)
        for entry in manifest['artifacts'].values():
            self.assertEqual(entry['git_commit'],b['git_commit'])
            self.assertEqual(entry['sha256'],sha256((self.final/entry['file']).read_bytes()).hexdigest())
        self.assertIn('Drill_PTH_Through.DRL',manifest['artifacts']['Gerber']['members'])
        self.assertEqual(ProjectRepo(self.root).report()['status'],[])

    def test_failure_invalidates_old_package_and_does_not_publish_partial_release(self):
        self.pack()
        def bad(*args):
            _,_,outputs,_,_,_=args
            outputs['BOM'].write_text('only a partial file',encoding='utf-8')
            raise InputError('export failed')
        with self.assertRaisesRegex(InputError,'export failed'):
            self.pack(bad)
        self.assertFalse(self.final.exists())
        self.assertFalse((self.out/'.release-work/package').exists())
        self.assertFalse((self.out/'.release-lock').exists())
        self.assertTrue(self.pack()['ok'])

    def test_dirty_source_is_not_tagged_or_cleaned(self):
        a=self.pack()
        self.index.write_bytes(self.index.read_bytes()+b'\n')
        with self.assertRaisesRegex(InputError,'干净的主分支'):
            self.pack()
        self.assertTrue(Path(a['manifest']).is_file())

    def test_commit_during_export_prevents_publication(self):
        def moved(*args):
            result=export_test_files(*args)
            file=self.root/'new-spec.md'
            file.write_text('changes during generation',encoding='utf-8')
            ProjectRepo(self.root).commit([file],'concurrent change')
            return result
        with self.assertRaisesRegex(InputError,'操作期间变化'):
            self.pack(moved)
        self.assertFalse(self.final.exists())

    def test_release_named_file_is_not_removed(self):
        self.out.mkdir()
        self.final.write_text('not a package directory',encoding='utf-8')
        with self.assertRaisesRegex(InputError,'必须是目录'):
            self.pack()
        self.assertEqual(self.final.read_text(encoding='utf-8'),'not a package directory')


if __name__=='__main__':
    unittest.main()
