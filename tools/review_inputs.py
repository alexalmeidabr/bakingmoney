"""Check startup compatibility or candidate readiness; never creates a review or saves."""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.review_run import HTTPStore
from work_review_preflight import check_startup


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['startup', 'candidate'])
    parser.add_argument('--api', required=True)
    parser.add_argument('--file', required=True)
    parser.add_argument('--symbol')
    args = parser.parse_args(argv)
    payload = json.loads(Path(args.file).read_text(encoding='utf-8-sig'))
    client = HTTPStore(args.api)
    if args.command == 'startup':
        result = check_startup(client.request('/api/work-review/capabilities'), payload)
    else:
        if not args.symbol or not re.fullmatch('[A-Za-z0-9._-]+', args.symbol):
            parser.error('candidate requires --symbol')
        result = client.request('/api/analysis/' + args.symbol.upper() + '/core-evidence/candidate-preflight', payload)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
