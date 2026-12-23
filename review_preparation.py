"""Pinned, lossless local preparation. No network, valuation writes or analytical defaults."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from agentic_review_provenance import canonical_hash
from evidence_provenance import validate_evidence_candidate
from review_runs import relative_artifact, valid_hash


def _path(root, name):
    relative_artifact(name)
    root = Path(root).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError('File escapes preparation root')
    return path


def _pin(name, raw):
    return dict(path=name, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('Duplicate JSON object key: ' + key)
        result[key] = value
    return result


def _json(raw):
    def reject(value):
        raise ValueError('Nonfinite JSON value: ' + value)
    return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_pairs, parse_constant=reject)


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


def write_once(root, name, value):
    path = _path(root, name)
    raw = (json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + '\n').encode('utf-8')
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
    parser.add_argument('command', choices=['inventory', 'candidate', 'assemble'])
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
    elif args.command == 'candidate':
        if not isinstance(plan, dict) or set(plan) != {'candidate'}:
            raise ValueError('Plan requires candidate receipt')
        report = value = candidate_report(args.root, plan['candidate'])
    else:
        if not isinstance(plan, dict) or set(plan) != {'files'}:
            raise ValueError('Plan requires file receipts')
        report = value = inventory(args.root, plan['files'])
    report = dict(report, plan_file=_pin(args.file, plan_raw))
    if args.command != 'assemble':
        value = report
    names = [args.output] + ([args.output + '.manifest.json'] if args.command == 'assemble' else [])
    protected = {plan_path} | {_path(args.root, f['path']) for f in report['files']}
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
