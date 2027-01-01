"""Check the two Git working files affected by the #194 Windows attribute change."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import tempfile

from review_releases import CATALOG_SHA256, CURRENT, matching_releases

ROOT = Path(__file__).resolve().parents[2]
POLICY_FILES = ("review-continuation.md", "economic-review-v2.md")


def candidates(root, old, current):
    """Only the exact earlier Windows bodies are eligible. Never accept arbitrary CRLF."""
    folder = root / "docs"
    if folder.is_symlink() or getattr(folder, "is_junction", lambda: False)() or folder.resolve() != folder:
        raise ValueError("Require the original docs directory")
    stale = []
    for name in POLICY_FILES:
        file = folder / name
        if not file.is_file() or file.is_symlink() or file.stat().st_nlink != 1:
            raise ValueError(f"Require the regular unlinked working file {name}")
        digest = sha256(file.read_bytes()).hexdigest()
        if digest == current[name]:
            continue
        if digest != old[name]:
            raise ValueError(f"Unexpected local edits to {name}. Preserve the file and reconcile it.")
        stale.append("docs/" + name)
    return stale


def check(install=False):
    if CURRENT != 194:
        raise ValueError("This checkout procedure applies only to Phase 2B.4")
    earlier = matching_releases({}, first=192, last=192)
    old = next(files for _, variant, files in earlier if variant == "windows")
    current = next(files for _, variant, files in matching_releases({}, first=CURRENT) if variant == "git")
    stale = candidates(ROOT, old, current)
    if not stale:
        return
    if not install:
        raise ValueError("Hold startup. Earlier Windows bytes in " + ", ".join(stale))

    def git(*args, env=None):
        return subprocess.check_output(["git", *args], env=env, cwd=ROOT)

    if any(key in os.environ for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                                         "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY")):
        raise ValueError("Install only in an ordinary checkout without Git path overrides")
    if Path(os.fsdecode(git("rev-parse", "--show-toplevel").strip())).resolve() != ROOT:
        raise ValueError("Require the matching Git working tree")
    head = git("rev-parse", "HEAD").decode().strip()
    # Both policy blobs already existed at #193. A copied script and unstaged
    # attributes must never authorize changing files on the earlier release.
    if sha256(git("show", head + ":review_release_catalog.json")).hexdigest() != CATALOG_SHA256:
        raise ValueError("Require the Phase 2B.4 release catalog in HEAD before installation")
    paths = ["docs/" + name for name in POLICY_FILES]
    controls = [".gitattributes", "review_release_catalog.json", "review_releases.py",
                "maintenance/work_releases/checkout.py"]
    git("diff", "--cached", "--quiet", head, "--", *controls, *paths)
    git("diff", "--quiet", head, "--", *controls)
    for rel in paths:
        raw = git("show", head + ":" + rel)
        if (sha256(raw).hexdigest() != current[Path(rel).name]
                or git("check-attr", "eol", "--", rel).strip() != (rel + ": eol: lf").encode()):
            raise ValueError(f"Require the exact LF release for {rel}")
    # Reusing the real index can silently keep CRLF when Git trusts cached stat data.
    # Check the result of all checkout filters in a private directory first.
    with tempfile.TemporaryDirectory() as work:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(work) / "index"))
        git("read-tree", head, env=env)
        git("checkout-index", "--prefix=" + Path(work).as_posix() + "/", "--", *paths, env=env)
        if candidates(Path(work).resolve(), old, current):
            raise ValueError("The active Git filters cannot produce the released LF bytes")
        if candidates(ROOT, old, current) != stale or git("rev-parse", "HEAD").decode().strip() != head:
            raise ValueError("Checkout changed during verification")
        git("checkout-index", "--force", "--", *stale, env=env)
    if candidates(ROOT, old, current):
        raise ValueError("Checkout still differs. Hold deployment.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="after approval, re-checkout only exact prior Windows copies")
    try:
        check(parser.parse_args().install)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print("Both policy working files match the release. Verify all other pins and live startup separately.")
