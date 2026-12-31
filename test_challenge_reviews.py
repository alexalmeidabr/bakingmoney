import tempfile
import unittest
from pathlib import Path
from review_runs import ReviewRunStore, RunConflict, STAGES
from tools.review_run import reconcile_create

FILE = dict(path='review.json',sha256='c'*64,bytes=10)

class ChallengeReviewsTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.now=1000
        self.store=ReviewRunStore(Path(self.tmp.name)/'ops.db',clock=lambda:self.now)
        self.body=dict(symbol='MU',base_version_id=999,input_hashes={'method':'a'*64},run_id='challenge',
                       review_kind='challenge',save_required=False)
        from recovery_test_support import existing_challenge
        self.run=existing_challenge(self.store, **self.body)

    def emit(self,**event):
        self.run=self.store.update(self.run['id'],dict(expected_revision=self.run['revision'],**event))
        return self.run

    def reviewers(self):
        for i in range(3):
            self.emit(action='activity',activity=dict(id='reviewer'+str(i),label='Reviewer',kind='agent',
                agent_id='/root/reviewer'+str(i),input_hash='b'*64,status='completed',artifacts=[FILE]))
        return ['reviewer0','reviewer1','reviewer2']

    def decide(self,decision):
        return self.emit(action='challenge_decision',decision=decision,reason='Evidence-backed lead disposition.',
                         reviewers=self.reviewers(),artifacts=[FILE])

    def test_no_change_is_durable_without_fake_full_stages_or_saved_version(self):
        self.decide('no_change');self.now=1500
        result=self.store.get('challenge')
        self.assertEqual((result['status'],result['review_outcome']),('completed','no_change'))
        self.assertTrue(all(s['status']=='pending' for s in result['stages'].values()))
        self.assertEqual(result['elapsed_seconds'],0)
        rows=self.store.list('MU',summary=True)
        self.assertEqual((rows[0]['id'],rows[0]['review_kind'],rows[0]['review_outcome']),('challenge','challenge','no_change'))
        self.assertNotIn('activities',rows[0]);self.assertNotIn('workflow',rows[0])
        self.assertIsNone(rows[0]['saved_version_id'])
        self.assertEqual(self.store.list('MU',version_id=999),[])

    def test_supplement_only_does_not_require_a_valuation_version(self):
        self.decide('supplement_only')
        self.assertEqual(self.run['review_outcome'],'supplement_only')
        self.assertEqual(self.run['status'],'completed')

    def test_material_findings_remain_open_until_full_readonly_validation(self):
        self.decide('re_evaluate')
        self.assertEqual(self.run['status'],'running')
        self.assertEqual(self.run['review_outcome'],'re_evaluation_required')
        with self.assertRaises(RunConflict): self.store.create('MU',999,{'method':'a'*64},run_id='duplicate')
        self.now=1100
        for stage in STAGES:
            if stage=='save':break
            self.emit(stage=stage,action='start',agent_id='worker',input_hash='d'*64)
            self.emit(stage=stage,action='complete',lease_id=self.run['stages'][stage]['lease_id'],artifacts=[FILE])
        self.assertEqual((self.run['status'],self.run['review_outcome']),('completed','awaiting_approval'))
        self.assertEqual(self.run['stages']['save']['status'],'pending')

    def test_decision_requires_three_completed_distinct_real_reviewers_and_artifacts(self):
        with self.assertRaises(ValueError):
            self.emit(action='challenge_decision',decision='no_change',reason='Unreviewed',reviewers=[],artifacts=[FILE])
        ids=self.reviewers()
        for bad in [dict(reviewers=ids[:2]),dict(reviewers=[ids[0]]*3),dict(artifacts=[])]:
            body=dict(decision='no_change',reason='Evidence-backed',reviewers=ids,artifacts=[FILE]);body.update(bad)
            with self.assertRaises(ValueError):self.emit(action='challenge_decision',**body)

    def test_linked_continuation_preserves_closed_run_and_create_identity(self):
        self.decide('no_change')
        next_body=dict(self.body,run_id='next',parent_run_id='challenge')
        from recovery_test_support import existing_challenge
        next_run=existing_challenge(self.store, **next_body)
        self.assertEqual(next_run['parent_run_id'],'challenge')
        self.assertEqual(reconcile_create(self.store,next_body)['id'],'next')
        with self.assertRaises(RunConflict):self.store.create(**dict(next_body,review_kind='full'))
        self.assertEqual(self.store.get('challenge')['status'],'completed')
        self.assertEqual(len(self.store.list('MU',summary=True)),2)

    def test_parent_must_be_an_existing_review_for_same_company(self):
        self.decide('no_change')
        with self.assertRaises(ValueError):self.store.create('OTHER',1,{'method':'a'*64},run_id='other',parent_run_id='challenge')

    def test_challenge_startup_requires_deployed_feature_not_just_new_document_bytes(self):
        from work_review_preflight import capabilities,check_startup
        deployed=capabilities()
        required={k:deployed[k] for k in ('capabilities_version','economic_review_version','policy_version',
            'candidate_preflight_version','methodology_hashes')}
        required['required_features']=['challenge_reviews_v1','company_review_history_v1']
        old=dict(deployed);old.pop('features',None)
        with self.assertRaises(ValueError):check_startup(old,required)
        self.assertEqual(check_startup(deployed,required)['status'],'compatible')

if __name__=='__main__':unittest.main()
