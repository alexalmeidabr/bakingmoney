"""Portable v2 backups: stage, verify, then install with durable rollback."""
import hashlib
from contextlib import closing, contextmanager, nullcontext
import json
import os
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from evaluation_archive import EvaluationArchive, LOCK, token

MAX_PACKAGE_BYTES = 8 * 1024 * 1024 * 1024
MAX_EXPANDED_BYTES = 32 * 1024 * 1024 * 1024
MAX_ENTRIES = 50000
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
COPY_CHUNK_BYTES = 1024 * 1024
TRANSFER_TIMEOUT_SECONDS = 60
DB = 'bakingmoney.db'
OPS = 'bakingmoney.operations.db'
MARKER = 'restore-pending.json'


class BackupLimitError(ValueError):
    """The same resource limits apply to package creation and restoration."""


class _LimitedPackageWriter:
    """Stop incompressible exports at the compressed cap, including ZIP metadata."""
    def __init__(self, stream):
        self.stream = stream
        self.exceeded = False

    def write(self, data):
        if self.exceeded or self.tell() + len(data) > MAX_PACKAGE_BYTES:
            self.exceeded = True
            raise BackupLimitError(f'Backup exceeds the supported {size_label(MAX_PACKAGE_BYTES)} package limit')
        return self.stream.write(data)

    def tell(self):
        return self.stream.tell()

    def seek(self, *args):
        return self.stream.seek(*args)

    def flush(self):
        return self.stream.flush()


@contextmanager
def transfer_timeout(connection):
    """Bound each socket I/O operation, rather than total backup duration."""
    previous = connection.gettimeout()
    connection.settimeout(TRANSFER_TIMEOUT_SECONDS)
    try:
        yield
    finally:
        connection.settimeout(previous)


def size_label(size):
    for unit, divisor in (('GiB', 1024 ** 3), ('MiB', 1024 ** 2)):
        if size >= divisor and size % divisor == 0:
            return f'{size // divisor} {unit}'
    return f'{size} bytes'


def package_size(source):
    if isinstance(source, (str, os.PathLike)):
        return Path(source).stat().st_size
    position = source.tell()
    try:
        return source.seek(0, os.SEEK_END)
    finally:
        source.seek(position)


def check_package_size(source):
    size = package_size(source)
    if size > MAX_PACKAGE_BYTES:
        raise BackupLimitError(f'Backup exceeds the supported {size_label(MAX_PACKAGE_BYTES)} package limit')
    return size


def copy_exact(source, destination, length):
    """Copy a known-length HTTP body without buffering the package in memory."""
    remaining = length
    while remaining:
        chunk = source.read(min(remaining, COPY_CHUNK_BYTES))
        if not chunk:
            raise ValueError('Backup transfer was incomplete')
        destination.write(chunk)
        remaining -= len(chunk)


def snapshot(source, destination):
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(destination)) as dst:
        src.backup(dst)


