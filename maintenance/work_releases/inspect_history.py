"""Offline inspection of pre-supervisor, read-only preparation records. No execution path."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import uuid

from evaluation_archive import EvaluationArchive, upload_name
from review_preparation import _InputFiles, _json, _path, _pin, _validate_dispatch
from review_proposal import fingerprint
from review_recovery import same_binding
from review_release_history import _inspect
from review_releases import POLICIES, SUPPORT, check_contract, length, matching_releases, methods
from review_workflow import receipt
from .archived_inputs import ArchivedInputs, MAX_MEMBERS


MAX_INPUT_BYTES = 128 * 1024 * 1024
PREFLIGHT = 'work-review-preflight.md'
REQUIRED = {'challenge_reviews_v1', 'company_review_history_v1',
            'review_preparation_v1', 'review_measurements_v1'}
INVALID = (KeyError, ValueError, TypeError, OSError, AttributeError, RecursionError, OverflowError)


def _event_identity(rows, bundle):
    """Check original request fingerprints, including server-assigned event IDs."""
    found = bundle is None
    for index, (rev, event_id, digest, raw) in enumerate(rows, 1):
        event = _json(raw.encode())
        if (rev != index or type(event.pop('at')) not in (int, float)
                or type(event['revision']) is not int or event.pop('revision') != rev
                or type(event['expected_revision']) is not int or event['expected_revision'] != rev - 1
                or not isinstance(event_id, str) or not event_id or event['event_id'] != event_id):
            raise ValueError('Inconsistent event identity')
        if fingerprint(event) != digest:
            # The writer fingerprints the request before adding its own UUID.
            if str(uuid.UUID(event_id, version=4)) != event_id:
                raise ValueError('Conflicting event fingerprint')
            event.pop('event_id')
            if fingerprint(event) != digest:
                raise ValueError('Conflicting original request')
        if bundle is not None and event['action'] in ('activity', 'complete'):
            body = event['activity'] if event['action'] == 'activity' else event
            for pin in body.get('artifacts', []):
                if pin['path'] == bundle['path']:
                    if not same_binding(pin, bundle):
                        raise ValueError('Checkpoint differs from its original event')
                    found = True
    if not found:
        raise ValueError('Missing checkpoint event')
    return fingerprint(rows)


def _journal(db, run_id, revision, bundle):
    # Take the run and its history from one short snapshot. Release the
    # read lock before parsing events or reading any archive files.
    with db:
        db.execute('BEGIN')
        row = db.execute('SELECT symbol,data FROM work_review_runs WHERE id=?', (run_id,)).fetchone()
        events = db.execute('SELECT revision,event_id,digest,data FROM work_review_events '
                            'WHERE run_id=? ORDER BY revision', (run_id,)).fetchall()
    if not row:
        raise ValueError('Missing historical journal')
    run = _json(row[1].encode())
    if (run['id'] != run_id or run['symbol'] != row[0] or type(revision) is not int
            or type(run['revision']) is not int or run['revision'] != revision
            or run['save_required'] is not False or type(run['base_version_id']) is not int
            or any(k in run for k in ('supervisor_version', 'supporting_hashes', 'targeted', 'fresh'))):
        raise ValueError('Require the exact read-only predecessor journal and revision')
    if len(events) != revision:
        raise ValueError('Missing or extra journal events')
    return run, _event_identity(events, bundle)


def _originals(db, run, source):
    # Within the release check, redirect only the ten methods. Adopted policy
    # documents, manifests and journal events still use the operational reader.
    result = _inspect(db, source, run, None, 184, read_method=source.resolve)
    # The archived guide predates the declaration added in #121. Require the
    # precise earlier trio and the actual declaration in each preparation.
    guides = next(files for _, variant, files in matching_releases({}, first=117, last=117)
                  if variant == 'git')
    pins = methods(run)
    for name in SUPPORT:
        digest = guides[name]
        source.resolve(dict(path=name, sha256=digest, bytes=length(digest)))
        pins[name] = digest
    if source.members and not pins.keys() <= source.zipped.keys():
        raise ValueError('Do not assemble a document set from partial checkpoints')
    return dict(cutoff=result['cutoff'], method_and_policy_releases=result['releases'],
                document_hashes=pins, unverified_context_pins=sorted(run['input_hashes'].keys() - methods(run).keys()))


def _flat(pin, methods_by_path):
    """Only the recorded, complete adopted_sources method layout may be flattened."""
    name = pin['path']
    if name in methods_by_path and name.startswith('adopted_sources/'):
        if not same_binding(pin, methods_by_path[name]):
            raise ValueError('Conflicting method reference')
        return receipt(dict(pin, path=name.removeprefix('adopted_sources/')))
    return receipt(pin)


class _VerifiedFiles(_InputFiles):
    """Run the same validation against checked bytes in an empty path namespace."""
    def __init__(self, root, inputs):
        super().__init__(root)
        self.inputs = inputs

    def read(self, pin):
        raw = self.inputs[pin['path']]
        path = _path(self.root, pin['path'])
        if not same_binding(_pin(pin['path'], raw), pin):
            raise ValueError('Conflicting dispatch input')
        self.items[path] = (pin, raw)
        return raw


def _check_discovery(deployed, required, pins, originals):
    if (not REQUIRED <= set(required) or deployed['methodology_hashes'] != pins
            or any(k in deployed for k in ('work_release', 'work_supervisor', 'fresh_review', 'targeted_review'))):
        raise ValueError('Conflicting historical capability observation')
    # A previous observation may predate an adoption. Any policies it does
    # declare must still be compatible with the journal as a single set.
    observed = dict(pins)
    for key, (path, _) in POLICIES.items():
        if key in deployed:
            observed[path] = deployed[key]['policy_sha256']
    matches = matching_releases(observed, first=124, last=184)
    if not any((pr, variant) in originals['method_and_policy_releases'] for pr, variant, _ in matches):
        raise ValueError('Inconsistent policy observations')


def _report(source, name, originals, root):
    report_pin = source.registered(name)
    saved = _json(source.resolve(report_pin))
    plan = saved['plan']
    pins = methods(source.run)
    if (plan['run_id'] != source.run['id'] or saved['version'] != 'review_dispatch_v1'
            or saved['methodology_hashes'] != pins):
        raise ValueError('Report belongs to another review or method set')
    by_path = {p['path']: p for p in plan['methodology']}
    if set(by_path) not in (set(pins), {'adopted_sources/' + n for n in pins}):
        raise ValueError('Unrecognized historical method layout')
    if set(by_path) != set(pins) and source.zipped:
        raise ValueError('Cannot combine directory aliases with a checkpoint')
    if not isinstance(saved['files'], list) or len(saved['files']) > MAX_MEMBERS:
        raise ValueError('Unsupported preparation size')
    flat_pins = [_flat(p, by_path) for p in saved['files']]
    if sum(p['bytes'] for p in flat_pins) > MAX_INPUT_BYTES:
        raise ValueError('Unsupported preparation size')
    unresolved, inputs, paths = [], {}, {name.casefold()}
    for pin, flat in zip(saved['files'], flat_pins):
        key = flat['path'].casefold()
        if key in paths:
            raise ValueError('Conflicting report or input names')
        paths.add(key)
        try:
            inputs[pin['path']] = source.resolve(flat)
        except (ValueError, KeyError, OSError):
            unresolved.append(pin)
    item = dict(report=report_pin, status='hold', inputs_matched=False, unresolved=unresolved)
    plan_file = receipt(saved['plan_file'])
    if plan_file['path'].casefold() in paths:
        raise ValueError('Conflicting plan filename')
    paths.add(plan_file['path'].casefold())
    try:
        recorded_plan = source.resolve(plan_file)
    except (ValueError, KeyError, OSError):
        unresolved.append(plan_file)
    else:
        if not same_binding(_json(recorded_plan), plan):
            raise ValueError('Original plan differs from report')
    if len(inputs) != len(saved['files']):
        return item
    deployed = _json(inputs[plan['capabilities']['path']])
    required = _json(inputs[plan['requirements']['path']])['required_features']
    _check_discovery(deployed, required, pins, originals)

    def verify_contract(path, raw, observation):
        if path in SUPPORT and _pin(path, raw)['sha256'] != originals['document_hashes'][path]:
            raise ValueError('Conflicting archived contract')
        if path != PREFLIGHT:
            check_contract(path, raw, observation)

    if any(output['path'].casefold() in paths for output in plan['outputs']):
        raise ValueError('Aliased historical output')
    expected = _validate_dispatch(root, plan, _VerifiedFiles(root, inputs), verify_contract, historical=True)
    if not same_binding(expected, {k: v for k, v in saved.items() if k != 'plan_file'}):
        raise ValueError('Dispatch receipt differs from original preparation')
    item.update(inputs_matched=True, plan_file=plan_file, startup_receipt=expected['startup_receipt'],
                required_features=required, method_layout='flat' if set(by_path) == set(pins) else 'adopted_sources')
    if not unresolved:
        item['status'] = 'matched'
    return item


def inspect_history(journal, archive_root, run_id, revision, reports=(), *, bundle=None):
    """Verify only the selected evidence. No inference about unselected files or agent activity."""
    archive = EvaluationArchive(archive_root)
    uri = Path(journal).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db, tempfile.TemporaryDirectory() as root:
        db.execute('PRAGMA query_only=ON')
        # Do not keep a SQLite read transaction open across archive I/O.
        run, events = _journal(db, run_id, revision, bundle)
        source = ArchivedInputs(archive, run, bundle)
        originals = _originals(db, run, source)
        items, seen = [], set()
        for name in reports:
            if upload_name(name).casefold() in seen:
                raise ValueError('Duplicate report path')
            seen.add(name.casefold())
            try:
                items.append(_report(source, name, originals, root))
            except INVALID:
                items.append(dict(path=name, status='hold', inputs_matched=False,
                                  reason='Missing, malformed or conflicting dispatch evidence'))
        source.check_unchanged()
        current, current_events = _journal(db, run_id, revision, bundle)
        if events != current_events or not same_binding(run, current):
            raise ValueError('Journal changed during inspection')
        status = 'hold' if any(item['status'] != 'matched' for item in items) else 'inspected'
        return dict(status=status, scope='Historical file identity only', execution_permitted=False,
                    run_id=run_id, revision=revision, base_version_id=run['base_version_id'],
                    originals=originals, bundle=bundle, members=source.members, reports=items)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--journal', required=True)
    parser.add_argument('--archive', required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--revision', type=int, required=True)
    parser.add_argument('--report', action='append', default=[])
    parser.add_argument('--bundle', action='append', nargs=3, metavar=('PATH', 'SHA256', 'BYTES'))
    args = parser.parse_args(argv)
    try:
        bundle = None
        if args.bundle:
            if len(args.bundle) != 1:
                raise ValueError('Inspect each checkpoint separately')
            path, digest, size = args.bundle[0]
            bundle = dict(path=path, sha256=digest, bytes=int(size))
        result = inspect_history(args.journal, args.archive, args.run_id, args.revision, args.report, bundle=bundle)
    except (*INVALID, sqlite3.Error):
        print(json.dumps(dict(status='hold', execution_permitted=False,
                              reason='Require the original revision, archive, policies and document set')))
        return 2
    print(json.dumps(result, sort_keys=True))
    return int(result['status'] == 'hold')


if __name__ == '__main__':
    raise SystemExit(main())
