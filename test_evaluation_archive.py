import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from evaluation_archive import EvaluationArchive, ArchiveConflict, COMPONENTS, digest
from evaluation_api import dispatch
from tools.evaluation_archive import sync
import bakingmoney_mcp_server as mcp


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = EvaluationArchive(Path(self.tmp.name) / 'Evaluations')
        self.create('run1')

    def create(self, run, base=1):
        return self.store.create('NVDA', run, base, '2026-12-13T10:00:00Z', {'methodology': 'a'*64})

    def upload(self, run='run1', path='report.md', data=b'report', role='report'):
        return self.store.upload('NVDA', run, path, digest(data), len(data), 0, base64.b64encode(data).decode(), role)

    def components(self, run='run1'):
        refs = {}
        for role in COMPONENTS:
            r = self.upload(run, role+'.md', role.encode(), role)
            refs[role] = dict(run_id=run, path=r['path'], sha256=r['sha256'])
        return refs

    def test_historical_cutoff_date_is_preserved_without_inventing_a_time(self):
        manifest = self.store.create('SHOP', 'SHOP_20261214_full_926', 926, '2026-12-14', historical=True)
        self.assertEqual(manifest['research_cutoff'], '2026-12-14')
        self.assertEqual(manifest['research_cutoff_precision'], 'date')
        self.assertEqual(manifest['status'], 'historical')
        self.assertNotIn('saved_version_id', manifest)
        self.assertEqual(self.store.get('SHOP', 'SHOP_20261214_full_926'), manifest)
        self.assertEqual(self.store.create('SHOP', 'SHOP_20261214_full_926', 926, '2026-12-14', historical=True), manifest)
        with self.assertRaises(ArchiveConflict):
            self.store.create('SHOP', 'SHOP_20261214_full_926', 926, '2026-12-14T00:00:00Z', historical=True)

    def test_date_only_does_not_relax_live_or_accept_invalid_calendar_dates(self):
        for cutoff, historical in [
            ('2026-12-14', False), ('2026-12-14', 'true'), ('2026-02-29', True),
            ('20261214', True), ('2026-12-14T00:00:00', True),
        ]:
            with self.subTest(cutoff=cutoff, historical=historical), self.assertRaises(ValueError):
                self.store.create('SHOP', 'bad-date', 926, cutoff, historical=historical)
        timestamp = '2026-12-14T17:00:12.123456+01:00'
        m = self.store.create('SHOP', 'live-timestamp', 926, timestamp)
        self.assertEqual(m['research_cutoff'], timestamp)
        self.assertNotIn('research_cutoff_precision', m)
        h = self.store.create('SHOP', 'historical-timestamp', 926, timestamp, historical=True)
        self.assertEqual(h['research_cutoff'], timestamp)
        self.assertNotIn('research_cutoff_precision', h)

    def test_create_and_chunks_are_replay_safe(self):
        self.assertEqual(self.create('run1'), self.store.get('NVDA', 'run1'))
        raw = 'Forecast € — 2031'.encode()
        args = ('NVDA', 'run1', 'evidence.md', digest(raw), len(raw))
        first = self.store.upload(*args, 0, base64.b64encode(raw[:5]).decode())
        self.assertFalse(first['complete'])
        self.store.upload(*args, 0, base64.b64encode(raw[:5]).decode())
        self.store.upload(*args, 5, base64.b64encode(raw[5:]).decode())
        self.assertEqual(self.store.read('NVDA', 'run1', 'evidence.md')[0], raw)
        self.assertTrue(self.store.upload(*args, 5, base64.b64encode(raw[5:]).decode())['complete'])

    def test_rejects_mutation_and_wrong_hash(self):
        self.upload()
        with self.assertRaises(ArchiveConflict):
            self.upload(data=b'different')
        with self.assertRaises(ValueError):
            self.store.upload('NVDA', 'run1', 'bad.md', 'a'*64, 3, 0, 'YWJj')
        with self.assertRaises(ArchiveConflict):
            self.store.create('NVDA', 'run1', 99, '2026-12-13T10:00:00Z')

    def test_path_escape_is_rejected(self):
        for name in ('../outside.md', 'C:outside.md', 'CON.md', 'x/y.md', 'x\\y.md', '.hidden', 'manifest.json'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.upload(path=name)

    def test_symlink_is_rejected(self):
        try:
            self.store.path('NVDA', 'run1', 'link.md').symlink_to(Path(self.tmp.name) / 'outside')
        except OSError as exc:
            if getattr(exc, 'winerror', None) == 1314:
                self.skipTest('Windows requires the symbolic link creation privilege')
            raise
        with self.assertRaises(ValueError):
            self.upload(path='link.md')
        with self.assertRaises(ValueError):
            self.store.verify_all()

    def test_acceptance_reuse_and_integrity(self):
        refs = self.components()
        verify = mock.Mock()
        self.store.accept('NVDA', 'run1', 2, 'b'*64, refs, verify)
        verify.assert_called_once()
        self.create('run2', 2)
        self.upload('run2')
        reused = {k: dict(v, continued_validity='New filing does not affect this component') for k,v in refs.items()}
        reused['report'] = dict(run_id='run2', path='report.md', sha256=digest(b'report'))
        self.store.accept('NVDA', 'run2', 3, 'c'*64, reused, verify)
        self.store.verify_all()
        self.assertEqual(set(self.store.index('NVDA')['accepted_versions']), {'2','3'})
        with self.assertRaises(ArchiveConflict):
            self.upload('run1', 'extra.md')
        self.store.path('NVDA','run1','core_evidence.md').write_bytes(b'changed')
        with self.assertRaises(ArchiveConflict):
            self.store.read('NVDA','run1','core_evidence.md')

    def test_unaccepted_reuse_and_duplicate_acceptance_leave_no_bad_manifest(self):
        refs = self.components()
        self.create('run2')
        with self.assertRaises(ValueError):
            self.store.accept('NVDA', 'run2', 2, 'b'*64, refs, mock.Mock())
        self.store.accept('NVDA','run1',2,'b'*64,refs,mock.Mock())
        refs2 = self.components('run2')
        with self.assertRaises(ArchiveConflict):
            self.store.accept('NVDA','run2',2,'b'*64,refs2,mock.Mock())
        self.assertEqual(self.store.get('NVDA','run2')['status'],'in_progress')
        self.assertEqual(len(self.store.index('NVDA')['accepted_versions']),1)

    def test_failed_version_validation_does_not_accept(self):
        with self.assertRaises(ValueError):
            self.store.accept('NVDA','run1',2,'b'*64,self.components(),mock.Mock(side_effect=ValueError('bad lineage')))
        self.assertEqual(self.store.index('NVDA')['accepted_versions'],{})

    def test_interrupted_partial_chunk_can_be_replayed_exactly(self):
        raw=b'abcdef'
        self.store.upload('NVDA','run1','partial.md',digest(raw),6,0,base64.b64encode(raw[:2]).decode())
        receipt=self.store.upload('NVDA','run1','partial.md',digest(raw),6,0,base64.b64encode(raw).decode())
        self.assertTrue(receipt['complete'])
        self.assertEqual(self.store.read('NVDA','run1','partial.md')[0],raw)

    def test_metadata_aliases_and_case_colliding_runs_are_rejected(self):
        for name in ('MANIFEST.JSON','Evaluation-Index.Json'):
            with self.subTest(name=name),self.assertRaises(ValueError):
                self.upload(path=name)
        with self.assertRaises(ValueError):
            self.create('evaluation-index.json')
        self.create('Run2')
        with self.assertRaises(ArchiveConflict):
            self.create('run2')

    def test_create_replay_after_save_does_not_require_old_base_to_be_latest(self):
        h=mock.Mock()
        h.headers={}
        h._read_json_body.return_value=dict(base_version_id=1,research_cutoff='2026-12-13T10:00:00Z',methodology_hashes={'methodology':'a'*64})
        base=mock.Mock(side_effect=ValueError('Base is no longer latest'))
        dispatch(h,'POST','/api/evaluations/NVDA/run1',{},self.store,base,mock.Mock(),lambda s:2)
        self.assertEqual(h._send_json.call_args.args[1],201)
        base.assert_not_called()

    def test_adapter_reads_chunks_and_reports_no_current_coverage(self):
        self.upload()
        h = mock.Mock()
        h.headers = {}
        dispatch(h, 'GET', '/api/evaluations/NVDA/run1/files/report.md', {'offset':['1'],'limit':['2']}, self.store, mock.Mock(), mock.Mock(), lambda s: 7)
        self.assertEqual(base64.b64decode(h._send_json.call_args.args[0]['content_base64']), b'ep')
        dispatch(h, 'GET', '/api/evaluations/NVDA', {}, self.store, mock.Mock(), mock.Mock(), lambda s: 7)
        self.assertIsNone(h._send_json.call_args.args[0]['current_accepted'])
        h.headers = {'Content-Length':'2000000'}
        dispatch(h, 'POST', '/api/evaluations/NVDA/run1/files', {}, self.store, mock.Mock(), mock.Mock(), lambda s: 7)
        h._read_json_body.assert_not_called()
        self.assertEqual(h._send_json.call_args.args[1],400)

    def test_mcp_archive_paths_are_allowed_without_generic_path_escape(self):
        self.assertTrue(any(p.fullmatch('/api/evaluations/NVDA/run1/files/report.md') for p in mcp.ROUTES['GET']))
        self.assertTrue(any(p.fullmatch('/api/evaluations/NVDA/run1/accept') for p in mcp.ROUTES['POST']))
        self.assertFalse(any(p.fullmatch('/api/evaluations/NVDA/../file') for p in mcp.ROUTES['GET']))
        self.assertIn('upload_evaluation_file',mcp.ENDPOINT_BY_NAME)

    def test_manifest_mapping_import_copies_without_changing_original(self):
        source = Path(self.tmp.name) / 'source'
        source.mkdir()
        (source / 'original.md').write_bytes(b'old report')
        mapping = {'evaluations':[dict(symbol='NVDA',run_id='historical',base_version_id=1,
            research_cutoff='2026-12-11T00:00:00Z',historical=True,
            files=[dict(source='original.md',path='original.md',sha256=digest(b'old report'),role='report')])]}
        def request(path, body):
            if path.endswith('/files'):
                return self.store.upload('NVDA','historical',**body)
            return self.store.create('NVDA','historical',**body)
        receipts = sync(mapping, source, request)
        self.assertEqual(sync(mapping, source, request), receipts)
        self.assertEqual((source/'original.md').read_bytes(),b'old report')
        self.assertEqual(self.store.get('NVDA','historical')['status'],'historical')
        (source/'original.md').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            sync(mapping, source, request)


if __name__ == '__main__':
    unittest.main()
