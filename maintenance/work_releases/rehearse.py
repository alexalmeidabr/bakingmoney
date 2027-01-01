"""Rehearse #193 and the release candidate with private Git indexes and test databases."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from maintenance.work_reference.transition import BASE, ROOT

POLICY_FILES = ("review-continuation.md", "economic-review-v2.md")


def checkout(path, ref, windows, *, update=False):
    """Use a separate index and checkout. No production Git index or database writes."""
    path.mkdir(exist_ok=update)
    git_dir = subprocess.check_output(["git", "rev-parse", "--absolute-git-dir"], cwd=ROOT, text=True).strip()
    env = dict(os.environ, GIT_DIR=git_dir, GIT_INDEX_FILE=str(path.with_suffix(".index")), GIT_WORK_TREE=str(path))

    def git(*args):
        subprocess.run(["git", "-c", "core.autocrlf=" + ("true" if windows else "false"),
                        "-c", "core.eol=" + ("crlf" if windows else "lf"), *args],
                       env=env, cwd=path, check=True)

    if update:
        git("read-tree", "-m", "-u", BASE, ref)
    else:
        git("read-tree", ref)
        git("checkout-index", "-a", "-u")


def probe(path, source, *args):
    # The original reader must import only its own modules. Share data, never modules.
    return subprocess.check_output([sys.executable, "-B", "-X", "utf8", "-c", source, *args], cwd=path)


CAPTURE = """
import json, shutil, sys
from pathlib import Path
from test_work_supervisor import WorkSupervisorTests
from test_review_handoffs import HandoffTests
from work_review_preflight import capabilities
import review_continuation as policy
store = Path(sys.argv[1])
h = WorkSupervisorTests()
files = HandoffTests()
try:
    h.setUp()
    h.apply('adopt_recovery_policy', policy_version=policy.VERSION, reason='Synthetic continuity',
            document=h.put('original.md', policy.policy_document()))
    files.setUp()
    shutil.copytree(h.root, store / 'review')
    shutil.copytree(files.root, store / 'handoff')
    record = dict(caps=capabilities(), handoff=files.handoff_plan, contracts=h.contracts,
                  inp=h.inp, run=h.get())
    (store / 'receipt.json').write_text(json.dumps(record), encoding='utf-8')
finally:
    files.doCleanups()
    h.doCleanups()
"""

INSPECT = """
import json, sys
from pathlib import Path
from test_work_supervisor import WorkSupervisorTests, EvaluationArchive
from review_preparation import handoff_report
from review_release_history import inspect_originals
from review_runs import RunConflict
from work_review_preflight import check_startup
store = Path(sys.argv[1])
same = sys.argv[2] == 'same'
supported = sys.argv[2] != 'rollback'
meta = json.loads((store / 'receipt.json').read_bytes())
h = WorkSupervisorTests()
h.root = store / 'review'
h.archive = EvaluationArchive(h.root / 'archive')
h.clock = 1000
h.restart()
h.stage = 'evidence_assembler'
h.inp, h.contracts = meta['inp'], meta['contracts']
before = h.get()
assert before == meta['run'] and not before['save_required']
caps = meta['caps']
try:
    check_startup(caps, dict(caps, required_features=caps['features']))
except ValueError:
    assert not same
else:
    assert same
try:
    with h.store.connect() as conn:
        inspect_originals(conn, h.archive, before, cutoff='2026-12-26T00:00:00Z')
except RunConflict:
    assert not supported
else:
    assert supported
assert h.get() == before
if supported:
    if not same:
        from hashlib import sha256
        from review_releases import PRIOR_FRESH_DISCOVERY, continuation_startup
        from work_review_preflight import capabilities
        assert sha256(json.dumps(caps, sort_keys=True, allow_nan=False).encode()).hexdigest() in PRIOR_FRESH_DISCOVERY
        proof = continuation_startup(dict(run_id='run', role=h.stage), caps,
                                     dict(caps, required_features=caps['features']),
                                     before, h.archive.get('TEST', 'run'), capabilities())
        assert proof['methodology_hashes'] == caps['methodology_hashes']
    result = handoff_report(store / 'handoff', meta['handoff'])
    assert result['status'] == 'files_ready_for_role_validation' and not result['stage_completion_permitted']
    h.active()
    after = h.get()
    assert after['revision'] == before['revision'] + 2 and after['stages'][h.stage]['attempt'] == 1
    for field in ('continuation', 'input_hashes', 'save_required', 'supporting_hashes'):
        assert after[field] == before[field]
else:
    try:
        h.store.update('run', h.prepare())
    except RunConflict:
        assert h.get() == before
    else:
        raise AssertionError('Older reader accepted newer pins')
"""


def snapshot(path):
    return {f.relative_to(path): sha256(f.read_bytes()).digest() for f in path.rglob("*") if f.is_file()}


def mixed_reader(temp, candidate):
    """Simulate a pull without restart. Old application code can see the new files."""
    path = temp / "stale-reader"
    checkout(path, BASE, False)
    shutil.copytree(candidate / "docs", path / "docs", dirs_exist_ok=True)
    observed = probe(path, """
import json
from work_review_preflight import capabilities
print(json.dumps(capabilities()))
""")
    receipt = temp / "stale.json"
    receipt.write_bytes(observed)
    probe(candidate, """
import json, sys
from pathlib import Path
from work_review_preflight import capabilities, check_startup
from review_runs import RunConflict
stale = json.loads(Path(sys.argv[1]).read_bytes())
expected = capabilities()
assert stale['methodology_hashes'] == expected['methodology_hashes']
assert 'work_release' not in stale
try:
    check_startup(stale, dict(expected, required_features=expected['features']))
