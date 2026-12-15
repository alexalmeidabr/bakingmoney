from contextlib import closing
"""Real loopback HTTP roundtrip against disposable application databases only."""
import base64
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import zipfile

import web_server as web
from evaluation_archive import COMPONENTS, digest


class ArchiveHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.patches = [mock.patch.object(web, name, value) for name,value in {
            'DB_PATH':self.root/'bakingmoney.db', 'BACKUP_DIR':self.root/'backups',
            'ENV_PATH':self.root/'.env','MCP_TUNNEL_METADATA_PATH':self.root/'.mcp-tunnel.json',
            'LEGACY_TUNNEL_CONFIG_PATH':self.root/'missing.yaml'}.items()]
        for p in self.patches:
            p.start()
        web.init_db()
        c=web.get_db_connection()
        c.execute("INSERT INTO analysis_roots(id,symbol,created_at,updated_at) VALUES(1,'NVDA','test','test')")
        c.execute("INSERT INTO analysis_versions(id,analysis_root_id,version_number,symbol,expected_price,created_at) VALUES(1,1,1,'NVDA',100,'test')")
        c.commit()
        c.close()
        self.server = web.HTTPServer(('127.0.0.1',0),web.BakingMoneyHandler)
        self.thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        for manager in list(web._job_managers.values()):
            manager.close()
        web._job_managers.clear()
        for p in reversed(self.patches):
            p.stop()

    def request(self,path,body=None,raw=False):
        req=Request(self.url+path,data=json.dumps(body).encode() if body is not None else None,
                    headers={'Content-Type':'application/json'})
        try:
            with urlopen(req,timeout=5) as r:
                return r.status,r.read() if raw else json.load(r)
        except HTTPError as e:
            return e.code,json.load(e)

    def test_date_only_historical_import_stays_historical_through_backup_restore(self):
        # The test server, databases, archive and backup directories are disposable.
        c = web.get_db_connection()
        try:
            c.execute("INSERT INTO analysis_versions(id,analysis_root_id,version_number,symbol,expected_price,created_at) VALUES(2,1,2,'NVDA',120,'test')")
            c.commit()
        finally:
            c.close()
        route = '/api/evaluations/NVDA/date-only-history'
        self.assertEqual(self.request('/api/evaluations/NVDA/live', dict(base_version_id=2, research_cutoff='2026-12-08'))[0], 400)
        request = dict(base_version_id=1, research_cutoff='2026-12-08', historical=True)
        code, result = self.request(route, request)
        self.assertEqual(code, 201)
        manifest = result['evaluation']
        self.assertEqual((manifest['status'], manifest['research_cutoff'], manifest['research_cutoff_precision']),
                         ('historical', '2026-12-08', 'date'))
        data = b'Preserved historical report bytes.'
        status, receipt = self.request(route + '/files', dict(path='report.md', sha256=digest(data),
            total_bytes=len(data), offset=0, content_base64=base64.b64encode(data).decode(), role='report'))
        self.assertEqual(status, 200)
        self.assertTrue(receipt['complete'])
        self.assertIsNone(self.request('/api/evaluations/NVDA')[1]['current_accepted'])
        status, package = self.request('/api/backup/export?include_env=0', raw=True)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(BytesIO(package)) as z:
            backed_up = json.loads(z.read('Evaluations/NVDA/date-only-history/manifest.json'))
            self.assertEqual(backed_up['research_cutoff'], '2026-12-08')
            self.assertEqual(backed_up['research_cutoff_precision'], 'date')
        req = Request(self.url + '/api/backup/import', data=package, headers={'Content-Type':'application/zip'})
        with urlopen(req, timeout=5) as response:
            self.assertTrue(json.load(response)['restored_evaluations'])
        self.assertEqual(self.request(route + '/files/report.md?download=1', raw=True), (200, data))
        status, index = self.request('/api/evaluations/NVDA')
        self.assertEqual(status, 200)
        self.assertEqual(index['latest_saved_version_id'], 2)
        self.assertIsNone(index['current_accepted'])
        self.assertNotIn('saved_version_id', index['evaluations'][0])
        self.assertEqual(index['evaluations'][0]['research_cutoff_precision'], 'date')

    def test_archive_version_binding_and_backup_restore_over_http(self):
        self.assertEqual(self.request('/api/evaluations/NVDA/run1',dict(base_version_id=1,research_cutoff='2026-12-13T10:00:00Z'))[0],201)
        refs={}
        for role in COMPONENTS:
            data=(role+' €').encode()
            payload=dict(path=role+'.md',sha256=digest(data),total_bytes=len(data),offset=0,
                         content_base64=base64.b64encode(data).decode(),role=role)
            status,receipt=self.request('/api/evaluations/NVDA/run1/files',payload)
            self.assertEqual(status,200)
            self.assertTrue(receipt['complete'])
            refs[role]=dict(run_id='run1',path=role+'.md',sha256=digest(data))
        accepted=dict(saved_version_id=2,submission_hash='b'*64,components=refs)
        # Must fail before there is a real saved version for this company.
        self.assertEqual(self.request('/api/evaluations/NVDA/run1/accept',accepted)[0],400)
        c=web.get_db_connection()
        c.execute("""INSERT INTO analysis_versions(id,analysis_root_id,version_number,symbol,
            expected_price,created_at,agent_submission_hash,agent_submission_preview_json)
            VALUES(2,1,2,'NVDA',150,'test',?,?)""",('b'*64,json.dumps({'base_version_id':1})))
        c.commit()
        c.close()
        self.assertEqual(self.request('/api/evaluations/NVDA/run1/accept',accepted)[0],200)
        status,index=self.request('/api/evaluations/NVDA')
        self.assertEqual(index['current_accepted']['run_id'],'run1')
        status,package=self.request('/api/backup/export?include_env=0',raw=True)
        self.assertEqual(status,200)
        with zipfile.ZipFile(BytesIO(package)) as z:
            self.assertIn('Evaluations/NVDA/run1/report.md',z.namelist())
            self.assertIn('bakingmoney.operations.db',z.namelist())
        req=Request(self.url+'/api/backup/import',data=package,headers={'Content-Type':'application/zip'})
        with urlopen(req,timeout=5) as r:
            result=json.load(r)
        self.assertTrue(result['restored_evaluations'])
        status,index=self.request('/api/evaluations/NVDA')
        self.assertEqual(index['current_accepted']['run_id'],'run1')
        status,raw=self.request('/api/evaluations/NVDA/run1/files/report.md?download=1',raw=True)
        self.assertEqual(raw,'report €'.encode())
        # A newer saved analysis cannot silently inherit this accepted archive.
        c=web.get_db_connection()
        c.execute("INSERT INTO analysis_versions(id,analysis_root_id,version_number,symbol,expected_price,created_at) VALUES(3,1,3,'NVDA',200,'test')")
        c.commit()
        c.close()
        self.assertIsNone(self.request('/api/evaluations/NVDA')[1]['current_accepted'])

    def test_legacy_restore_does_not_accept_same_id_with_different_submission(self):
        import sqlite3
        self.request('/api/evaluations/NVDA/run1',dict(base_version_id=1,research_cutoff='2026-12-13T10:00:00Z'))
        refs={}
        for role in COMPONENTS:
            data=role.encode()
            self.request('/api/evaluations/NVDA/run1/files',dict(path=role+'.md',sha256=digest(data),total_bytes=len(data),offset=0,content_base64=base64.b64encode(data).decode(),role=role))
            refs[role]=dict(run_id='run1',path=role+'.md',sha256=digest(data))
        c=web.get_db_connection()
        c.execute("""INSERT INTO analysis_versions(id,analysis_root_id,version_number,symbol,expected_price,created_at,agent_submission_hash,agent_submission_preview_json)
            VALUES(2,1,2,'NVDA',150,'test',?,?)""",('b'*64,json.dumps({'base_version_id':1})))
        c.commit()
        c.close()
        self.assertEqual(self.request('/api/evaluations/NVDA/run1/accept',dict(saved_version_id=2,submission_hash='b'*64,components=refs))[0],200)
        # Overlay changes cannot inherit coverage of the original base submission.
        c=web.get_db_connection()
        c.execute("""INSERT INTO analysis_external_scenarios(analysis_version_id,title,external_weight,scenarios_json,created_at,updated_at)
            VALUES(2,'external',0.25,'[]','test','test')""")
        c.commit()
        c.close()
        index=self.request('/api/evaluations/NVDA')[1]
        self.assertIsNone(index['current_accepted'])
        self.assertEqual(index['coverage_scope'],'base_version')
        self.assertEqual(index['external_overlay_version_ids'],[2])
        # Copy a second computer's business DB using the same numeric version IDs.
        legacy=self.root/'legacy.db'
        with closing(sqlite3.connect(web.DB_PATH)) as src, closing(sqlite3.connect(legacy)) as dst:
            src.backup(dst)
        with closing(sqlite3.connect(legacy)) as c, c:
            c.execute("UPDATE analysis_versions SET agent_submission_hash=? WHERE id=2",('c'*64,))
        package=BytesIO()
        with zipfile.ZipFile(package,'w') as z:
            z.write(legacy,'bakingmoney.db')
        with urlopen(Request(self.url+'/api/backup/import',data=package.getvalue(),headers={'Content-Type':'application/zip'}),timeout=5) as r:
            self.assertTrue(json.load(r)['warnings'])
        index=self.request('/api/evaluations/NVDA')[1]
        self.assertIsNone(index['current_accepted'])
        self.assertNotIn('2',index['accepted_versions'])
        self.assertIn('2',index['unverified_accepted_versions'])
        self.assertEqual(index['evaluations'][0]['binding_status'],'unverified')

    def test_new_journal_cannot_complete_without_uploaded_artifacts(self):
        pins=dict(base_version_id=1,research_cutoff='2026-12-13T10:00:00Z')
        self.request('/api/evaluations/NVDA/run1',pins)
        self.request('/api/review-runs',dict(symbol='NVDA',base_version_id=1,run_id='run1',input_hashes={'methodology':'a'*64}))
        _,response=self.request('/api/review-runs/run1/events',dict(expected_revision=0,event_id='start',action='start',stage='evidence_assembler',agent_id='real',input_hash='b'*64))
        event=dict(expected_revision=1,event_id='complete',action='complete',stage='evidence_assembler',lease_id=response['run']['stages']['evidence_assembler']['lease_id'],artifacts=[dict(path='assembler.json',sha256=digest(b'{}'),bytes=2)])
        self.assertEqual(self.request('/api/review-runs/run1/events',event)[0],404)
        self.request('/api/evaluations/NVDA/run1/files',dict(path='assembler.json',sha256=digest(b'{}'),total_bytes=2,offset=0,content_base64='e30='))
        self.assertEqual(self.request('/api/review-runs/run1/events',event)[0],200)


if __name__ == '__main__':
    unittest.main()
