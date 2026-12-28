"""Synthetic existing-review transitions; no production journals or authors."""
import copy
import json
import sqlite3
import unittest
from unittest.mock import patch
from pathlib import Path

import test_review_continuation as continuation_tests
from economic_contract_compatibility import ACTION, FEATURE, REVALIDATE, policy_bytes, compatibility, marker, check_submission
from review_runs import RunConflict


class CompatibilityAdoptionTests(unittest.TestCase):
    def setUp(self):
        self.f=continuation_tests.ContinuationTests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.document=self.f.upload('economic-v2-policy.md',policy_bytes())

    def manifest(self, **changes):
        run=self.f.store.get('run')
        record=dict(version=FEATURE,run_id='run',base_version_id=1,input_hashes=run['input_hashes'],
            from_version='economic_review_v1',to_version='economic_review_v2',document=self.document,
            reason='Explicit synthetic noncash asset coverage; preserve all old evidence and attempts',
            revalidation_stages=list(REVALIDATE))
        record.update(changes)
        return record

    def adopt(self, **changes):
        return self.f.event(ACTION,manifest=self.f.upload('adoption-'+str(self.f.store.get('run')['revision'])+'.json',self.manifest(**changes)))

    def mutate(self, fn):
        with self.f.store.connect() as c:
            run=json.loads(c.execute('SELECT data FROM work_review_runs').fetchone()[0]);fn(run)
            c.execute('UPDATE work_review_runs SET data=?',(json.dumps(run),))

    def test_meta_style_blocked_lead_keeps_originals_budgets_pins_and_all_findings(self):
        self.f.late_fixture()
        # Handwritten lifetime snapshot, never copied from a live META journal.
        self.mutate(lambda r:[r['stages'][name].update(attempt=2,execution_attempts=2)
            for name in ('variable_evidence','variable_challenger','variable_impact')])
        before=self.f.store.get('run');after=self.adopt()
        for key in ('input_hashes','base_version_id','save_required','stages','stage_history','blockers','continuation'):
            self.assertEqual(after[key],before[key],key)
        self.assertEqual(after['stages']['variable_evidence']['attempt'],2)
        self.assertEqual(after['economic_contract']['contract_version'],'economic_review_v2')
        self.assertEqual(after['continuation']['amendments'],[])
        self.assertEqual(compatibility(after)['status'],'adoption_recorded')
        with self.assertRaises(RunConflict):self.f.event('start',stage='variables_preflight',agent_id='synthetic',input_hash='e'*64)
        # A new contract grants neither executions nor analytical acceptance.
        with self.assertRaises(RunConflict):check_submission(after,dict(work_review_run_id='run',base_version_id=1,dry_run=True,
            economic_review={'version':'economic_review_v2'},economic_contract_adoption=marker(after)),self.f.archive)

    def test_exact_cas_replay_is_idempotent_changed_replay_conflicts(self):
        pin=self.f.upload('adoption.json',self.manifest());run=self.f.store.get('run')
        event=dict(event_id='adopt-once',expected_revision=run['revision'],action=ACTION,manifest=pin)
        after=self.f.store.update('run',event);self.assertEqual(self.f.store.update('run',event)['revision'],after['revision'])
        with self.assertRaises(RunConflict):self.f.store.update('run',dict(event,expected_revision=after['revision']))
        with self.assertRaises(RunConflict):self.adopt()

    def test_changed_base_pins_contract_plan_or_policy_never_migrates(self):
        for change in (dict(base_version_id=2),dict(base_version_id=True),dict(run_id='other'),dict(input_hashes={'methodology':'b'*64}),
                       dict(to_version='economic_review_v999'),dict(from_version='other'),dict(revalidation_stages=[]),
                       dict(document=self.f.upload('not-policy.md',b'wrong policy'))):
            before=self.f.store.get('run')
            with self.subTest(change=change),self.assertRaises(ValueError):
                pin=self.f.upload('bad-'+str(len(list(self.f.root.iterdir())))+'-'+str(len(change))+'.json',self.manifest(**change))
                self.f.event(ACTION,manifest=pin)
            self.assertEqual(self.f.store.get('run')['revision'],before['revision'])

    def test_active_author_and_running_activity_hold_adoption(self):
        for stage in ('evidence_assembler','omission_auditor','evidence_verifier','evidence_preflight'):self.f.complete(stage)
        self.f.start('variable_evidence')
        with self.assertRaisesRegex(RunConflict,'active/uncertain'):self.adopt()
        self.f.event('fail',stage='variable_evidence',lease_id=self.f.store.get('run')['stages']['variable_evidence']['lease_id'],message='Synthetic terminal observation',failure_kind='analytical_validation')
        self.f.event('activity',activity=dict(id='working',label='Synthetic active work',kind='agent',stage='lead',agent_id='synthetic',input_hash='e'*64,status='running',task='Synthetic active host'))
        with self.assertRaisesRegex(RunConflict,'activities'):self.adopt()

    def test_restore_and_unresolved_host_acknowledgement_are_held(self):
        self.mutate(lambda r:r.update(restore_reconciliation_required=True))
        with self.assertRaises(RunConflict):self.adopt()
        self.mutate(lambda r:(r.pop('restore_reconciliation_required'),r.update(recovery_dispatches={'uncertain':dict(state='committed',binding={'stage':'lead'})})))
        with self.assertRaisesRegex(RunConflict,'committed host'):self.adopt()

    def test_missing_committed_save_checker_or_checker_failure_is_not_approval(self):
        self.f.store.unsaved_validator=None
        with self.assertRaisesRegex(RunConflict,'committed-save'):self.adopt()
        self.f.store.unsaved_validator=lambda r:(_ for _ in ()).throw(sqlite3.OperationalError('Synthetic database outage'))
        with self.assertRaises(sqlite3.OperationalError):self.adopt()
        self.assertNotIn('economic_contract',self.f.store.get('run'))

    def test_saved_or_abandoned_run_cannot_adopt(self):
        self.f.store.unsaved_validator=lambda r:(_ for _ in ()).throw(RunConflict('Committed Work result; reconcile'))
        with self.assertRaisesRegex(RunConflict,'Committed'):self.adopt()
        self.mutate(lambda r:r.update(abandonment={'replacement_run_id':'new'}))
        with self.assertRaisesRegex(RunConflict,'Abandoned'):self.adopt()

    def test_pre_adoption_outputs_cannot_be_relabelled_or_silent_v1_downgrade(self):
        run=self.adopt()
        body=dict(work_review_run_id='run',base_version_id=1,dry_run=True,
                  economic_review={'version':'economic_review_v1'},economic_contract_adoption=marker(run),
                  review_provenance={'reviewers':[]})
        with self.assertRaisesRegex(RunConflict,'downgrade'):check_submission(run,body,self.f.archive)
        body['economic_review']['version']='economic_review_v2'
        with self.assertRaisesRegex(RunConflict,'ordinary independent gate|scenario inputs'):check_submission(run,body,self.f.archive)
        body['dry_run']=False
        with self.assertRaisesRegex(RunConflict,'Read-only'):check_submission(run,body,self.f.archive)

    def test_registering_a_new_contract_cannot_relabel_an_old_invocation(self):
        from economic_contract_compatibility import mark_contract
        run=self.adopt()
        with self.assertRaisesRegex(RunConflict,'pre-adoption'):mark_contract(run,{'status':'blocked','agent_id':'original-author'})


if __name__=='__main__':unittest.main()
