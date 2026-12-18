import hashlib
import tempfile
import unittest
from pathlib import Path

from company_news import NewsConflict, NewsStore


def story(revision=0, **extra):
    return dict(expected_revision=revision, title='New disclosure', summary='Incremental evidence',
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