except RunConflict as exc:
    assert 'reader' in str(exc)
else:
    raise AssertionError('An older reader advertised a compatible new checkout')
""", receipt)
    print("Held an earlier reader with all ten new methodology hashes.")


def rehearse_upgrade(path, ref):
    """Use a disposable HEAD and index to exercise the exact operator command."""
    if any(k in os.environ for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY")):
        raise ValueError("Run from an ordinary checkout without Git path overrides")

    def run(*args):
        return subprocess.check_output(["git", *args], cwd=path, text=True).strip()

    objects = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-path", "objects"], cwd=ROOT, text=True).strip()
    run("init", "--quiet")
    (path / ".git/objects/info/alternates").write_bytes((Path(objects).as_posix() + "\n").encode())
    run("config", "core.autocrlf", "true")
    tree = subprocess.check_output(["git", "rev-parse", ref + "^{tree}"], cwd=ROOT, text=True).strip()
    fixture = run("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                  "commit-tree", tree, "-m", "Isolated checkout test")
    run("update-ref", "HEAD", BASE)
    run("read-tree", "HEAD")
    probe(path, """
from maintenance.work_releases.checkout import ROOT, POLICY_FILES, check
files = [ROOT / 'docs' / name for name in POLICY_FILES]
for path in files:
    path.write_bytes(path.read_bytes().replace(b'\\r\\n', b'\\n').replace(b'\\n', b'\\r\\n'))
before = [p.read_bytes() for p in files]
try:
    check(True)
except ValueError as exc:
    assert 'catalog in HEAD' in str(exc)
    assert before == [p.read_bytes() for p in files]
else:
    raise AssertionError('Changed files before the release was installed')
""")
    print("Held an earlier Git HEAD with the new installer and attributes.")
    run("update-ref", "HEAD", fixture)
    run("read-tree", "HEAD")
    probe(path, """
from maintenance.work_releases.checkout import check, ROOT, POLICY_FILES
from review_release_history import check_reader
files = [ROOT / 'docs' / name for name in POLICY_FILES]
expected = [p.read_bytes().replace(b'\\r\\n', b'\\n') for p in files]
# Force both earlier copies even on Git versions that rewrote them on upgrade.
for p, raw in zip(files, expected):
    p.write_bytes(raw.replace(b'\\n', b'\\r\\n'))
before = [p.read_bytes() for p in files]
try:
    check()
except ValueError:
    assert before == [p.read_bytes() for p in files]
else:
    raise AssertionError('Check-only must hold earlier Windows files')
files[-1].write_bytes(before[-1] + b'edit')
try:
    check(True)
except ValueError:
    assert [p.read_bytes() for p in files] == [before[0], before[1] + b'edit']
else:
    raise AssertionError('Overwrote an unknown working file')
files[-1].write_bytes(before[-1])
check(True)
check()
assert [p.read_bytes() for p in files] == expected
check_reader()
""")
    if run("diff", "--name-only", "HEAD", "--"):
        raise ValueError("Unexpected change to a tracked working file")
    print("Windows checkout verified. Local edits preserved, both exact earlier copies replaced on request.")


def rehearse(ref):
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        raise ValueError("Keep test assertions enabled")
    with tempfile.TemporaryDirectory() as name:
        temp = Path(name)
        cases = {}
        comparison = None
        for label, rev in (("old", BASE), ("candidate", ref)):
            for kind in ("lf", "windows"):
                path = temp / (label + "-" + kind)
                checkout(path, rev, kind == "windows")
                state = path.with_name(path.name + "-state")
                state.mkdir()
                probe(path, CAPTURE, state)
                cases[path] = (state, label)
                values = probe(path, (Path(__file__).parent / "sample_economics.py").read_text(encoding="utf-8"))
                if comparison is None:
                    comparison = values
                if comparison != values:
                    raise ValueError(f"Different aggregate, receipt scope or financial results for {path.name}")
                print(path.name, "four economic controls", sha256(values).hexdigest(), flush=True)
        mixed_reader(temp, temp / "candidate-lf")
        for writer, (state, origin) in cases.items():
            pins = snapshot(state)
            for reader, (_, destination) in cases.items():
                mode = "same" if origin == destination else "rollback" if origin == "candidate" else "continuation"
                with tempfile.TemporaryDirectory(dir=temp) as copy:
                    trial = Path(copy) / "copy"
                    shutil.copytree(state, trial)
                    probe(reader, INSPECT, trial, mode)
                if pins != snapshot(state):
                    raise ValueError("Original fixture changed")
                print(writer.name, "read by", reader.name, "held" if mode == "rollback" else mode, flush=True)

        # A Git attributes change alone may leave a clean earlier worktree's bytes in place.
        path = temp / "old-windows"
        previous = {f: (path / "docs" / f).read_bytes() for f in POLICY_FILES}
        checkout(path, ref, True, update=True)
        stale = []
        for f, old in previous.items():
            expected = (temp / "candidate-windows" / "docs" / f).read_bytes()
            raw = (path / "docs" / f).read_bytes()
            if old == expected or raw not in (expected, old):
                raise ValueError(f"Unexpected Windows fixture for {f}")
            if raw != expected:
                stale.append(f)
        probe(path, """
from review_release_history import check_reader
from review_runs import RunConflict
import sys
try:
    check_reader()
except RunConflict:
    assert sys.argv[1] == 'hold'
else:
    assert sys.argv[1] == 'pass'
""", "hold" if stale else "pass")
        print("In-place Windows upgrade", "hold for " + ", ".join(stale) if stale else "current")
        rehearse_upgrade(path, ref)


if __name__ == "__main__":
    rehearse("HEAD")
