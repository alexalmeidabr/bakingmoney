import tempfile
import unittest
from pathlib import Path
from company_news import NewsStore
from news_monitor import dashboard
from test_company_news import story


COMPANIES = [dict(symbol='MU',company_name='Micron'), dict(symbol='NVDA',company_name='Nvidia'),
             dict(symbol='ADBE',company_name='Adobe')]

def observation(revision=0, **changes):
    return dict(story(revision), **changes)


class NewsMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'ops.db'
        self.store = NewsStore(self.path)

    def test_empty_store_reports_unconfirmed_coverage_without_creating_database(self):
        result = dashboard(self.store, COMPANIES)
        self.assertFalse(self.path.exists())
        self.assertEqual(result['summary']['followed_companies'], 3)
        self.assertEqual(result['summary']['successfully_scanned'], 0)
        self.assertEqual(result['summary']['stories'], 0)
        self.assertEqual(result['stories'], [])
        self.assertTrue(all(c['last_success'] is None for c in result['companies']))

    def test_linked_review_failure_is_read_live_without_rewriting_publisher_decision(self):
        from review_runs import ReviewRunStore
        runs=ReviewRunStore(self.path)
        runs.create('MU',1,{'method':'a'*64},run_id='linked',save_required=False)
        r=runs.update('linked',dict(expected_revision=0,action='start',stage='evidence_assembler',agent_id='host',input_hash='b'*64))
        runs.update('linked',dict(expected_revision=1,action='block',stage='evidence_assembler',
            lease_id=r['stages']['evidence_assembler']['lease_id'],failure_kind='infrastructure_interruption',message='Host disconnected'))
        self.store.record_story('MU','a','first',observation(review_run_id='linked',status='reviewing'))
        item=dashboard(self.store,COMPANIES)['stories'][0]
        self.assertEqual(item['status'],'reviewing')
        self.assertEqual(item['review_execution']['failures'][0]['kind'],'infrastructure_interruption')
        detail=self.store.detail('MU','a')['story']
        self.assertEqual(detail['review_execution']['run_id'],'linked')
        self.assertNotIn('output_contract',str(item))

    def test_latest_revisions_counts_and_filters_exclude_unfollowed_companies(self):
        self.store.record_story('MU','a','first',observation(title='Old title'))
        self.store.record_story('MU','a','second',observation(1,title='HBM update',status='awaiting_approval'))
        self.store.record_story('NVDA','b','first',observation(title='GPU disclosure',development='resolved'))
        self.store.record_story('DELETED','c','first',observation(title='Not followed'))
        result = dashboard(self.store, COMPANIES, symbol='MU', status='awaiting_approval',
                           development='developing', q='hbm')
        self.assertEqual(result['total'], 1)
        self.assertEqual([(s['symbol'],s['id'],s['revision']) for s in result['stories']], [('MU','a',2)])
        self.assertEqual(result['summary']['stories'], 2)
        self.assertEqual(result['summary']['awaiting_approval'], 1)
        self.assertEqual(dashboard(self.store, COMPANIES, q='Nvidia')['total'], 1)
        self.assertEqual(dashboard(self.store, COMPANIES, symbol='DELETED')['total'], 0)
        self.assertEqual(dashboard(self.store, [])['total'], 0)

    def test_failed_attempt_does_not_replace_last_success_and_companies_without_news_remain(self):
        self.store.record_scan('MU','ok',dict(checked_at='2026-12-18T08:00:00Z',status='ok'))
        self.store.record_scan('MU','failed',dict(checked_at='2026-12-18T09:00:00Z',status='failed',note='Unavailable'))
        self.store.record_scan('NVDA','partial',dict(checked_at='2026-12-18T09:00:00Z',status='partial'))
        result = dashboard(self.store, COMPANIES)
        mu = next(c for c in result['companies'] if c['symbol']=='MU')
        self.assertEqual(mu['last_attempt']['status'], 'failed')
        self.assertEqual(mu['last_success']['id'], 'ok')
        self.assertEqual(result['summary']['successfully_scanned'], 1)
        self.assertEqual(result['summary']['scan_issues'], 2)
        self.assertEqual(result['summary']['never_successfully_scanned'], 2)

    def test_compact_feed_and_deterministic_pagination(self):
        source = dict(url='https://example.org/issuer',label='Issuer',evidence='confirmed')
        for symbol in ('MU','NVDA'):
            self.store.record_story(symbol,'same','event',story(sources=[source],agents=[dict(
                id='a',label='Reviewer',stage='coverage',state='completed',
                artifacts=[dict(name='review.md',content='SECRET_ARTIFACT_BYTES')])]))
        # Force equal updated timestamps to exercise stable cross-company tie ordering.
        import json
        with self.store.connection(True) as conn:
            for symbol, overview in conn.execute('SELECT symbol,overview FROM news_story_revisions').fetchall():
                value=json.loads(overview);value['updated_at']='2026-12-18T09:00:00Z'
                conn.execute('UPDATE news_story_revisions SET overview=? WHERE symbol=?',(json.dumps(value),symbol))
        first = dashboard(self.store, COMPANIES, limit=1)
        second = dashboard(self.store, COMPANIES, limit=1,offset=1)
        self.assertEqual([first['stories'][0]['symbol'],second['stories'][0]['symbol']], ['MU','NVDA'])
        self.assertTrue(first['has_more']);self.assertFalse(second['has_more'])
        self.assertEqual(first['stories'][0]['primary_source'], source)
        self.assertNotIn('SECRET_ARTIFACT_BYTES', json.dumps(first))
        self.assertNotIn('agents', first['stories'][0])

    def test_invalid_filters_and_bounds_rejected(self):
        for args in [dict(status='other'),dict(development='other'),dict(limit=0),dict(offset=-1),dict(q='x'*201)]:
            with self.subTest(args=args), self.assertRaises((ValueError,TypeError)):
                dashboard(self.store, COMPANIES, **args)

    def test_analysis_symbols_outside_news_grammar_do_not_break_aggregate_or_filter(self):
        self.store.record_story('NVDA','a','first',observation())
        companies=[*COMPANIES,dict(symbol='BRK B',company_name='Berkshire'),dict(symbol='BRK/B')]
        result=dashboard(self.store,companies)
        self.assertEqual(result['summary']['followed_companies'],5)
        self.assertEqual(result['total'],1)
        unsupported=[c for c in result['companies'] if not c['news_supported']]
        self.assertEqual([c['symbol'] for c in unsupported],['BRK B','BRK/B'])
        self.assertTrue(all(c['last_success'] is None for c in unsupported))
        self.assertEqual(dashboard(self.store,companies,symbol='brk b')['total'],0)
