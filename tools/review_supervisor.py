"""External, bounded infrastructure scheduler tick. Does not launch Work agents."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evaluation_archive import EvaluationArchive
from review_runs import ReviewRunStore
from review_infrastructure import due_checks, approve_resolution


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True)
    parser.add_argument('--archive-root', required=True)
    parser.add_argument('--approve-resolution', help='Exact operator-verified manual resolution event JSON; local only')
    parser.add_argument('--run')
    args = parser.parse_args()
    database = Path(args.database).resolve(strict=True)
    archive = Path(args.archive_root).resolve(strict=True)
    # Refuse the financial DB or an unrelated existing SQLite file before any
    # constructor/migration can write to it. Inspect via a read-only connection.
    if not database.is_file() or not archive.is_dir():
        parser.error('Existing operations DB file and archive directory required')
    connection = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)
    try:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'work_review_runs','work_review_events'} <= tables or 'analysis_versions' in tables:
            parser.error('Selected file is not the existing Work operations database')
    finally:
        connection.close()
    store = ReviewRunStore(database, archive=EvaluationArchive(archive))
    if args.approve_resolution:
        if not args.run:
            parser.error('--approve-resolution requires --run')
        event = json.loads(Path(args.approve_resolution).read_text(encoding='utf-8'))
        approve_resolution(store, args.run, event)
        print(json.dumps(dict(approved=True, run_id=args.run, automatic_continuation=False,
            note='Submit the unchanged exact event through the journal; no host was resumed')))
        return 0
    print(json.dumps(dict(checks=due_checks(store), automatic_continuation=False,
        dependency='Supported original-conversation Work host adapter unavailable')))
    return 0


if __name__ == '__main__':
    sys.exit(main())
