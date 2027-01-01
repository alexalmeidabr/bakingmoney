"""Reproduce the release inventory from immutable Git objects, offline."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import io
import tarfile

from economic_review import METHOD_FILES
from review_preparation import DISPATCH_ROLES

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SNAPSHOTS = {
    102: '5f054a2531845b72fe90032700be82120cdab77c',
    107: '1d0bdc4e814b6261ceec7b374dee869562d362a8',
    113: '43208f1de4130e9f7380b8733650d680223690b0',
    117: 'cc9100103e8d366c1ca6bcbdcd717ffaf6d548fe',
    121: 'f8b2ec0dbf06ac657ecadfce4776aecc162f856b',
    124: '732d56b70d9369ed059845aea4dd62224091ee1f',
    140: 'db899461f2a4d6b552959dced32e08145b72ec02',
    145: '573b48124e25140ed2d7e6d9fae0b5165903586a',
    149: '5d05adf630d17801c7df47bdb0cbf6ca5372fda0',
    152: '924c8fa7cc31a8c7d1fd9bf513e8a71a4ceb2a03',
    159: 'd6c3c9ce6327e29f1fe6baf138c5555aebceffe2',
    184: 'b8b9327c1a2798020c4171ad9d91d42a86d153f0',
    186: 'b8f44a2a120dccf1f654cfcd9f8d1c85318099f0',
    189: '03c6645af9289c62e3ec49bc764b02a52023af62',
    192: '829b44336b53c21a00336ecc0531c225544a72eb',
    194: '80acd87e8e59feea74f05083665a00563bcf0a18',
}
POLICIES = ('review-continuation.md', 'evidence-correction.md', 'economic-review-v2.md',
            'verifier-dispatch.md', 'targeted-review.md', 'fresh-review.md')


def document_paths():
    for name in sorted(METHOD_FILES):
        if name in ('agent-scenario-api.md', 'BakingMoney_MCP_Documentation.md'):
            yield 'docs/' + name
        else:
            yield 'docs/methodology/' + name
    for name in sorted(set(DISPATCH_ROLES.values()) | set(POLICIES)):
        yield 'docs/' + name


def capture(commit):
    """Use a private index and worktree. Let Git apply that commit's own attributes."""
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=ROOT)

    paths = sorted(set(document_paths()) & set(git('ls-tree', '-r', '--name-only', commit).decode().splitlines()))
    originals = {Path(p).name: git('show', commit + ':' + p) for p in paths}
    with tempfile.TemporaryDirectory() as work:
        env = dict(os.environ, GIT_DIR=git('rev-parse', '--absolute-git-dir').decode().strip(),
                   GIT_WORK_TREE=work, GIT_INDEX_FILE=str(Path(work) / 'index'))
        for command in (['read-tree', commit], ['checkout-index', '--', *paths]):
            subprocess.run(['git', '-c', 'core.autocrlf=true', '-c', 'core.eol=crlf', *command],
                           env=env, cwd=work, check=True)
        windows = {Path(p).name: (Path(work) / p).read_bytes() for p in paths}
    return originals, windows


def build():
    blobs = {}
    releases = []

    def pin(raw):
        digest = hashlib.sha256(raw).hexdigest()
        blobs[digest] = raw
        return digest

    for pr, commit in SNAPSHOTS.items():
        git, windows = capture(commit)
        if not METHOD_FILES <= git.keys():
            raise ValueError(f'Incomplete canonical set at #{pr}')
        releases.append(dict(pr=pr, commit=commit, git={k: pin(raw) for k, raw in git.items()},
                             windows={k: pin(raw) for k, raw in windows.items() if raw != git[k]}))
    catalog = dict(releases=releases, lengths={k: len(v) for k, v in sorted(blobs.items())})
    return catalog, blobs


def main():
    catalog, blobs = build()
    (ROOT / 'review_release_catalog.json').write_bytes((json.dumps(catalog, indent=2) + '\n').encode())
    with tarfile.open(HERE / 'originals.tar.xz', 'w:xz') as archive:
        for digest, raw in sorted(blobs.items()):
            info = tarfile.TarInfo(digest)
            info.size = len(raw)
            archive.addfile(info, io.BytesIO(raw))


if __name__ == '__main__':
    main()
