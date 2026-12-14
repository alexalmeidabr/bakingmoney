from contextlib import closing
import base64
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile
from unittest import mock

from evaluation_archive import EvaluationArchive, COMPONENTS, digest
from evaluation_backup import build_package, restore_package, check_sqlite, recover_pending
from review_runs import ReviewRunStore, RunConflict


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'old'
        self.dest = self.root / 'new'
        self.source.mkdir()
        self.dest.mkdir()
        self.db = self.source / 'bakingmoney.db'
        with closing(sqlite3.connect(self.db)) as c, c:
            c.executescript('''CREATE TABLE analysis_roots(id INTEGER, symbol TEXT);
                CREATE TABLE analysis_versions(id INTEGER,analysis_root_id INTEGER,agent_submission_hash TEXT,agent_submission_preview_json TEXT);
                INSERT INTO analysis_roots VALUES(1,'NVDA');''')
            c.execute('INSERT INTO analysis_versions VALUES(2,1,?,?)', ('b'*64, json.dumps({'base_version_id':1})))
        self.ops = self.source / 'bakingmoney.operations.db'
        self.runs = ReviewRunStore(self.ops)
        self.runs.create('NVDA',1,{'methodology':'a'*64},run_id='run1')
        self.runs.update('run1',dict(expected_revision=0,event_id='start',stage='evidence_assembler',action='start',agent_id='real',input_hash='c'*64))
        with closing(sqlite3.connect(self.ops)) as c, c:
            c.execute('CREATE TABLE operational_jobs(id TEXT,state TEXT,message TEXT)')
            c.execute("INSERT INTO operational_jobs VALUES('j','running','working')")
        self.archive = EvaluationArchive(self.source / 'Evaluations')
        self.archive.create('NVDA','run1',1,'2026-12-13T10:00:00Z')
        refs = {}
        for role in COMPONENTS:
            raw = role.encode()
            self.archive.upload('NVDA','run1',role+'.md',digest(raw),len(raw),0,base64.b64encode(raw).decode(),role)
            refs[role] = dict(run_id='run1',path=role+'.md',sha256=digest(raw))
        self.archive.accept('NVDA','run1',2,'b'*64,refs,lambda *a: None)
        (self.source/'.env').write_text('FAKE_TEST_KEY=fixture')

    def package(self):
        stream = BytesIO()
        build_package(stream,self.db,self.ops,self.archive.root,{'app_name':'BakingMoney'},self.source/'.env',{'tunnel_id':'tunnel_test'})
        stream.seek(0)
        return stream

    def restore(self, stream, initialize=lambda: None):
        return restore_package(stream,self.dest/'bakingmoney.db',self.dest/'bakingmoney.operations.db',
            self.dest/'Evaluations',self.dest/'backups',self.dest/'.env',self.dest/'.mcp-tunnel.json',
            True,check_sqlite,initialize,lambda raw: json.loads(raw))

    def test_roundtrip_contains_documents_index_operations_and_optional_credentials(self):
        package = self.package()
        with zipfile.ZipFile(package) as z:
            self.assertIn('Evaluations/NVDA/run1/report.md',z.namelist())
            self.assertIn('Evaluations/NVDA/evaluation-index.json',z.namelist())
            self.assertIn('bakingmoney.operations.db',z.namelist())
        package.seek(0)
        result = self.restore(package)
        self.assertTrue(result['restored_operations'])
        self.assertTrue(result['restored_evaluations'])
        self.assertTrue(result['restored_env'])
        restored = EvaluationArchive(self.dest/'Evaluations')
        restored.verify_all()
        self.assertEqual(restored.read('NVDA','run1','report.md')[0], b'report')
        runs = ReviewRunStore(self.dest/'bakingmoney.operations.db')
        run = runs.get('run1')
        self.assertTrue(run['restore_reconciliation_required'])
        with self.assertRaises(RunConflict):
            runs.update('run1',dict(expected_revision=1,action='heartbeat',stage='evidence_assembler',lease_id=run['stages']['evidence_assembler']['lease_id']))
        runs.update('run1',dict(expected_revision=1,action='reconcile_restore',reason='Files and saved versions verified; host confirms stopped workers',worker_stopped=True))
        with closing(sqlite3.connect(self.dest/'bakingmoney.operations.db')) as c, c:
            self.assertEqual(c.execute('SELECT state FROM operational_jobs').fetchone()[0],'interrupted')

    def test_checksum_corruption_fails_before_changing_existing_files(self):
        (self.dest/'bakingmoney.db').write_bytes(b'original')
        corrupt = BytesIO()
        with zipfile.ZipFile(self.package()) as z, zipfile.ZipFile(corrupt,'w') as out:
            for name in z.namelist():
                out.writestr(name,b'wrong' if name.endswith('/report.md') else z.read(name))
        corrupt.seek(0)
        with self.assertRaisesRegex(ValueError,'checksum'):
            self.restore(corrupt)
        self.assertEqual((self.dest/'bakingmoney.db').read_bytes(),b'original')

    def test_rollback_restores_both_databases_archive_env_and_identity(self):
        self.restore(self.package())
        (self.dest/'.env').write_text('local-env')
        (self.dest/'.mcp-tunnel.json').write_text('local-identity')
        archive = self.dest/'Evaluations/NVDA/run1/report.md'
        archive.write_text('local-document')
        with closing(sqlite3.connect(self.dest/'bakingmoney.db')) as c, c:
            c.execute("UPDATE analysis_roots SET symbol='LOCAL'")
        def fail():
            raise RuntimeError('injected init failure')
        with self.assertRaisesRegex(RuntimeError,'injected'):
            self.restore(self.package(),initialize=fail)
        self.assertEqual(archive.read_text(),'local-document')
        self.assertEqual((self.dest/'.env').read_text(),'local-env')
        self.assertEqual((self.dest/'.mcp-tunnel.json').read_text(),'local-identity')
        with closing(sqlite3.connect(self.dest/'bakingmoney.db')) as c, c:
            self.assertEqual(c.execute('SELECT symbol FROM analysis_roots').fetchone()[0],'LOCAL')
        self.assertFalse((self.dest/'backups/restore-pending.json').exists())

    def test_legacy_preserves_local_archive_and_explains_missing_history(self):
        (self.dest/'Evaluations').mkdir()
        (self.dest/'Evaluations/local.md').write_text('retained')
        old = BytesIO()
        with zipfile.ZipFile(old,'w') as z:
            z.write(self.db,'bakingmoney.db')
        old.seek(0)
        result = self.restore(old)
        self.assertTrue(result['warnings'])
        self.assertFalse(result['restored_evaluations'])
        self.assertEqual((self.dest/'Evaluations/local.md').read_text(),'retained')

    def test_traversal_duplicate_and_case_colliding_packages_are_rejected(self):
        for names in (['../escape'],['x','x'],['Evaluations/NVDA/r/a.md','Evaluations/NVDA/r/A.md']):
            stream = BytesIO()
            with zipfile.ZipFile(stream,'w') as z:
                for name in names:
                    z.writestr(name,'x')
            stream.seek(0)
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.restore(stream)
        self.assertFalse((self.root/'escape').exists())

    def test_backup_rejects_mismatched_analysis_and_modified_accepted_artifact(self):
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE analysis_versions SET agent_submission_hash='wrong'")
        with self.assertRaisesRegex(ValueError,'lineage'):
            self.package()
        self.archive.path('NVDA','run1','report.md').write_bytes(b'bad')
        with self.assertRaises(ValueError):
            self.package()

    def test_legacy_journal_failure_does_not_replace_main_database(self):
        self.restore(self.package())
        with closing(sqlite3.connect(self.dest/'bakingmoney.db')) as c, c:
            c.execute("UPDATE analysis_roots SET symbol='LOCAL'")
        (self.dest/'bakingmoney.operations.db').write_bytes(b'corrupt local journal')
        old = BytesIO()
        with zipfile.ZipFile(old,'w') as z:
            z.write(self.db,'bakingmoney.db')
        old.seek(0)
        with self.assertRaises((ValueError, sqlite3.DatabaseError)):
            self.restore(old)
        with closing(sqlite3.connect(self.dest/'bakingmoney.db')) as c, c:
            self.assertEqual(c.execute('SELECT symbol FROM analysis_roots').fetchone()[0],'LOCAL')

    def test_partial_uploads_are_excluded(self):
        self.archive.create('NVDA','pending',2,'2026-12-13T10:00:00Z')
        self.archive.upload('NVDA','pending','large.zip',digest(b'ab'),2,0,'YQ==','audit')
        with zipfile.ZipFile(self.package()) as z:
            self.assertFalse(any('.uploads' in name for name in z.namelist()))
            self.assertIn('Evaluations/NVDA/pending/manifest.json',z.namelist())


if __name__ == '__main__':
    unittest.main()
