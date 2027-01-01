"""Run the six fixed economic-pair comparisons locally. No worker or live input path."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
from time import perf_counter

from agentic_review_provenance import canonical_hash
from economic_review import challenge_input_hash
from review_preparation import _pin, _read
from review_recovery import same_binding
from subscription_evidence import checked_json

from . import reference
from .reconstruct import reconstruct


PARENTS = ('assignment.json', 'request.json', 'response.json')
PAIR = ('economic-before.json', 'challenge-work.json')
FAILURES = (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError)


def _difference(left, right, path='$'):
    """First typed or ordered difference. Equal JSON can still have different bytes."""
    if type(left) is not type(right):
        return path + ' type'
    if isinstance(left, dict):
        if list(left) != list(right):
            return path + ' field order or membership'
        for key in left:
            diff = _difference(left[key], right[key], f'{path}.{key}')
            if diff:
                return diff
    elif isinstance(left, list):
        if len(left) != len(right):
            return path + ' length'
        for i, (a, b) in enumerate(zip(left, right)):
            diff = _difference(a, b, f'{path}[{i}]')
            if diff:
                return diff
    elif left != right:
        return path + ' value'
    return None


def _mismatch(raw, expected):
    offset = next((i for i, (a, b) in enumerate(zip(raw, expected)) if a != b),
                  min(len(raw), len(expected)))
    try:
        diff = _difference(checked_json(expected), checked_json(raw))
        if not diff:
            # Integral floats are normalized by canonical_hash. Also distinguish
            # two spellings of the same float without rewriting either input.
            field = _difference(json.loads(expected, parse_float=str), json.loads(raw, parse_float=str))
            diff = field + ' numeric spelling' if field else 'encoding or whitespace'
    except FAILURES:
        diff = 'invalid JSON'
    return f'byte {offset} · {diff}'


def _inventory(folder, names):
    if folder.is_symlink() or {p.name for p in folder.iterdir()} != set(names):
        raise ValueError(f'{folder.name} file inventory changed')
    for name in names:
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError(f'{name} must be a separate regular file')


def _reference_files(folder, pins):
    _inventory(folder, PARENTS + PAIR)
    data = {}
    for name in PARENTS + PAIR:
        pin = pins[name]
        if not isinstance(pin, dict) or pin.get('path') != name:
            raise ValueError(f'{name} invalid reference path')
        data[name] = _read(folder, pin)  # Existing strict integer, size and digest checks.
    return data


def _write_pair(folder, files):
    if set(files) != set(PAIR):
        raise ValueError('Expected exactly two candidate files')
    for name in PAIR:
        with (folder / name).open('xb') as stream:
            stream.write(files[name])


def _bindings(work):
    review = work if 'fresh_material' in work else work['economic_review']
    return dict(challenge_hash=challenge_input_hash(review), input_hash=canonical_hash(work))


def _verify_pair(folder, originals, pins, report):
    _inventory(folder, PAIR)
    receipts, failures = {}, []
    for name in PAIR:
        raw = (folder / name).read_bytes()
        pin = receipts[name] = _pin(name, raw)
        if raw != originals[name] or pin != pins[name]:
            reason = _mismatch(raw, originals[name])
            failures.append(f'{name} {reason}')
            report.setdefault('differences', []).append(
                dict(location=folder.name, receipt=pin, reason=reason))
        if name == 'challenge-work.json':
            try:
                actual = _bindings(checked_json(raw))
            except FAILURES:
                actual = None
            report['bindings'][folder.name] = actual
            if actual != report['bindings']['expected']:
                failures.append('challenge or private input binding mismatch')
    if failures:
        raise ValueError(folder.name + ' · ' + ' | '.join(failures))
    return receipts


def _run(name, root, report):
    pins = reference.pins()[name]
    parents, expected, _ = reference.example(name)
    if (set(parents) != set(PARENTS) or set(expected) != set(PAIR)
            or set(pins) != set(PARENTS + PAIR)):
        raise ValueError('Incomplete reference inventory')
    folder = root / 'reference'
    folder.mkdir()
    for path, data in {**parents, **expected}.items():
        (folder / path).write_bytes(data)
    originals = _reference_files(folder, pins)
    copy = root / 'reference-copy'
    shutil.copytree(folder, copy)
    _reference_files(copy, pins)
    assignment = checked_json(originals['assignment.json'])
    report['bindings'] = {'expected': {k: assignment[k] for k in ('challenge_hash', 'input_hash')}}
    if _bindings(checked_json(originals['challenge-work.json'])) != report['bindings']['expected']:
        raise ValueError('Reference challenge or private input binding mismatch')
    report['reference'] = pins
    report['parent_bytes'] = sum(len(originals[key]) for key in PARENTS)
    report['pair_bytes'] = sum(len(originals[key]) for key in PAIR)
    completed = []
    try:
        for attempt in (1, 2):
            candidate = root / f'candidate-{attempt}'
            candidate.mkdir()
            _write_pair(candidate, reconstruct({k: originals[k] for k in PARENTS}))
            _verify_pair(candidate, originals, pins, report)
            readback = root / f'readback-{attempt}'
            shutil.copytree(candidate, readback, copy_function=shutil.copyfile)
            report['copies'].append(_verify_pair(readback, originals, pins, report))
            completed.extend((candidate, readback))
        # A later write may have damaged an earlier verified attempt.
        for location in completed:
            _verify_pair(location, originals, pins, report)
    except FAILURES as error:
        report.update(status='fallback', detail=str(error))
    else:
        report.update(status='match')
    # A fallback is valid only when both independent originals and their
    # authority still match. Any uncertainty overrides even a successful build.
    if not same_binding(reference.pins()[name], pins):
        raise ValueError('Reference manifest changed during comparison')
    _reference_files(folder, pins)
    _reference_files(copy, pins)
    report['reference_verified'] = True


def compare(name, *, evidence=None):
    start = perf_counter()
    report = dict(case=name, copies=[], reference_verified=False)
    try:
        if name not in reference.CASES:
            raise ValueError('Unknown synthetic example')
        if evidence is None:
            with tempfile.TemporaryDirectory(prefix='economic-pair-') as tmp:
                _run(name, Path(tmp), report)
        else:
            folder = evidence / name
            folder.mkdir()  # Never reuse a previous result.
            _run(name, folder, report)
    except FAILURES as error:
        report.update(status='hold', detail=str(error))
    report['elapsed_ms'] = round((perf_counter() - start) * 1000, 2)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--retain', action='store_true', help='Keep the synthetic files in a new temporary directory')
    args = parser.parse_args(argv)
    root = Path(tempfile.mkdtemp(prefix='economic-pair-')) if args.retain else None
    reports = [compare(name, evidence=root) for name in reference.CASES]
    result = json.dumps(reports, indent=2, allow_nan=False)
    if root:
        (root / 'report.json').write_bytes(result.encode('utf-8'))
        print(f'Retained synthetic comparison in {root}', file=sys.stderr)
    print(result)
    return int(any(report['status'] != 'match' for report in reports))


if __name__ == '__main__':
    raise SystemExit(main())
