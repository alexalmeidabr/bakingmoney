"""Read existing Work provenance. Never infer authorization or recreate a missing file."""
from contextlib import closing
from datetime import date, datetime
import hashlib
from pathlib import Path
import sqlite3

from review_preparation import _json
from review_recovery import check_archive_identity, check_file, same_binding
from review_releases import (CURRENT, POLICIES, SUPPORT, check_discovery, length, matching_releases,
                             methods, supporting_pins)
from review_runs import RunConflict
from review_workflow import receipt

# Journal event -> run field, discovery key
ADOPTIONS = {
    'adopt_recovery_policy': ('continuation', 'continuation'),
    'adopt_evidence_correction': ('evidence_correction', 'evidence_correction'),
    'adopt_verifier_dispatch': ('verifier_dispatch', 'verifier_dispatch'),
    'adopt_economic_contract': ('economic_contract', 'economic_contract_coverage'),
    'adopt_targeted_review': ('targeted_policy', 'targeted_review'),
    'adopt_fresh_review': ('fresh_policy', 'fresh_review'),
}


def _require(ok, message):
    if not ok:
        raise RunConflict(message)


def _events(journal, run):
    """Use durable rows, including adoptions outside the 100-event status window."""
    from review_proposal import fingerprint
    rows = journal.execute('SELECT revision,event_id,digest,data FROM work_review_events '
                           'WHERE run_id=? ORDER BY revision', (run['id'],))
    seen = 0
    for rev, event_id, digest, raw in rows:
        seen += 1
        _require(rev == seen, 'Missing or duplicate historical journal revision')
        event = _json(raw.encode())
        action = event.get('action')
        _require(isinstance(action, str), 'Invalid original journal action')
        if not action.startswith('adopt_'):
            continue
        _require(action in ADOPTIONS, 'Unsupported historical adoption')
        at = event.pop('at', None)
        _require(type(at) in (float, int) and type(event.get('revision')) is int
                 and event.pop('revision') == rev and event.get('event_id') == event_id
                 and type(event.get('expected_revision')) is int and event['expected_revision'] == rev - 1,
                 'Conflicting historical adoption event')
        _require(fingerprint(event) == digest, 'Conflicting historical adoption fingerprint')
        yield action, event, rev, at
    _require(seen == run['revision'], 'Historical journal differs from the original run revision')


def _economics(archive, run, state, event, rev):
    from economic_contract_compatibility import FEATURE, REVALIDATE
    from economic_review import VERSION, ASSET_VERSION
    expected = dict(version=FEATURE, run_id=run['id'], base_version_id=run['base_version_id'],
                    input_hashes=run['input_hashes'], from_version=VERSION, to_version=ASSET_VERSION,
                    document=state['document'], reason=state['reason'], revalidation_stages=list(REVALIDATE))
    _require(state.get('event_id') == event['event_id'] and type(state.get('revision')) is int
             and state['revision'] == rev and state.get('contract_version') == ASSET_VERSION
             and state.get('revalidation_stages') == list(REVALIDATE)
             and receipt(event.get('manifest')) == state.get('manifest')
             and same_binding(_json(check_file(archive, run, state['manifest'])), expected),
             'Conflicting historical economic adoption manifest')


def _policies(archive, run, journal):
    pins = {}
    seen = set()
    _require(not (run.get('fresh') and run.get('targeted')), 'Conflicting historical routes')
    for action, event, rev, at in _events(journal, run):
        key, discovery = ADOPTIONS[action]
        name, version = POLICIES[discovery]
        state = run.get(key)
        _require(isinstance(state, dict), 'Missing adoption state for ' + key)
        if key in ('targeted_policy', 'fresh_policy'):
            route = run.get(key.removesuffix('_policy'), {})
            pin = receipt(state)
            _require(key not in seen and run.get('supervisor_version') and isinstance(route, dict)
                     and route.get('version') == event.get('version') == version and pin['path'] == name
                     and event.get('readback_sha256') == route.get('policy_sha256') == pin['sha256']
                     and receipt(event.get('document')) == pin, 'Conflicting historical route adoption')
        else:
            field = 'policy_version' if key == 'continuation' else 'version'
            _require(state.get(field) == version and isinstance(state.get('reason'), str)
                     and state['reason'].strip(), 'Unsupported historical policy version or reason')
            pin = receipt(state.get('document'))
            if key != 'verifier_dispatch':
                _require(state.get('input_hashes') == run['input_hashes'], 'Adoption pins differ')
            if key not in seen:
                _require(same_binding(state.get('adopted_at'), at), 'Conflicting adoption time')
            if key == 'economic_contract':
                _require(key not in seen, 'Duplicate economic adoption')
                _economics(archive, run, state, event, rev)
            else:
                _require(event.get('policy_version') == version and receipt(event.get('document')) == pin
                         and (key in seen or state['reason'] == event.get('reason')),
                         'Adopted policy differs from its original event')
                if key == 'evidence_correction':
                    _require('continuation' in seen and state.get('coordinator_id') == event.get('coordinator_id'),
                             'Correction policy lacks its original continuation or coordinator')
                if key == 'verifier_dispatch':
                    _require(key not in seen and 'evidence_correction' in seen and run.get('supervisor_version'),
                             'Verifier policy lacks its original supervised correction')
        check_file(archive, run, pin)
        pins[name] = pin['sha256']
        seen.add(key)
    _require(seen == {key for key, _ in ADOPTIONS.values() if key in run}, 'Missing recorded adoption event')
    return pins


