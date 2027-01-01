"""Pinned, lossless local preparation. No network, valuation writes or analytical defaults."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

from agentic_review_provenance import canonical_hash
from evidence_provenance import validate_evidence_candidate
from review_runs import relative_artifact, valid_hash
from work_review_preflight import check_startup, _recorded_startup, FEATURES


DISPATCH_ROLES = {
    'evidence_assembler': 'work-review-preflight.md',
    'omission_auditor': 'work-review-preflight.md',
    'evidence_verifier': 'work-review-preflight.md',
    'variable_evidence': 'agentic-review-provenance.md',
    'variable_challenger': 'agentic-review-provenance.md',
    'variable_impact': 'agentic-review-provenance.md',
    'lead': 'agentic-review-provenance.md',
    **{f'scenario_{letter}': 'economic-review.md' for letter in 'abcde'},
    'economic_challenger': 'economic-review.md',
}


def _path(root, name):
    relative_artifact(name)
    root = Path(root).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError('File escapes preparation root')
    return path


def _output_path(root, name):
    # Managed archive originals use flat names. Reject Win32 aliases even on Unix.
    if (not isinstance(name, str) or re.fullmatch(r'[A-Za-z0-9._-]{1,240}', name) is None
            or name.endswith('.') or name.split('.')[0].upper() in
            {'CON', 'PRN', 'AUX', 'NUL', *('COM'+str(i) for i in range(1, 10)),
             *('LPT'+str(i) for i in range(1, 10))}):
        raise ValueError('Output requires a portable flat filename without Windows aliases')
    path = _path(root, name)
    if path.exists() and not path.is_file():
        raise ValueError('Output destination must be a file')
    return path


def _conflicts(path, others):
    for other in others:
        if str(path).casefold() == str(other).casefold():
            return True
        if path.exists() and other.exists() and path.samefile(other):
            return True
    return False


def _pin(name, raw):
    return dict(path=name, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('Duplicate JSON object key: ' + key)
        result[key] = value
    return result


def _json(raw, *, parse_float=float):
    def reject(value):
        raise ValueError('Nonfinite JSON value: ' + value)
    return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_pairs,
                      parse_constant=reject, parse_float=parse_float)


def _read(root, pin):
    if (not isinstance(pin, dict) or set(pin) != {'path', 'sha256', 'bytes'}
            or not valid_hash(pin.get('sha256')) or type(pin.get('bytes')) is not int or pin['bytes'] < 0):
        raise ValueError('Exact file path, SHA256 and byte size required')
    path = _path(root, pin['path'])
    if not path.is_file():
        raise ValueError('Pinned input file is missing')
    raw = path.read_bytes()
    if _pin(pin['path'], raw) != pin:
        raise ValueError('Pinned input changed: ' + pin['path'])
    return raw


def inventory(root, files):
    if not isinstance(files, list) or not files:
        raise ValueError('Nonempty file receipt list required')
    pins = []
    for pin in files:
        _read(root, pin)
        if pin['path'] in [item['path'] for item in pins]:
            raise ValueError('Duplicate input path')
        pins.append(dict(pin))
    return dict(version='review_preparation_v1', files=pins, reader='preparation_tool',
                agent_read_status='not_recorded', evidence_verified=False,
                scope='File identity inspection only; no source truth, independence or analytical approval.')


def candidate_report(root, pin):
    original = _json(_read(root, pin))
    before = canonical_hash(original)
    receipt = validate_evidence_candidate(original)
    if canonical_hash(original) != before:
        raise ValueError('Candidate validator modified the original input')
    return dict(**inventory(root, [pin]), candidate_receipt=receipt,
                canonical_input_hash=before)


def assemble(root, plan):
    if (not isinstance(plan, dict) or set(plan) != {'version', 'literal_fields', 'bindings'}
            or plan['version'] != 'review_assembly_v1'):
        raise ValueError('Explicit review_assembly_v1 plan required')
    literal, bindings = plan['literal_fields'], plan['bindings']
    if not isinstance(literal, dict) or literal.get('dry_run') is not True or not isinstance(bindings, list) or not bindings:
        raise ValueError('Preparation only assembles explicit dry_run:true payloads')
    payload = dict(literal)
    files = []
    for binding in bindings:
        if not isinstance(binding, dict) or set(binding) != {'field', 'source'}:
            raise ValueError('Binding requires field and exact source receipt')
        field, pin = binding['field'], binding['source']
        if not isinstance(field, str) or not field or field in payload:
            raise ValueError('Duplicate or overriding payload field')
        payload[field] = _json(_read(root, pin))
        if pin not in files:
            files.append(pin)
    # Also rejects nonfinite numbers supplied programmatically in literal_fields.
    canonical_hash(payload)
    return dict(payload=payload, manifest=dict(**inventory(root, files),
                payload_hash=canonical_hash(payload), transformations='Explicit top-level bindings only; no analytical edits.'))


class _InputFiles:
    """One read per exact file within an operation; no cross-operation cache."""
    def __init__(self, root):
        self.root, self.items = root, {}

    def read(self, pin):
        if (not isinstance(pin, dict) or set(pin) != {'path', 'sha256', 'bytes'}
                or not valid_hash(pin.get('sha256')) or type(pin.get('bytes')) is not int or pin['bytes'] < 0):
            raise ValueError('Exact file path, SHA256 and byte size required')
        path = _path(self.root, pin['path'])
        if path not in self.items:
            self.items[path] = (dict(pin), _read(self.root, pin))
        prior, raw = self.items[path]
        if prior != pin:
            raise ValueError('Conflicting file receipts or aliases')
        return raw

    def report(self):
        return dict(version='review_preparation_v1', files=[p for p, _ in self.items.values()],
            reader='preparation_tool', agent_read_status='not_recorded', evidence_verified=False,
            stage_completion_permitted=False, archive_status='not_recorded',
            analytical_validation='required',
            reading_scope='Full current mandatory reading and independent discovery remain required.')


def _validate_dispatch(root, plan, files, check_contract, *, historical, continuation=None):
    fields = {'version', 'run_id', 'role', 'requirements', 'capabilities', 'methodology', 'input', 'contracts', 'outputs'}
    if not isinstance(plan, dict) or set(plan) != fields or plan['version'] != 'review_dispatch_v1':
        raise ValueError('Explicit review_dispatch_v1 plan required')
    if (not isinstance(plan['run_id'], str) or re.fullmatch(r'[A-Za-z0-9_-]{1,100}', plan['run_id']) is None
            or not isinstance(plan['role'], str) or plan['role'] not in DISPATCH_ROLES):
        raise ValueError('Existing run ID and supported analytical role required')
    requirements = _json(files.read(plan['requirements']))
    deployed = _json(files.read(plan['capabilities']))
    if continuation is not None:
        from review_releases import continuation_startup
        startup = continuation_startup(plan, deployed, requirements, *continuation)
    else:
        startup = (_recorded_startup if historical else check_startup)(deployed, requirements)
    # A handoff rechecks an immutable past dispatch, not a new authorization.
    # Keep its original feature receipt; fresh dispatch still requires every
    # currently adopted feature. All byte/contract/input checks below apply.
    if not historical and not set(FEATURES) <= set(requirements.get('required_features', [])):
        raise ValueError('Declare all adopted required features before new dispatch')
    methods = plan['methodology']
    if not isinstance(methods, list):
        raise ValueError('All ten complete methodology files required')
    actual = {}
    for pin in methods:
        raw = files.read(pin)
        name = Path(pin['path']).name
        if name in actual:
            raise ValueError('Duplicate methodology filename')
        actual[name] = hashlib.sha256(raw).hexdigest()
    if actual != startup['methodology_hashes']:
        raise ValueError('Methodology file bytes differ from adopted startup requirements')
    contracts = plan['contracts']
    if not isinstance(contracts, list) or not contracts:
        raise ValueError('Pinned full supporting output contracts required')

    contract_names = set()
    for pin in contracts:
        name, raw = Path(pin['path']).name, files.read(pin)
        if name in contract_names or not raw.decode('utf-8-sig').strip():
            raise ValueError('Require unique complete readable supporting contracts')
        check_contract(name, raw, deployed)
        contract_names.add(name)
    if DISPATCH_ROLES[plan['role']] not in contract_names:
        raise ValueError('Required supporting output contract is missing for this role')
    role_input = _json(files.read(plan['input']))
    if not isinstance(role_input, dict) or not role_input:
        raise ValueError('Complete role input must be a nonempty JSON object')
    if ('fresh_review' in role_input or 'fresh-review.md' in contract_names) and not historical:
        if ('fresh_review_v1' not in requirements.get('required_features', [])
                or 'fresh-review.md' not in contract_names):
            raise ValueError('Require matching fresh review startup and policy for isolated dispatch')
        policy = next(pin for pin in contracts if Path(pin['path']).name == 'fresh-review.md')
        if policy['sha256'] != deployed['fresh_review']['sha256']:
            raise ValueError('Require exact deployed fresh review policy')
    if not isinstance(plan['outputs'], list) or not plan['outputs']:
        raise ValueError('Expected original output files required')
    destinations = set()
    for output in plan['outputs']:
        if (not isinstance(output, dict) or set(output) != {'path', 'format'}
                or output['format'] not in ('json', 'text', 'binary')):
            raise ValueError('Output requires a path and json/text/binary format')
        path = _output_path(root, output['path'])
        if path.suffix.lower() == '.json' and output['format'] != 'json':
            raise ValueError('JSON outputs require JSON syntax checking')
        if _conflicts(path, destinations) or _conflicts(path, files.items):
            raise ValueError('Output duplicates another output or conflicts with an input')
        destinations.add(path)
    return dispatch_receipt(files.report(), plan, startup, actual, canonical_hash(role_input))


def dispatch_receipt(report, plan, startup, actual, input_hash):
    report.update(version='review_dispatch_v1', plan=plan,
        startup_receipt=startup, methodology_hashes=actual, input_hash=input_hash,
        status='files_ready_for_coordinator_checks',
        scope='Local file readiness only; live observation freshness, stage dependencies, full role input coverage and independence require coordinator checks.')
    return report


def dispatch_report(root, plan):
    return _dispatch(root, plan, _InputFiles(root))


def handoff_report(root, plan):
    if (not isinstance(plan, dict) or set(plan) != {'version', 'dispatch', 'outputs'}
            or plan['version'] != 'review_handoff_v1'):
        raise ValueError('Explicit review_handoff_v1 plan required')
    dispatch_raw = _read(root, plan['dispatch'])
    saved = _json(dispatch_raw)
    if not isinstance(saved, dict) or not isinstance(saved.get('plan'), dict):
        raise ValueError('Pinned dispatch report required')
    files = _InputFiles(root)
    expected = _dispatch(root, saved['plan'], files, historical=True)
    original = {key: value for key, value in saved.items() if key != 'plan_file'}
    if canonical_hash(original) != canonical_hash(expected):
        raise ValueError('Dispatch report differs from its verified plan')
    dispatch_path = _path(root, plan['dispatch']['path'])
    if dispatch_path in files.items:
        raise ValueError('Dispatch report conflicts with an input')
    files.items[dispatch_path] = (dict(plan['dispatch']), dispatch_raw)
    if 'plan_file' in saved:
        if canonical_hash(_json(files.read(saved['plan_file']))) != canonical_hash(saved['plan']):
            raise ValueError('Original dispatch plan differs from its report')
    formats = {_path(root, item['path']): item['format'] for item in saved['plan']['outputs']}
    if not isinstance(plan['outputs'], list) or not plan['outputs']:
        raise ValueError('Completed original output receipts required')
    seen, checks = set(), []
    protected_inputs = set(files.items)
    for pin in plan['outputs']:
        # Read through the common receipt validator before consulting the path.
        raw = files.read(pin)
        path = _output_path(root, pin['path'])
        if _conflicts(path, protected_inputs) or _conflicts(path, seen):
            raise ValueError('Output duplicates another output or conflicts with an input')
        seen.add(path)
        kind = formats.get(path, 'json' if path.suffix.lower() == '.json' else
                           'text' if path.suffix.lower() in ('.md', '.txt') else 'binary')
        check = dict(file=dict(pin), format=kind, additional=path not in formats)
        if kind == 'json':
            check['canonical_output_hash'] = canonical_hash(_json(raw))
        elif kind == 'text':
            raw.decode('utf-8-sig')
        checks.append(check)
    if not set(formats) <= seen:
        raise ValueError('Expected original output files are missing')
    report = files.report()
    report.update(version='review_handoff_v1', dispatch=dict(plan['dispatch']),
        run_id=saved['plan']['run_id'], role=saved['plan']['role'], input_hash=expected['input_hash'],
        outputs=plan['outputs'], output_checks=checks, status='files_ready_for_role_validation',
        scope='Original file identity and syntax only; full role validation, real authorship, archive verification and ordinary stage events remain required.')
    return report


# All operational entry points bind the release checker here. Only offline
# inspection supplies its own historical contract check to _validate_dispatch.
def _dispatch(root, plan, files, historical=False, *, continuation=None):
    from review_releases import check_contract
    return _validate_dispatch(root, plan, files, check_contract, historical=historical, continuation=continuation)


def continuation_report(root, plan, run, archive, live):
    """Check a prior journal using its own requirements and a fresh deployment observation."""
    return _dispatch(root, plan, _InputFiles(root), continuation=(run, archive, live))


def write_once(root, name, value):
    raw = (json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + '\n').encode('utf-8')
    return write_bytes_once(root,name,raw)


def write_bytes_once(root, name, raw):
    path = _path(root, name)
    if path.exists():
        if not path.is_file() or path.read_bytes() != raw:
            raise ValueError('Output exists with different bytes; use a new generation filename')
        return _pin(name, raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.review-prepare-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        try:
            if os.name == 'nt':
                os.rename(temporary, path)  # Windows rename fails if the destination exists.
            else:
                os.link(temporary, path)  # Atomic non-replacing publication on Unix.
        except FileExistsError:
            if not path.is_file() or path.read_bytes() != raw:
                raise ValueError('Concurrent output has different bytes')
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return _pin(name, raw)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['inventory', 'candidate', 'assemble', 'dispatch', 'handoff', 'draft'])
    parser.add_argument('--root', required=True)
    parser.add_argument('--file', required=True, help='Relative JSON plan filename')
    parser.add_argument('--output', required=True, help='New relative output filename')
    args = parser.parse_args(argv)
    start = time.perf_counter()
    plan_path = _path(args.root, args.file)
    plan_raw = plan_path.read_bytes()
    plan = _json(plan_raw)
    if args.command == 'assemble':
        result = assemble(args.root, plan)
        value, report = result['payload'], result['manifest']
    elif args.command == 'draft':
        from review_drafts import private_draft_report
        report = value = private_draft_report(args.root, plan)
    elif args.command == 'candidate':
        if not isinstance(plan, dict) or set(plan) != {'candidate'}:
            raise ValueError('Plan requires candidate receipt')
        report = value = candidate_report(args.root, plan['candidate'])
    elif args.command == 'dispatch':
        report = value = dispatch_report(args.root, plan)
    elif args.command == 'handoff':
        report = value = handoff_report(args.root, plan)
    else:
        if not isinstance(plan, dict) or set(plan) != {'files'}:
            raise ValueError('Plan requires file receipts')
        report = value = inventory(args.root, plan['files'])
    report = dict(report, plan_file=_pin(args.file, plan_raw))
    if args.command != 'assemble':
        value = report
    names = [args.output] + ([args.output + '.manifest.json'] if args.command == 'assemble' else [])
    protected = {plan_path} | {_path(args.root, f['path']) for f in report['files']}
    if args.command in ('dispatch', 'handoff', 'draft'):
        destination = _output_path(args.root, args.output)
        if _conflicts(destination, protected):
            raise ValueError('Report conflicts with an input, plan or original output')
    if args.command == 'dispatch':
        future = {_path(args.root, item['path']) for item in plan['outputs']}
        if any(_conflicts(path, protected | {destination}) for path in future):
            raise ValueError('Expected outputs conflict with a dispatch plan, input or report')
    if any(_path(args.root, name) in protected for name in names):
        raise ValueError('Output cannot replace an input or plan')
    output = write_once(args.root, args.output, value)
    manifest = write_once(args.root, args.output + '.manifest.json', report) if args.command == 'assemble' else output
    print(json.dumps(dict(output=output, manifest=manifest,
        elapsed_seconds=time.perf_counter()-start, measurement_kind='preparation_tool_wall_time',
        agent_read_status='not_recorded', evidence_verified=False), allow_nan=False))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError) as exc:
        import sys
        print(str(exc), file=sys.stderr)
        raise SystemExit(2)
