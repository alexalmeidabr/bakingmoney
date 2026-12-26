"""Reader-facing text, including exact-snapshot corrections for legacy stories.

Corrections are presentation only: never rewrite publisher revisions, decisions,
timestamps, pins or artifact bytes. A later/different snapshot cannot inherit one.
"""
import json
from pathlib import Path

CORRECTIONS = json.loads((Path(__file__).with_name('news_summary_corrections.json')).read_text(encoding='utf-8'))
MATCH_FIELDS = ('revision', 'title', 'summary', 'status', 'development')


def reader_fields(symbol, story):
    if story.get('news_summary') and story.get('decision_summary'):
        return {key: story[key] for key in ('news_summary', 'decision_summary')}
    correction = CORRECTIONS.get(symbol.upper() + '/' + story['id'])
    if correction and all(story.get(key) == correction['match'][key] for key in MATCH_FIELDS):
        return {key: correction[key] for key in ('news_summary', 'decision_summary')}
    # Never promote old execution prose to the news or invent a decision reason.
    return dict(news_summary=story.get('title', 'News summary not recorded.'),
                decision_summary='A short decision explanation has not been recorded. See the execution log.')


def present(symbol, story):
    return {**story, **reader_fields(symbol, story)}


def search_text(symbol, story_id, overview):
    story = present(symbol, {**json.loads(overview), 'id': story_id})
    return ' '.join(story.get(key, '') for key in ('title', 'news_summary', 'decision_summary'))
