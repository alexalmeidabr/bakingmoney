import tempfile
import unittest
from pathlib import Path

from review_runs import ReviewRunStore, RunConflict


FILE = dict(path='evidence.md', sha256='c' * 64, bytes=20)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 1000
        self.store = ReviewRunStore(Path(self.tmp.name) / 'ops.db', clock=lambda: self.now)
        self.run = self.store.create('MU', 100, {'method': 'a' * 64}, run_id='graph')

    def event(self, **body):
        self.run = self.store.update('graph', dict(expected_revision=self.run['revision'], **body))
        return self.run

    def activity(self, id, **fields):
        return self.event(action='activity', activity=dict(id=id, **fields))

    def save_version(self, version):
        from review_runs import STAGES
        for stage in STAGES:
            if stage == 'readback':
                break
            if self.run['stages'][stage]['status'] == 'completed':
                continue
            self.event(action='start', stage=stage, agent_id='original-' + stage, input_hash='b' * 64)
            lease = self.run['stages'][stage]['lease_id']
            extra = dict(saved_version_id=version, submission_hash='d' * 64) if stage == 'save' else {}
            self.event(action='complete', stage=stage, lease_id=lease, artifacts=[FILE], **extra)

    def test_activity_handoff_preserves_identity_receipts_and_replay(self):
        self.activity('author', label='Economic challenge', kind='agent', stage='scenario_validation',
                      agent_id='/root/challenge', input_hash='b' * 64, status='running')
        self.now += 20
        self.activity('author', status='completed', artifacts=[FILE], message='Reviewed models')
        body = dict(action='activity', expected_revision=self.run['revision'], event_id='consumer-start',
                    activity=dict(id='lead-decision', label='Resolve findings', kind='coordinator',
                                  agent_id='/root', status='running', input_hash='d' * 64,
                                  inputs=[dict(node_id='author', artifacts=[FILE])]))
        self.run = self.store.update('graph', body)
        self.assertEqual(self.store.update('graph', body)['revision'], self.run['revision'])
        graph = self.run['workflow']
        node = next(n for n in graph['nodes'] if n['id'] == 'author')
        self.assertEqual((node['agent_id'], node['elapsed_seconds']), ('/root/challenge', 20))
        self.assertIn(dict(source='author', target='lead-decision', kind='handoff', artifacts=[FILE]), graph['edges'])
        with self.assertRaises((ValueError, RunConflict)):
            self.activity('author', status='completed', agent_id='someone-else')
        with self.assertRaises((ValueError, RunConflict)):
            self.activity('author', status='completed', artifacts=[dict(FILE, sha256='e' * 64)])
        with self.assertRaises((ValueError, RunConflict)):
            self.activity('bad-consumer', label='Reader', kind='agent', agent_id='reader', input_hash='f' * 64,
                          status='running', inputs=[dict(node_id='author', artifacts=[dict(FILE, bytes=19)])])

    def test_missing_sources_cycles_and_unsafe_paths_are_rejected(self):
        for extra in [dict(inputs=[dict(node_id='missing', artifacts=[FILE])]),
                      dict(inputs=[dict(node_id='x', artifacts=[FILE])]),
                      dict(artifacts=[dict(FILE, path='../secret')])]:
            with self.subTest(extra=extra), self.assertRaises((ValueError, RunConflict)):
                self.activity('x', label='Agent', kind='agent', agent_id='worker', input_hash='a' * 64,
                              status='running', **extra)
        self.assertEqual(self.store.get('graph').get('activities', {}), {})

    def test_retry_retains_old_attempt_and_does_not_transfer_old_artifacts(self):
        self.event(stage='evidence_assembler', action='start', agent_id='first', input_hash='b' * 64)
        lease = self.run['stages']['evidence_assembler']['lease_id']
        self.event(stage='evidence_assembler', action='fail', lease_id=lease, message='Connection lost')
        self.event(stage='evidence_assembler', action='retry', reason='Resume verified work')
        self.event(stage='evidence_assembler', action='start', agent_id='second', input_hash='b' * 64)
        graph = self.run['workflow']
        attempts = [n for n in graph['nodes'] if n.get('stage') == 'evidence_assembler']
        self.assertEqual(len(attempts), 2)
        self.assertEqual([n['agent_id'] for n in attempts if n.get('historical')], ['first'])
        self.assertEqual([n['attempt'] for n in attempts if not n.get('historical')], [2])

    def test_invalidation_freezes_retired_stage_and_transitive_activity_without_claiming_completion(self):
        self.event(stage='evidence_assembler', action='start', agent_id='first', input_hash='b' * 64)
        source = next(n['id'] for n in self.run['workflow']['nodes'] if n['stage']=='evidence_assembler')
        self.activity('child', label='Child', kind='agent', agent_id='child', input_hash='b'*64,
                      status='running', depends_on=[source], artifacts=[FILE])
        self.now = 1025
        self.event(stage='evidence_assembler', action='invalidate', reason='Changed evidence', worker_stopped=True)
        self.now = 2000
        result = self.store.get('graph')
        retired = [n for n in result['workflow']['nodes'] if n.get('historical')]
        self.assertEqual(len(retired), 2)
        for node in retired:
            self.assertEqual(node['elapsed_seconds'], 25)
            self.assertEqual(node['status'], 'superseded')
            self.assertEqual(node['health'], 'superseded')
            self.assertEqual(node['recorded_status'], 'running')
        self.assertEqual(result['activities']['child']['artifacts'], [FILE])
        self.assertEqual(result['stage_history'][0]['state']['status'], 'running')
        self.assertEqual(result['stages']['evidence_assembler']['status'], 'pending')

    def test_retry_freezes_stale_running_attempt_at_retirement(self):
        self.event(stage='evidence_assembler', action='start', agent_id='first', input_hash='b'*64)
        self.now = 1310
        self.event(stage='evidence_assembler', action='retry', reason='Confirmed worker stopped', worker_stopped=True)
        self.now = 2200
        old = next(n for n in self.store.get('graph')['workflow']['nodes'] if n.get('historical'))
        self.assertEqual((old['status'], old['health'], old['elapsed_seconds']), ('superseded','superseded',310))

    def test_legacy_retirement_without_timestamp_discloses_unknown_duration(self):
        import json
        self.event(stage='evidence_assembler', action='start', agent_id='first', input_hash='b'*64)
        self.event(stage='evidence_assembler', action='invalidate', reason='Changed evidence', worker_stopped=True)
        with self.store.connect() as conn:
            raw = json.loads(conn.execute('SELECT data FROM work_review_runs').fetchone()[0])
            for history in raw['stage_history']: history.pop('retired_at', None)
            conn.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
        self.now = 2200
        old = next(n for n in self.store.get('graph')['workflow']['nodes'] if n.get('historical'))
        self.assertIsNone(old['elapsed_seconds'])
        self.assertEqual(old['health'], 'superseded')

    def test_later_invalidation_does_not_invent_retirement_time_for_legacy_activity(self):
        import json
        self.activity('legacy',label='Research',kind='agent',agent_id='worker',input_hash='b'*64,status='running')
        self.now = 1020
        self.event(action='invalidate',stage='all',input_hashes={'method':'e'*64},reason='New inputs',worker_stopped=True)
        with self.store.connect() as conn:
            raw = json.loads(conn.execute('SELECT data FROM work_review_runs').fetchone()[0])
            raw['activities']['legacy'].pop('retired_at', None)
            conn.execute('UPDATE work_review_runs SET data=?', (json.dumps(raw),))
        self.now = 1100
        self.event(action='invalidate',stage='all',input_hashes={'method':'f'*64},reason='Later inputs',worker_stopped=True)
        old = next(n for n in self.store.get('graph')['workflow']['nodes'] if n['id']=='legacy')
        self.assertIsNone(old['elapsed_seconds'])

    def test_selected_version_query_includes_producer_beyond_thirty_newer_runs(self):
        self.event(action='cancel', reason='Fixture only')
        # A saved-version binding would normally be set by the gated save transition.
        import json
        with self.store.connect() as conn:
            run = json.loads(conn.execute('SELECT data FROM work_review_runs WHERE id=?', ('graph',)).fetchone()[0])
            run['stages']['save'].update(status='completed', saved_version_id=200)
            conn.execute('UPDATE work_review_runs SET data=? WHERE id=?', (json.dumps(run), 'graph'))
        for i in range(32):
            other = self.store.create('MU', 200, {'method': 'a' * 64}, run_id=f'new-{i}')
            self.store.update(other['id'], dict(expected_revision=0, action='cancel', reason='Fixture'))
        self.assertEqual([r['id'] for r in self.store.list('MU', version_id=200)], ['graph'])
        self.assertEqual(self.store.list('MU', version_id=100), [])

    def test_completed_journal_allows_trace_only_without_reopening_safety_gates(self):
        self.event(action='cancel', reason='Fixture only')
        self.activity('archive', label='Archive acceptance', kind='system', status='running')
        self.activity('archive', status='completed', message='Archive accepted')
        self.assertEqual(self.run['status'], 'cancelled')
        self.assertEqual(self.run['stages']['save']['status'], 'pending')
        with self.assertRaises(RunConflict):
            self.event(stage='save', action='start', agent_id='/root', input_hash='b' * 64)

    def test_stage_dependencies_are_not_reported_as_confirmed_handoffs(self):
        graph = self.store.get('graph')['workflow']
        self.assertTrue(graph['edges'])
        self.assertEqual({e['kind'] for e in graph['edges']}, {'dependency'})
        self.assertTrue(graph['historical_gaps'])

    def test_activity_cannot_create_a_cycle_with_its_own_stage(self):
        self.event(stage='evidence_assembler', action='start', agent_id='first', input_hash='b' * 64)
        lease = self.run['stages']['evidence_assembler']['lease_id']
        self.event(stage='evidence_assembler', action='complete', lease_id=lease, artifacts=[FILE])
        source = next(n['id'] for n in self.run['workflow']['nodes'] if n['stage'] == 'evidence_assembler')
        with self.assertRaises((ValueError, RunConflict)):
            self.activity('loop', label='Loop', kind='agent', stage='evidence_assembler', agent_id='x',
                          input_hash='a' * 64, status='running', inputs=[dict(node_id=source, artifacts=[FILE])])

    def test_invalidation_retires_dependent_detail_even_without_a_stage_tag(self):
        self.event(stage='evidence_assembler', action='start', agent_id='first', input_hash='b' * 64)
        lease = self.run['stages']['evidence_assembler']['lease_id']
        self.event(stage='evidence_assembler', action='complete', lease_id=lease, artifacts=[FILE])
        source = next(n['id'] for n in self.run['workflow']['nodes'] if n['stage'] == 'evidence_assembler')
        self.activity('reader', label='Reader', kind='agent', agent_id='reader', input_hash='d' * 64,
                      status='completed', inputs=[dict(node_id=source, artifacts=[FILE])])
        self.event(stage='evidence_assembler', action='invalidate', reason='Changed evidence')
        node = next(n for n in self.run['workflow']['nodes'] if n['id'] == 'reader')
        self.assertTrue(node['historical'])

    def test_planned_placeholder_cannot_be_pinned_as_an_executed_dependency(self):
        source = next(n['id'] for n in self.run['workflow']['nodes'] if n['stage'] == 'save')
        with self.assertRaises((ValueError, RunConflict)):
            self.activity('future', label='Future check', kind='system', status='pending', depends_on=[source])

    def test_global_input_change_retires_standalone_activity_and_rejects_reuse(self):
        self.activity('original', label='Original research', kind='agent', agent_id='original',
                      input_hash='b' * 64, status='completed', artifacts=[FILE])
        self.event(action='invalidate', stage='all', input_hashes={'method': 'f' * 64}, reason='New methodology')
        self.assertTrue(self.run['activities']['original']['historical'])
        with self.assertRaises((ValueError, RunConflict)):
            self.activity('new', label='New reader', kind='agent', agent_id='new', input_hash='f' * 64,
                          status='running', inputs=[dict(node_id='original', artifacts=[FILE])])

    def test_active_query_filters_before_limit_and_default_list_omits_duplicate_graph(self):
        self.event(action='cancel', reason='Fixture')
        next_run = self.store.create('MU', 100, {'method': 'a' * 64}, run_id='active')
        rows = self.store.list('MU', status='active', limit=1, include_workflow=True)
        self.assertEqual([r['id'] for r in rows], ['active'])
        self.assertIn('workflow', rows[0])
        self.assertNotIn('workflow', self.store.list('MU')[0])

    def test_restore_blocks_activity_publication_and_handoffs_until_reconciled(self):
        from evaluation_backup import reconcile_operations
        self.activity('finished', label='Verified source', kind='agent', agent_id='source',
                      input_hash='b' * 64, status='completed', artifacts=[FILE])
        self.activity('worker', label='Interrupted research', kind='agent', agent_id='worker',
                      input_hash='d' * 64, status='running', artifacts=[FILE])
        reconcile_operations(self.store.db_path)
        self.run = self.store.get('graph')
        revision = self.run['revision']
        self.assertTrue(self.run['restore_reconciliation_required'])
        self.assertEqual(self.run['activities']['worker']['status'], 'blocked')
        self.assertEqual(self.run['activities']['finished']['status'], 'completed')
        self.assertEqual(self.run['activities']['worker']['artifacts'], [FILE])
        with self.assertRaises(RunConflict):
            self.activity('worker', status='completed', artifacts=[FILE])
        with self.assertRaises(RunConflict):
            self.activity('consumer', label='Read source', kind='agent', agent_id='reader', input_hash='e' * 64,
                          status='running', inputs=[dict(node_id='finished', artifacts=[FILE])])
        self.assertEqual(self.store.get('graph')['revision'], revision)
        self.event(action='reconcile_restore', reason='Verified artifacts and host-confirmed stopped workers', worker_stopped=True)
        self.activity('consumer', label='Read source', kind='agent', agent_id='reader', input_hash='e' * 64,
                      status='running', inputs=[dict(node_id='finished', artifacts=[FILE])])
        self.assertEqual(self.run['activities']['consumer']['status'], 'running')
        self.assertEqual(self.run['activities']['worker']['status'], 'blocked')

    def test_restore_preserves_exact_event_replay_without_publishing_new_progress(self):
        from evaluation_backup import reconcile_operations
        event = dict(expected_revision=0, event_id='before-restore', action='activity',
                     activity=dict(id='worker', label='Research', kind='agent', agent_id='worker',
                                   input_hash='b' * 64, status='running'))
        self.store.update('graph', event)
        reconcile_operations(self.store.db_path)
        result = self.store.update('graph', event)
        self.assertEqual(result['revision'], 1)
        self.assertTrue(result['restore_reconciliation_required'])
        self.assertEqual(result['activities']['worker']['status'], 'blocked')

    def test_invalidation_preserves_frozen_producing_view_separate_from_active_work(self):
        self.save_version(200)
        save_lease = self.run['stages']['save']['lease_id']
        scenario_lease = self.run['stages']['scenario_a']['lease_id']
        self.now += 30
        self.event(action='invalidate', stage='scenario_a', new_input_hash='e' * 64, reason='Correct scenario before readback')
        self.event(action='start', stage='scenario_a', agent_id='replacement', input_hash='e' * 64)
        rows = self.store.list('MU', version_id=200, limit=1, include_workflow=True)
        self.assertEqual([r['id'] for r in rows], ['graph'])
        view = rows[0]
        self.assertEqual(view['stages']['save']['lease_id'], save_lease)
        self.assertEqual(view['stages']['scenario_a']['lease_id'], scenario_lease)
        self.assertEqual(view['stages']['scenario_a']['status'], 'completed')
        self.assertTrue(view['version_view']['historical'])
        self.assertEqual(view['status'], 'historical')
        self.assertNotIn('replacement', [n.get('agent_id') for n in view['workflow']['nodes']])
        self.assertEqual(self.store.get('graph')['stages']['scenario_a']['agent_id'], 'replacement')
        self.assertEqual(self.store.list('MU', status='active')[0]['stages']['scenario_a']['agent_id'], 'replacement')
        self.assertNotIn('saved_version_views', view)
        self.assertNotIn('saved_version_views', self.store.get('graph'))

    def test_global_invalidation_preserves_original_pins_and_multiple_saved_versions(self):
        self.save_version(200)
        original_save = self.run['stages']['save']['lease_id']
        self.now += 10
        self.event(action='invalidate', stage='all', input_hashes={'method': 'f' * 64}, reason='Changed methodology')
        self.save_version(201)
        self.event(action='invalidate', stage='scenario_a', new_input_hash='e' * 64, reason='Another correction')
        old = self.store.list('MU', version_id=200, include_workflow=True)[0]
        newer = self.store.list('MU', version_id=201, include_workflow=True)[0]
        self.assertEqual(old['input_hashes'], {'method': 'a' * 64})
        self.assertEqual(newer['input_hashes'], {'method': 'f' * 64})
        self.assertEqual(old['stages']['save']['lease_id'], original_save)
        self.assertEqual(newer['stages']['save']['saved_version_id'], 201)
        self.assertEqual(self.store.list('MU', version_id=999), [])

    def test_preexisting_retained_save_remains_discoverable_with_disclosed_graph_gap(self):
        import json
        self.save_version(200)
        self.event(action='invalidate', stage='scenario_a', new_input_hash='e' * 64, reason='Correction')
        # Model a journal written before saved-version snapshots were introduced.
        with self.store.connect() as conn:
            raw = json.loads(conn.execute('SELECT data FROM work_review_runs WHERE id=?', ('graph',)).fetchone()[0])
            raw.pop('saved_version_views', None)
            conn.execute('UPDATE work_review_runs SET data=? WHERE id=?', (json.dumps(raw), 'graph'))
        view = self.store.list('MU', version_id=200, include_workflow=True)[0]
        self.assertEqual(view['stages']['save']['saved_version_id'], 200)
        self.assertFalse(view['version_view']['snapshot_available'])
        self.assertEqual([n['stage'] for n in view['workflow']['nodes']], ['save'])
        self.assertIsNone(view.get('execution_started_at'))
        self.assertIsNone(view.get('execution_elapsed_seconds'))


if __name__ == '__main__':
    unittest.main()
