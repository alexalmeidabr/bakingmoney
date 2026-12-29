"""Review regressions: temporary HTTP server/databases; no real workers or models."""
import copy
from contextlib import closing
import json
import unittest

import test_evaluation_archive_http as archive_fixtures
import test_review_replacement_http as replacement_fixtures
from test_agent_scenario_submission import run, variables
import web_server as web
from work_review_preflight import capabilities


class ReplacementSafeguardTests(unittest.TestCase):
    setUp = archive_fixtures.ArchiveHTTPTests.setUp
    tearDown = archive_fixtures.ArchiveHTTPTests.tearDown
    request = archive_fixtures.ArchiveHTTPTests.request
    prepare = replacement_fixtures.ReplacementHTTPTests.prepare

    def news(self, revision=0, **changes):
        return dict(expected_revision=revision, title='Original factual event', news_summary='Original factual event',
                    decision_summary='Assessment pending', status='blocked', development='developing', agents=[],
                    base_version_id=1, **changes)

    def test_explicit_replacement_id_is_required_before_any_mutation(self):
        self.prepare()
        for value in [None, '', False, 0, 'bad/path', 'x'*101, 'old']:
            with self.subTest(value=value):
                body=copy.deepcopy(self.body);body['replacement']['run_id']=value
                code,result=self.request('/api/review-runs/old/replace',body)
                self.assertEqual(code,400,result)
                old=self.request('/api/review-runs/old')[1]['run']
                self.assertEqual(old['revision'],0);self.assertNotIn('abandonment',old)
                self.assertEqual(len(self.request('/api/review-runs?symbol=NVDA')[1]['runs']),1)
        self.assertEqual(self.request('/api/review-runs/old/replace',self.body)[0],201)
        self.assertEqual(self.request('/api/review-runs/old/replace',self.body)[1]['replacement']['id'],'new')

    def test_news_cannot_drop_abandoned_lineage_and_unrelated_story_is_unchanged(self):
        self.prepare();route='/api/company-news/NVDA/stories/event'
        first=self.news(review_run_id='old',event_id='first')
        self.assertEqual(self.request(route,first)[0],200)
        unrelated='/api/company-news/NVDA/stories/whatsapp'
        self.assertEqual(self.request(unrelated,self.news(event_id='unrelated-first'))[0],200)
        self.assertEqual(self.request('/api/review-runs/old/replace',self.body)[0],201)
        unbound=self.news(1,event_id='late-unbound')
        code,res=self.request(route,unbound);self.assertEqual(code,400,res)
        self.assertEqual(self.request(route)[1]['story']['revision'],1)
        # A fresh explicit lineage is allowed and exact old replay stays read-only.
        fresh=self.news(1,review_run_id='new',event_id='fresh')
        self.assertEqual(self.request(route,fresh)[0],200)
        self.assertEqual(self.request(route,self.news(2,event_id='late-after-fresh'))[0],400)
        self.assertEqual(self.request(route,first)[1]['revision'],1)
        self.assertEqual(self.request(route)[1]['story']['revision'],2)
        self.assertEqual(self.request(unrelated,self.news(1,event_id='unrelated-followup'))[0],200)

    def test_supervised_replacement_can_update_its_news_but_cannot_save(self):
        pins = capabilities()['methodology_hashes']
        old = dict(symbol='NVDA', base_version_id=1, input_hashes=pins, run_id='old',
                   save_required=False, review_kind='full')
        self.assertEqual(self.request('/api/review-runs', dict(old, supervised=True))[0], 201)
        route = '/api/company-news/NVDA/stories/event'
        self.assertEqual(self.request(route, self.news(review_run_id='old', event_id='first'))[0], 200)
        body = dict(event_id='replace', expected_revision=0, reason='New review',
                    acknowledge_unverified_workers=True, replacement=dict(old, run_id='new'))
        self.assertEqual(self.request('/api/review-runs/old/replace', body)[0], 201)
        for changes in ({}, dict(review_run_id='old'), dict(review_run_id='new', base_version_id=2)):
            stale = dict(self.news(1, event_id='stale'), **changes)
            self.assertEqual(self.request(route, stale)[0], 400)
        fresh = self.news(1, review_run_id='new', event_id='fresh')
        code, result = self.request(route, fresh)
        self.assertEqual(code, 200, result)
        self.assertEqual(result['revision'], 2)
        payload = dict(mode='new_version', base_version_id=1, work_review_run_id='new', dry_run=False)
        self.assertEqual(self.request('/api/analysis/NVDA/agent-scenarios', payload)[0], 409)

    def test_news_fence_retains_lineage_dropped_before_abandonment(self):
        self.prepare();route='/api/company-news/NVDA/stories/event'
        self.assertEqual(self.request(route,self.news(review_run_id='old',event_id='linked'))[0],200)
        self.assertEqual(self.request(route,self.news(1,event_id='pre-adoption-unlinked'))[0],200)
        self.assertEqual(self.request('/api/review-runs/old/replace',self.body)[0],201)
        self.assertEqual(self.request(route,self.news(2,event_id='late-after-gap'))[0],400)

    def saved_work(self, mode='new_version', bound=True):
        # Build a real synthetic baseline accepted by the ordinary validator.
        with closing(web.get_db_connection()) as c:
            base=web._insert_analysis_version(c,1,'NVDA','Fixture Co',25,'Model','Summary','Prior assumptions',
                [{'scenario_name':n,'price_low':lo,'price_high':hi,'probability':p}
                 for n,lo,hi,p in [('Bear',10,20,.25),('Base',30,40,.5),('Bull',60,80,.25)]],
                web.normalize_key_variables_for_payload(variables()),'{}','test')
            c.commit()
        pins=capabilities()['methodology_hashes']
        self.assertEqual(self.request('/api/review-runs',dict(symbol='NVDA',base_version_id=base,input_hashes=pins,run_id='old'))[0],201)
        self.assertEqual(self.request('/api/evaluations/NVDA/old',dict(base_version_id=base,research_cutoff='2026-12-27T00:00:00Z',methodology_hashes=pins))[0],201)
        models=[run(i) for i in range(5)]
        for model in models:model['symbol']='NVDA'
        payload=dict(mode=mode,base_version_id=base,scenario_runs=models,dry_run=True)
        if bound:payload['work_review_run_id']='old'
        if mode=='new_version':payload['expected_latest_version_id']=base
        else:payload.update(title='Fixture external set',external_weight=.1)
        code,res=self.request('/api/analysis/NVDA/agent-scenarios',payload);self.assertEqual(code,200,res)
        payload['dry_run']=False
        code,saved=self.request('/api/analysis/NVDA/agent-scenarios',payload);self.assertEqual(code,201,saved)
        latest=saved.get('version_id',base)
        body=dict(event_id='replace-after-save',expected_revision=0,reason='Interrupted before recording the save receipt',acknowledge_unverified_workers=True,
                  replacement=dict(run_id='new',symbol='NVDA',base_version_id=latest,input_hashes=pins,review_kind='full',save_required=False))
        return base,payload,saved,body

    def test_supervised_replacement_requires_reconciliation_of_actual_save(self):
        _, _, _, body = self.saved_work()
        body['replacement']['supervised'] = True
        self.assertEqual(self.request('/api/review-runs/old/replace', body)[0], 409)
        self.assertNotIn('abandonment', self.request('/api/review-runs/old')[1]['run'])
        self.assertEqual(self.request('/api/review-runs/new')[0], 404)

    def test_committed_save_without_journal_receipt_blocks_abandonment_and_keeps_replay(self):
        base,payload,saved,body=self.saved_work()
        old=self.request('/api/review-runs/old')[1]['run'];self.assertEqual(old['stages']['save']['status'],'pending')
        code,result=self.request('/api/review-runs/old/replace',body);self.assertEqual(code,409,result)
        after=self.request('/api/review-runs/old')[1]['run']
        self.assertEqual(after['revision'],old['revision']);self.assertNotIn('abandonment',after)
        code,replay=self.request('/api/analysis/NVDA/agent-scenarios',payload)
        self.assertEqual(code,200,replay);self.assertEqual(replay['version_id'],saved['version_id'])
        self.assertEqual(self.request('/api/review-runs?symbol=NVDA')[1]['runs'][0]['id'],'old')
        # The actual saved binding must be durable in the same valuation commit.
        with closing(web.get_db_connection()) as c:
            p=json.loads(c.execute('SELECT agent_submission_preview_json FROM analysis_versions WHERE id=?',(saved['version_id'],)).fetchone()[0])
            self.assertEqual(p['work_review_run_id'],'old')
            self.assertEqual(c.execute('SELECT COUNT(*) FROM analysis_versions').fetchone()[0],3)
            submission_hash=c.execute('SELECT agent_submission_hash FROM analysis_versions WHERE id=?',(saved['version_id'],)).fetchone()[0]
        manifest=web.evaluation_archive().get('NVDA','old')
        web.verify_archive_version(manifest,saved['version_id'],submission_hash)

    def test_unbound_legacy_committed_save_also_blocks_abandonment(self):
        _,payload,saved,body=self.saved_work(bound=False)
        self.assertEqual(self.request('/api/review-runs/old/replace',body)[0],409)
        self.assertEqual(self.request('/api/analysis/NVDA/agent-scenarios',payload)[1]['version_id'],saved['version_id'])

    def test_committed_external_set_without_receipt_also_keeps_its_review(self):
        _,payload,saved,body=self.saved_work(mode='add_to_existing')
        self.assertEqual(self.request('/api/review-runs/old/replace',body)[0],409)
        code,replay=self.request('/api/analysis/NVDA/agent-scenarios',payload)
        self.assertEqual(code,200,replay)
        self.assertEqual(replay['external_scenario']['id'],saved['external_scenario']['id'])
        with closing(web.get_db_connection()) as c:
            p=json.loads(c.execute('SELECT agent_submission_preview_json FROM analysis_external_scenarios WHERE id=?',(saved['external_scenario']['id'],)).fetchone()[0])
            self.assertEqual(p['work_review_run_id'],'old')

    def test_preexisting_unbound_external_set_does_not_block_a_later_unsaved_review(self):
        base,_,_,_=self.saved_work(mode='add_to_existing',bound=False)
        # A separate later journal must not inherit an older overlay's save.
        self.assertEqual(self.request('/api/review-runs/old/events',dict(action='cancel',event_id='close-fixture',expected_revision=0,reason='Historical fixture review closed'))[0],200)
        pins=capabilities()['methodology_hashes']
        self.assertEqual(self.request('/api/review-runs',dict(symbol='NVDA',base_version_id=base,input_hashes=pins,run_id='later',save_required=False))[0],201)
        body=dict(event_id='replace-later',expected_revision=0,reason='Explicit replacement of a genuinely unsaved later review',acknowledge_unverified_workers=True,
                  replacement=dict(run_id='later-new',symbol='NVDA',base_version_id=base,input_hashes=pins,review_kind='full',save_required=False))
        code,res=self.request('/api/review-runs/later/replace',body)
        self.assertEqual(code,201,res);self.assertEqual(res['replacement']['id'],'later-new')


if __name__=='__main__':unittest.main()