def inspect_originals(journal, archive, run, *, cutoff=None, last=CURRENT):
    """Return possible release identities only. A compatible reader confers no rights."""
    try:
        return _inspect(journal, archive, run, cutoff, last)
    except (KeyError, OSError, TypeError, sqlite3.Error) as exc:
        raise RunConflict('Original Work release evidence is incomplete or unavailable') from exc


def _inspect(journal, archive, run, cutoff, last):
    from work_supervisor import VERSION, supporting_digest
    _require(journal is not None and archive is not None, 'Original journal and managed archive required')
    row = journal.execute('SELECT data FROM work_review_runs WHERE id=?', (run['id'],)).fetchone()
    _require(row is not None, 'Missing original journal')
    saved = _json(row[0].encode())
    fields = ('id', 'revision', 'symbol', 'base_version_id', 'input_hashes', 'supervisor_version',
              'supporting_hashes', 'fresh', 'targeted', *(key for key, _ in ADOPTIONS.values()))
    _require(all((key in saved) == (key in run) and same_binding(saved.get(key), run.get(key))
                 for key in fields), 'Conflicting historical journal identity or adoption')
    source = archive.get(run['symbol'], run['id'])
    check_archive_identity(run, source)
    actual = source.get('research_cutoff')
    _require(isinstance(actual, str) and (cutoff is None or cutoff == actual), 'Original research cutoff differs')
    if source.get('research_cutoff_precision') == 'date':
        date.fromisoformat(actual)
    else:
        _require(datetime.fromisoformat(actual.replace('Z', '+00:00')).tzinfo is not None,
                 'Historical research cutoff lacks a time zone')
    pins = methods(run)
    supervised = 'supervisor_version' in run
    if supervised:
        _require(run['supervisor_version'] == VERSION, 'Unsupported historical supervisor')
    policies = _policies(archive, run, journal)
    matches = matching_releases({**pins, **policies}, first=152 if supervised else 124, last=last)
    for name, digest in pins.items():
        check_file(archive, run, dict(path=name, sha256=digest, bytes=length(digest)))
    if supervised or 'supporting_hashes' in run:
        approved = supporting_pins(run)
        # A recorded dependency cannot disappear, even if its manifest entry is gone.
        from review_proposal import journal_originals
        required = {name: dict(path=name, bytes=meta['bytes'], sha256=meta['sha256'])
                    for name, meta in source['files'].items() if name in SUPPORT}
        for pin in journal_originals(run):
            if pin['path'] in SUPPORT:
                _require(required.get(pin['path']) == pin, 'Missing or changed recorded role contract')
        for name, pin in required.items():
            _require(supporting_digest(check_file(archive, run, pin)) == approved[name],
                     'Conflicting original role contract')
    return dict(cutoff=actual, releases=[(pr, variant) for pr, variant, _ in matches])


def check_reader():
    from work_review_preflight import capabilities
    from work_supervisor import supporting_hashes
    deployed = capabilities()
    check_discovery(deployed, current=True)
    supporting_pins({'input_hashes': deployed['methodology_hashes'], 'supporting_hashes': supporting_hashes()})


def check_execution(journal, archive, run):
    """Apply at the authority boundary. Recovery observation and exact replays remain available."""
    check_reader()
    supporting_pins(run)
    if ('supporting_hashes' not in run or any(key in run for key, _ in ADOPTIONS.values())
            or not any(pr == CURRENT for pr, _, _ in matching_releases(methods(run)))):
        inspect_originals(journal, archive, run)


def check_reconciliation(journal, archive, run):
    from review_continuation import policy_document
    check_reader()
    matching_releases({'review-continuation.md': hashlib.sha256(policy_document()).hexdigest()}, first=CURRENT)
    inspect_originals(journal, archive, run)


def check_economics(archive, run, journal_path):
    """Read under the caller's archive and operations writer locks, including nested previews."""
    from economic_contract_compatibility import policy_bytes
    state = run['economic_contract']
    _require(archive is not None, 'Exact adopted economic-contract archive bytes are unavailable')
    if journal_path is None:
        # Standalone validation has no compatibility authority.
        _require(check_file(archive, run, state['document']) == policy_bytes(),
                 'Original economic adoption journal required')
        check_file(archive, run, state['manifest'])
        return
    check_reader()
    uri = Path(journal_path).resolve().as_uri() + '?mode=ro'
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as journal:
            inspect_originals(journal, archive, run)
    except sqlite3.Error as exc:
        raise RunConflict('Original economic adoption journal unavailable') from exc