def checksum(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def check_sqlite(path):
    with closing(sqlite3.connect(path)) as c:
        if c.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Database integrity check failed')


def reconcile_operations(path):
    check_sqlite(path)
    with closing(sqlite3.connect(path)) as c, c:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        allowed = {'work_review_runs', 'work_review_events', 'work_review_stop_approvals', 'operational_jobs', 'news_story_revisions', 'news_scan_receipts', 'news_artifact_pins'}
        if not tables or not tables <= allowed:
            raise ValueError('Unrecognized operations database schema')
        if 'operational_jobs' in tables:
            c.execute("UPDATE operational_jobs SET state='interrupted',message='Restored backup; reconcile saved results before retrying' WHERE state IN ('queued','running')")
        if 'work_review_runs' in tables:
            for run_id, raw in c.execute('SELECT id,data FROM work_review_runs').fetchall():
                run = json.loads(raw)
                if run.get('status') not in {'completed', 'cancelled'}:
                    run['status'] = 'blocked'
                    run['restore_reconciliation_required'] = True
                    for stage in run.get('stages', {}).values():
                        if stage.get('status') == 'running':
                            stage['status'] = 'blocked'
                            stage['message'] = 'Restored backup; verify artifacts and stopped workers before retrying'
                    for activity in run.get('activities', {}).values():
                        if activity.get('status') == 'running' and not activity.get('historical'):
                            activity['status'] = 'blocked'
                            activity['message'] = 'Restored backup; verify artifacts and stopped workers before continuing'
                    c.execute('UPDATE work_review_runs SET data=? WHERE id=?', (json.dumps(run), run_id))


def verify_archive_versions(db, root):
    archive = EvaluationArchive(root)
    warnings = []
    if not Path(root).exists():
        return warnings
    with closing(sqlite3.connect(db)) as c:
        for folder in Path(root).iterdir():
            for m in archive.index(folder.name)['evaluations']:
                if m['status'] != 'accepted':
                    continue
                row = c.execute("""SELECT v.agent_submission_hash,v.agent_submission_preview_json
                    FROM analysis_versions v JOIN analysis_roots r ON v.analysis_root_id=r.id
                    WHERE v.id=? AND r.symbol=?""", (m['saved_version_id'], m['symbol'])).fetchone()
                if not row:
                    warnings.append(f"Historical archive {m['run_id']} refers to deleted saved version {m['saved_version_id']}; it is retained as history.")
                    continue
                if (row[0] != m['submission_hash'] or
                        json.loads(row[1] or '{}').get('base_version_id') != m['base_version_id']):
                    raise ValueError('Accepted archive does not match saved analysis lineage')
    return warnings


def build_package(destination, db, ops, evaluations, manifest, env=None, tunnel=None):
    """Called under exclusive HTTP maintenance admission with the AI worker idle."""
    with LOCK, tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        EvaluationArchive(evaluations).verify_all()
        reference_warnings = verify_archive_versions(db, evaluations)
        snapshot(db, stage / DB)
        if Path(ops).exists():
            snapshot(ops, stage / OPS)
        if Path(evaluations).exists():
            shutil.copytree(evaluations, stage / 'Evaluations', ignore=shutil.ignore_patterns('.uploads', '.pending-*'))
        if env and Path(env).exists():
            shutil.copy2(env, stage / '.env')
        if tunnel:
            (stage / 'mcp-tunnel.json').write_text(json.dumps(tunnel), encoding='utf-8')
        files = {}
        for path in sorted(stage.rglob('*')):
            if path.is_file():
                files[path.relative_to(stage).as_posix()] = {'sha256': checksum(path), 'bytes': path.stat().st_size}
        manifest = dict(manifest, package_version=2, includes_operations=OPS in files,
                        includes_evaluations=True, files=files, reference_warnings=reference_warnings)
        manifest_bytes = json.dumps(manifest, indent=2).encode('utf-8')
        if len(files) + 1 > MAX_ENTRIES:
            raise BackupLimitError('Backup exceeds the supported entry limit')
        if len(manifest_bytes) > MAX_MANIFEST_BYTES:
            raise BackupLimitError('Backup manifest exceeds the supported size limit')
        if sum(x['bytes'] for x in files.values()) + len(manifest_bytes) > MAX_EXPANDED_BYTES:
            raise BackupLimitError(f'Backup exceeds the supported {size_label(MAX_EXPANDED_BYTES)} expanded limit')
        output = open(destination, 'w+b') if isinstance(destination, (str, os.PathLike)) else nullcontext(destination)
        with output as stream:
            with zipfile.ZipFile(_LimitedPackageWriter(stream), 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as z:
                for name in files:
                    z.write(stage / name, name)
                z.writestr('manifest.json', manifest_bytes)
        check_package_size(destination)


def stage_package(source, stage, validate_db):
    stage = Path(stage)
    check_package_size(source)
    with zipfile.ZipFile(source) as z:
        info = z.infolist()
        names = [x.filename for x in info]
        if len(set(names)) != len(names) or len(names) > MAX_ENTRIES:
            raise ValueError('Duplicate or excessive backup entries')
        if sum(x.file_size for x in info) > MAX_EXPANDED_BYTES:
            raise BackupLimitError(f'Backup exceeds the supported {size_label(MAX_EXPANDED_BYTES)} expanded limit')
        if len({n.casefold() for n in names}) != len(names):
            raise ValueError('Case-colliding backup paths')
        for x in info:
            p = PurePosixPath(x.filename)
            if p.as_posix() != x.filename.rstrip('/'):
                raise ValueError('Noncanonical backup path')
            for part in p.parts:
                if part != '.env':
                    token(part)
            if (not x.filename or '\\' in x.filename or ':' in x.filename or p.is_absolute()
                    or '..' in p.parts or (x.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError('Unsafe backup path')
        if 'manifest.json' in names and z.getinfo('manifest.json').file_size > MAX_MANIFEST_BYTES:
            raise BackupLimitError('Backup manifest exceeds the supported size limit')
        manifest = json.loads(z.read('manifest.json')) if 'manifest.json' in names else {}
        if not isinstance(manifest, dict) or manifest.get('package_version', 1) not in (1, 2):
            raise ValueError('Unsupported backup manifest')
        version2 = manifest.get('package_version') == 2
        files = manifest.get('files', {})
        if version2 and (not isinstance(files, dict) or set(files) != set(names) - {'manifest.json'}):
            raise ValueError('Backup manifest file inventory mismatch')
        for x in info:
            if x.is_dir() or x.filename == 'manifest.json':
                continue
            if version2 and not (x.filename in {DB, OPS, '.env', 'mcp-tunnel.json'} or x.filename.startswith('Evaluations/')):
                raise ValueError('Unexpected backup file')
            path = stage / x.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(x) as src, path.open('wb') as dst:
                shutil.copyfileobj(src, dst, length=COPY_CHUNK_BYTES)
            if version2:
                receipt = files[x.filename]
                if receipt != {'sha256': checksum(path), 'bytes': path.stat().st_size}:
                    raise ValueError('Backup checksum mismatch: ' + x.filename)
        if not (stage / DB).is_file():
            raise ValueError('Backup package is missing bakingmoney.db')
        validate_db(stage / DB)
        if version2:
            if bool(manifest.get('includes_operations')) != (stage / OPS).exists():
                raise ValueError('Operations inventory mismatch')
            EvaluationArchive(stage / 'Evaluations').verify_all()
            manifest['reference_warnings'] = verify_archive_versions(stage / DB, stage / 'Evaluations')
            if (stage / OPS).exists():
                reconcile_operations(stage / OPS)
        return manifest


def recover_pending(backups):
    """After a process crash, roll back any interrupted multi-file installation."""
    marker = Path(backups) / MARKER
    if not marker.exists():
        return
    data = json.loads(marker.read_text(encoding='utf-8'))
    for item in reversed(data['items']):
        target, saved = Path(item['target']), Path(item['saved'])
        if target.suffix == '.db':
            for suffix in ('-wal', '-shm', '-journal'):
                Path(str(target) + suffix).unlink(missing_ok=True)
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
        if item['existed']:
            if saved.is_dir():
                shutil.copytree(saved, target)
            else:
                shutil.copy2(saved, target)
    marker.unlink()


def restore_package(source, db, ops, evaluations, backups, env, tunnel_path,
                    restore_env, validate_db, initialize, validate_tunnel):
    backups = Path(backups)
    backups.mkdir(parents=True, exist_ok=True)
    with LOCK, tempfile.TemporaryDirectory(dir=backups) as tmp:
        stage = Path(tmp)
        manifest = stage_package(source, stage, validate_db)
        v2 = manifest.get('package_version') == 2
        changes = [(stage / DB, Path(db))]
        warnings = list(manifest.get('reference_warnings', []))
        if v2:
            # Missing operations in a v2 snapshot means the source had no journal.
            if not (stage / OPS).exists():
                sqlite3.connect(stage / OPS).close()
            (stage / 'Evaluations').mkdir(exist_ok=True)
            changes += [(stage / OPS, Path(ops)), (stage / 'Evaluations', Path(evaluations))]
        else:
            warnings.append('Legacy backup has no review journal or evaluation archive; existing local history was preserved and needs reconciliation against the restored analyses.')
            if Path(ops).exists():
                snapshot(ops, stage / OPS)
                reconcile_operations(stage / OPS)
                changes.append((stage / OPS, Path(ops)))
        restored_env = restore_env and (stage / '.env').exists()
        if restored_env:
            changes.append((stage / '.env', Path(env)))
            if (stage / 'mcp-tunnel.json').exists():
                validate_tunnel((stage / 'mcp-tunnel.json').read_bytes())
                changes.append((stage / 'mcp-tunnel.json', Path(tunnel_path)))
        safety = backups / ('pre-restore-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8])
        safety.mkdir()
        items = []
        for i, (_, target) in enumerate(changes):
            saved = safety / str(i)
            exists = target.exists()
            if exists:
                if target.is_dir():
                    shutil.copytree(target, saved)
                elif target.suffix == '.db':
                    snapshot(target, saved)
                else:
                    shutil.copy2(target, saved)
            items.append(dict(target=str(target.absolute()), saved=str(saved.absolute()), existed=exists))
        marker = backups / MARKER
        from evaluation_archive import atomic_json
        atomic_json(marker, {'items': items})
        try:
            for incoming, target in changes:
                # No server DB connections may be open here. Remove old SQLite sidecars.
                if target.suffix == '.db':
                    for suffix in ('-wal', '-shm', '-journal'):
                        Path(str(target) + suffix).unlink(missing_ok=True)
                if target.is_dir():
                    shutil.rmtree(target)
                os.replace(incoming, target)
            initialize()
            validate_db(db)
            if v2:
                EvaluationArchive(evaluations).verify_all()
            marker.unlink()
        except Exception:
            recover_pending(backups)
            raise
        return dict(success=True, message='Backup restored successfully', restored_env=bool(restored_env),
                    restored_operations=v2 and bool(manifest.get('includes_operations')),
                    restored_evaluations=v2, warnings=warnings, safety_backup=str(safety))
