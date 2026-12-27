import hashlib
import tempfile
import unittest
from pathlib import Path

from company_news import NewsConflict, NewsStore


def story(revision=0, **extra):
    return dict(expected_revision=revision, title='New disclosure', summary='Incremental evidence',
                news_summary='The issuer disclosed new business information.',
                decision_summary='The existing model already reflects this development.',
                development='developing', status='no_change', reason='Already modeled', **extra)


class NewsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = NewsStore(Path(temp.name) / 'operations.db')

    def test_scan_failure_preserves_freshness(self):
        for i, status in enumerate(('ok', 'failed'), 1):
            self.store.record_scan('MU', f'check{i}', {'checked_at': f'2026-12-18T0{i}:00:00Z', 'status': status})
        view = self.store.list('MU')
        self.assertEqual(view['last_attempt']['status'], 'failed')
        self.assertEqual(view['last_success']['checked_at'], '2026-12-18T01:00:00.000000Z')
        self.assertIsNone(self.store.list('RKLB')['last_success'])

    def test_explicit_actor_kind_is_additive_and_legacy_revisions_are_unchanged(self):
        legacy = dict(id='intake', label='Coordinator — source preparation', stage='preparation', state='completed')
        self.store.record_story('MU', 'kind', 'legacy', story(agents=[legacy]))
        current = dict(legacy, kind='coordinator')
        self.store.record_story('MU', 'kind', 'explicit', story(1, agents=[current]))
        self.assertNotIn('kind', self.store.detail('MU', 'kind', 1)['story']['agents'][0])
        self.assertEqual(self.store.detail('MU', 'kind')['story']['agents'][0]['kind'], 'coordinator')
        with self.assertRaises(ValueError):
            self.store.record_story('MU', 'kind', 'invalid', story(2, agents=[dict(legacy, kind='made_up')]))

    def test_replay_conflict_history_and_exact_artifact(self):
        text = '# Result\r\nThe prior Base covers this.\r\n'
        first = story(sources=[{'url':'https://example.org/issuer','label':'Issuer filing','evidence':'confirmed'}],
                      agents=[{'id':'one','label':'Novelty check','stage':'coverage','state':'completed',
                               'artifacts':[{'name':'review.md','content':text}]},
                              {'id':'two','label':'Decision','stage':'decision','state':'completed',
                               'inputs':[{'agent_id':'one','artifact_names':['review.md']}]}])
        self.assertEqual(self.store.record_story('MU','story','event1',first)['revision'], 1)
        self.store.record_story('MU','story','event2',story(1))
        self.assertEqual(self.store.record_story('MU','story','event1',first)['revision'], 1)
        with self.assertRaises(NewsConflict):
            self.store.record_story('MU','story','event3',story(1))
        with self.assertRaises(NewsConflict):
            self.store.record_story('MU','story','event2',story(1, next_check='Friday'))
        detail = self.store.detail('MU','story')
        self.assertEqual([x['revision'] for x in detail['history']], [2,1])
        old = self.store.detail('MU','story',1)['story']
        self.assertEqual(old['agents'][0]['artifacts'][0]['sha256'], hashlib.sha256(text.encode()).hexdigest())
        self.assertNotIn('content', old['agents'][0]['artifacts'][0])
        self.assertEqual(self.store.artifact('MU','story',1,'one','review.md')['content'], text)
        with self.assertRaises(KeyError):
            self.store.artifact('RKLB','story',1,'one','review.md')

    def test_bad_dependencies_and_unsafe_links_rejected(self):
        with self.assertRaises(ValueError):
            self.store.record_story('MU','s','e',story(sources=[{'url':'javascript:alert(1)','label':'Invalid','evidence':'reported'}]))
        agents = [{'id':x,'label':x,'stage':'impact','state':'completed','inputs':[{'agent_id':y}]} for x,y in [('a','b'),('b','a')]]
        with self.assertRaises(ValueError):
            self.store.record_story('MU','s','e',story(agents=agents))
        self.assertEqual(self.store.list('MU')['stories'], [])

    def test_artifact_name_keeps_original_bytes_across_revisions_and_omissions(self):
        def snapshot(revision, text):
            return story(revision, agents=[
                {'id':'writer','label':'Writer','stage':'coverage','state':'completed',
                 'artifacts':[{'name':'review.md','content':text}]},
                {'id':'reader','label':'Reader','stage':'decision','state':'completed',
                 'inputs':[{'agent_id':'writer','artifact_names':['review.md']}]},
            ])
        original = 'Original handoff'
        self.store.record_story('MU','s','first',snapshot(0, original))
        self.store.record_story('MU','s','other',story(1))
        with self.assertRaises(NewsConflict):
            self.store.record_story('MU','s','replacement',snapshot(2, 'Replacement handoff'))
        self.assertEqual(self.store.detail('MU','s')['story']['revision'],2)
        self.store.record_story('MU','s','restated',snapshot(2, original))
        detail = self.store.detail('MU','s')['story']['agents']
        self.assertEqual(detail[0]['artifacts'][0]['origin_revision'],1)
        pin = detail[1]['inputs'][0]['artifacts'][0]
        self.assertEqual(pin, dict(name='review.md',revision=1,sha256=hashlib.sha256(original.encode()).hexdigest()))
        self.assertEqual(self.store.artifact('MU','s',pin['revision'],'writer',pin['name'])['content'],original)

    def test_malformed_source_ports_are_rejected(self):
        for port in ('example','65536'):
            with self.subTest(port=port), self.assertRaises(ValueError):
                self.store.record_story('MU','s',f'bad-{port}',story(sources=[
                    {'url':f'https://example.org:{port}/filing','label':'Filing','evidence':'reported'}
                ]))
        self.assertEqual(self.store.list('MU')['stories'],[])

    def test_replays_precede_fresh_lineage_checks(self):
        def no_lineage(*_):
            raise ValueError('Historical reference removed')

        original = story(base_version_id=5)
        receipt = self.store.record_story('MU','s','first',original)
        self.assertEqual(self.store.record_story('MU','s','first',original,no_lineage),receipt)
        with self.assertRaises(NewsConflict):
            self.store.record_story('MU','s','first',story(base_version_id=6),no_lineage)
        with self.assertRaisesRegex(ValueError,'Historical reference removed'):
            self.store.record_story('MU','s','new',story(1,base_version_id=6),no_lineage)

        scan = dict(checked_at='2026-12-18T08:00:00Z',status='ok')
        receipt = self.store.record_scan('MU','scan',scan)
        self.assertEqual(self.store.record_scan('MU','scan',scan,no_lineage),receipt)
        with self.assertRaises(NewsConflict):
            self.store.record_scan('MU','scan',dict(scan,status='failed'),no_lineage)
        with self.assertRaisesRegex(ValueError,'Historical reference removed'):
            self.store.record_scan('MU','other',scan,no_lineage)

