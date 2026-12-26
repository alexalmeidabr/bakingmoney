"""Replacement tests use disposable journals and no external worker/model."""
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path

from review_runs import ReviewRunStore, RunConflict
from review_replacement import replace, check_submission


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store = ReviewRunStore(Path(self.tmp.name)/'ops.db')
        self.old = self.store.create('TEST',1,{'original':'a'*64},run_id='old',save_required=False)
        r=self.store.update('old',dict(action='start',expected_revision=0,stage='evidence_assembler',agent_id='old-host',input_hash='b'*64))
        self.old=self.store.update('old',dict(action='block',expected_revision=1,stage='evidence_assembler',lease_id=r['stages']['evidence_assembler']['lease_id'],message='Lost host'))
        self.body=dict(event_id='replace-1',expected_revision=2,reason='User abandons an unrecoverable execution',
            acknowledge_unverified_workers=True,replacement=dict(run_id='new',symbol='TEST',base_version_id=2,
                input_hashes={'current':'c'*64},review_kind='full',save_required=False))

    def test_atomic_replacement_keeps_originals_and_distinct_fresh_budget(self):
        result=replace(self.store,'old',self.body)
        old,new=result['abandoned'],result['replacement']
        self.assertEqual(old['status'],'cancelled');self.assertEqual(old['review_outcome'],'abandoned')
        self.assertEqual(old['abandonment']['worker_termination'],'unverified')
        for key in ['stages','input_hashes','activities','stage_history','execution_measurements']:
            self.assertEqual(old.get(key),self.old.get(key),key)
        self.assertEqual(new['parent_run_id'],'old');self.assertEqual(new['replaces_run_id'],'old')
        self.assertEqual(new['base_version_id'],2);self.assertEqual(new['input_hashes'],{'current':'c'*64})
        self.assertFalse(new['save_required'])
        self.assertTrue(all(s['attempt']==0 and s['status']=='pending' for s in new['stages'].values()))
        self.assertEqual(self.store.list('TEST',status='active')[0]['id'],'new')
        replay=replace(self.store,'old',self.body)
        self.assertEqual(replay['abandoned'],old)
        self.assertEqual(replay['replacement']['revision'],new['revision'])
        with self.assertRaises(RunConflict):replace(self.store,'old',dict(self.body,reason='different'))

    def test_validation_failure_never_closes_original_or_creates_replacement(self):
        def invalid(_):raise ValueError('Latest Base or adopted hashes changed')
        with self.assertRaises(ValueError):replace(self.store,'old',self.body,invalid)
        self.assertEqual(self.store.get('old')['revision'],2)
        self.assertEqual(len(self.store.list('TEST')),1)
        with self.assertRaises(ValueError):replace(self.store,'old',dict(self.body,acknowledge_unverified_workers=False))
        with self.assertRaises(RunConflict):replace(self.store,'old',dict(self.body,expected_revision=1))
        self.store.create('OTHER',1,{'other':'e'*64},run_id='taken')
        b=copy.deepcopy(self.body);b['replacement']['run_id']='taken'
        with self.assertRaises(RunConflict):replace(self.store,'old',b)
        self.assertEqual(self.store.get('old')['revision'],2)

    def test_late_events_are_fenced_without_rewriting_original_leases(self):
        replace(self.store,'old',self.body)
        lease=self.old['stages']['evidence_assembler']['lease_id']
        for e in [dict(action='progress',stage='evidence_assembler',lease_id=lease,message='Late result'),
                  dict(action='activity',activity={'id':'late'}),dict(action='measurement')]:
            with self.assertRaises(RunConflict):self.store.update('old',dict(e,expected_revision=3))
        self.assertEqual(self.store.get('old')['stages'],self.old['stages'])

    def test_submission_requires_current_binding_after_abandonment(self):
        replace(self.store,'old',self.body)
        with self.store.connect() as c:
            for payload in [{}, {'work_review_run_id':'old','base_version_id':1},
                            {'work_review_run_id':'new','base_version_id':1}]:
                with self.assertRaises(RunConflict):check_submission(c,'TEST',payload)
            self.assertEqual(check_submission(c,'TEST',dict(work_review_run_id='new',base_version_id=2))['id'],'new')
            self.assertIsNone(check_submission(c,'UNRELATED',{}))

    def test_two_replacements_cannot_both_claim_one_original(self):
        barrier=threading.Barrier(2);results=[]
        def worker(n):
            body=copy.deepcopy(self.body);body['event_id']='replace-'+n;body['replacement']['run_id']='new-'+n
            barrier.wait()
            try:results.append(replace(self.store,'old',body))
            except RunConflict:results.append('conflict')
        threads=[threading.Thread(target=worker,args=(n,)) for n in ['a','b']]
        for t in threads:t.start()
        for t in threads:t.join(5);self.assertFalse(t.is_alive())
        self.assertEqual(results.count('conflict'),1)
        self.assertEqual(len(self.store.list('TEST',status='active')),1)

    def test_historical_system_observation_cannot_make_an_older_review_current(self):
        # Disposable fixture: completed historical journals need no real agents.
        first=self.store.create('OTHER',1,{'m':'a'*64},run_id='earlier')
        def finish(id):
            with self.store.connect() as c:
                raw=json.loads(c.execute('SELECT data FROM work_review_runs WHERE id=?',(id,)).fetchone()[0])
                raw['status']='completed'
                c.execute('UPDATE work_review_runs SET data=?,terminal=1 WHERE id=?',(json.dumps(raw),id))
        finish('earlier')
        old=self.store.create('OTHER',1,{'m':'a'*64},run_id='middle')
        body=copy.deepcopy(self.body);body['expected_revision']=0;body['replacement'].update(symbol='OTHER',run_id='latest')
        replace(self.store,'middle',body);finish('latest')
        self.store.update('earlier',dict(action='activity',expected_revision=0,activity=dict(id='late-system-observation',kind='system',label='Historical observation',status='completed')))
        with self.store.connect() as c:
            with self.assertRaises(RunConflict):check_submission(c,'OTHER',dict(work_review_run_id='earlier',base_version_id=1))
            self.assertEqual(check_submission(c,'OTHER',dict(work_review_run_id='latest',base_version_id=2))['id'],'latest')


if __name__=='__main__':unittest.main()
