"""Editorial display and future publisher contract regressions; no live data."""
import copy
import unittest

from company_news import packed, digest, validate_story
from news_monitor import dashboard
from news_presentation import CORRECTIONS, present
import test_company_news as fixtures
from test_company_news import story


class NewsPresentationTests(unittest.TestCase):
    setUp = fixtures.NewsTests.setUp

    def test_future_revisions_require_both_concise_reader_fields(self):
        for field, limit in [('news_summary', 600), ('decision_summary', 500)]:
            for value in (None, '', '  ', 'x' * (limit + 1), 'é' * (limit // 2 + 1)):
                body = story()
                if value is None:
                    del body[field]
                else:
                    body[field] = value
                with self.subTest(field=field, value_length=len(value or '')), self.assertRaisesRegex(ValueError, field):
                    self.store.record_story('MU', 'event', 'bad', body)
        self.assertEqual(self.store.list('MU')['stories'], [])
        self.assertEqual(validate_story(story(execution_log='x' * 12000))['execution_log'], 'x' * 12000)
        with self.assertRaises(ValueError):
            validate_story(story(execution_log='x' * 12001))

    def test_new_fields_round_trip_search_replay_and_snapshot_replacement(self):
        body = dict(story(execution_log='HTTP400 archive pins differ'),
                    status='blocked', news_summary='The issuer completed the acquisition.',
                    decision_summary='Review blocked by an error linking recovery records.')
        receipt = self.store.record_story('MU', 'acquisition', 'first', body)
        self.assertEqual(receipt['news_summary'], body['news_summary'])
        for item in [self.store.list('MU')['stories'][0], self.store.detail('MU', 'acquisition')['story'],
                     dashboard(self.store, [{'symbol':'MU'}], q='linking recovery')['stories'][0]]:
            self.assertEqual(item['decision_summary'], body['decision_summary'])
            self.assertEqual(item['news_summary'], body['news_summary'])
        self.assertEqual(dashboard(self.store, [{'symbol':'MU'}], q='HTTP400')['total'], 0)
        self.assertEqual(self.store.record_story('MU', 'acquisition', 'first', body), receipt)
        replacement = dict(body, expected_revision=1, status='reviewing', decision_summary='Review resumed; financial assessment is pending.')
        self.store.record_story('MU', 'acquisition', 'next', replacement)
        self.assertEqual(self.store.detail('MU', 'acquisition')['story']['news_summary'], body['news_summary'])
        self.assertEqual(self.store.detail('MU', 'acquisition', 1)['story']['decision_summary'], body['decision_summary'])

    def test_all_14_legacy_corrections_match_only_exact_original_snapshot(self):
        self.assertEqual(len(CORRECTIONS), 14)
        companies=[]
        for key, correction in CORRECTIONS.items():
            symbol, sid = key.split('/')
            original = {**correction['match'], 'id':sid, 'updated_at':'2026-12-25T00:00:00Z',
                        'first_seen_at':'2026-12-23T00:00:00Z', 'material_at':'2026-12-22T00:00:00Z'}
            data = {**original, 'reason':'Original technical reason', 'agents':[], 'sources':[]}
            # Seed historical wire format directly; new publications cannot omit reader fields.
            with self.store.connection(True) as conn:
                conn.execute('INSERT INTO news_story_revisions VALUES(?,?,?,?,?,?,?,?)',
                             (symbol,sid,original['revision'],'original',digest(data),original['updated_at'],packed(original),packed(data)))
            companies.append({'symbol':symbol})
            before = copy.deepcopy(original)
            corrected = present(symbol,original)
            self.assertEqual(original,before)
            self.assertEqual(corrected['news_summary'],correction['news_summary'])
            self.assertEqual(corrected['decision_summary'],correction['decision_summary'])
            publisher=dict(original,news_summary='New publisher event.',decision_summary='New publisher decision.')
            self.assertEqual(present(symbol,publisher)['decision_summary'],'New publisher decision.')
            self.assertEqual(self.store.detail(symbol,sid)['story']['summary'],original['summary'])
            self.assertEqual(self.store.detail(symbol,sid)['history'][0],original)
            for field in ('revision','title','summary','status','development'):
                changed=dict(original, **{field:original[field]+1 if field=='revision' else 'changed'})
                self.assertNotEqual(present(symbol,changed)['decision_summary'], correction['decision_summary'])
            for field in ('news_summary','decision_summary'):
                self.assertLessEqual(len(correction[field].encode()), 600 if field=='news_summary' else 500)
        output = dashboard(self.store,companies,q='common shareholders')
        self.assertEqual(output['total'],1)
        self.assertEqual(output['stories'][0]['symbol'],'INTC')
        for company in companies:
            for item in self.store.list(company['symbol'])['stories']:
                self.assertEqual(item['news_summary'], CORRECTIONS[company['symbol']+'/'+item['id']]['news_summary'])
        with self.store.connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM news_story_revisions').fetchone()[0],14)

    def test_legacy_replay_stays_idempotent_even_without_new_required_fields(self):
        old = story()
        del old['news_summary'], old['decision_summary']
        overview = {**old, 'id':'old', 'revision':1}
        with self.store.connection(True) as conn:
            conn.execute('INSERT INTO news_story_revisions VALUES(?,?,?,?,?,?,?,?)',
                         ('MU','old',1,'historical',digest(old),'date',packed(overview),packed(dict(old,agents=[],sources=[]))))
        self.assertEqual(self.store.record_story('MU','old','historical',old),overview)
        with self.assertRaisesRegex(ValueError,'news_summary'):
            self.store.record_story('MU','old','new',dict(old,expected_revision=1))
        fallback=self.store.detail('MU','old')['story']
        self.assertEqual(fallback['news_summary'],old['title'])
        self.assertIn('has not been recorded',fallback['decision_summary'])


if __name__ == '__main__':
    unittest.main()
