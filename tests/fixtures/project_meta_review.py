"""Render-test bridge: project the real reduced fixture in an isolated database."""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from review_runs import ReviewRunStore

name = 'meta_review_revision87_coordinator.json' if sys.argv[1:] == ['87'] else 'meta_review_revision75_presentation.json'
fixture = json.loads(Path(__file__).with_name(name).read_text(encoding='utf-8'))
raw = fixture['run']
now = fixture['provenance']['observed_at']
with tempfile.TemporaryDirectory() as folder:
    store = ReviewRunStore(Path(folder) / 'fixture.db', clock=lambda: now)
    with store.connect() as c:
        c.execute('INSERT INTO work_review_runs VALUES(?,?,?,?,?)',
                  (raw['id'], raw['symbol'], 0, raw['updated_at'], json.dumps(raw)))
        for event in fixture['events']:
            c.execute('INSERT INTO work_review_events VALUES(?,?,?,?,?)',
                      (raw['id'], event['event_id'], 'fixture-only', event['revision'], json.dumps(event)))
    print(json.dumps(store.get(raw['id'])))
