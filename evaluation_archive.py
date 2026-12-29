"""Immutable evaluation artifacts and explicit, version-bound accepted baselines."""
import base64
import hashlib
import json
import os
import re
import tempfile
import threading
from datetime import date, datetime, timezone
from pathlib import Path

LOCK = threading.RLock()
CHUNK_BYTES = 1024 * 1024
MAX_FILE_BYTES = 256 * CHUNK_BYTES
ROLES = {'report', 'core_evidence', 'key_variable_review', 'scenarios', 'audit', 'other'}
COMPONENTS = {'report', 'core_evidence', 'key_variable_review', 'scenarios'}


class ArchiveConflict(ValueError):
    pass


def token(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,119}', value):
        raise ValueError('Invalid ticker, run ID or filename')
    # Windows reserved names cannot be portable artifact paths.
    if value.endswith('.') or value.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}:
        raise ValueError('Reserved Windows filename')
    return value


def upload_name(path):
    token(path)
    if path.casefold() in {'manifest.json', 'evaluation-index.json'}:
        raise ValueError('Reserved metadata filename')
    return path


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def now():
    return datetime.now(timezone.utc).isoformat()


class EvaluationArchive:
    def __init__(self, root, *, validate_create=None):
        self.root = Path(root)
        self.validate_create = validate_create

    def path(self, *parts):
        p = self.root
        if p.is_symlink():
            raise ValueError('Archive symlinks are not allowed')
        for part in parts:
            p = p / (part if part == '.uploads' else token(part))
            if p.is_symlink():
                raise ValueError('Archive symlinks are not allowed')
        return p

    def get(self, symbol, run_id):
        path = self.path(symbol.upper(), run_id, 'manifest.json')
        if not path.is_file():
            raise KeyError('Evaluation not found')
        return json.loads(path.read_text(encoding='utf-8'))

    def check_run_name(self, symbol, run_id):
        company = self.path(symbol)
        if company.exists() and any(p.name.casefold() == run_id.casefold() and p.name != run_id for p in company.iterdir()):
            raise ArchiveConflict('Managed archive run IDs must be unique ignoring case')

    def create(self, symbol, run_id, base_version_id, research_cutoff, methodology_hashes=None, historical=False):
        symbol = token(symbol.upper())
        token(run_id)
        if run_id.casefold() == 'evaluation-index.json':
            raise ValueError('Run ID conflicts with company metadata')
        if not isinstance(base_version_id, int) or isinstance(base_version_id, bool) or base_version_id < 1:
            raise ValueError('Positive starting version ID required')
        if not isinstance(research_cutoff, str):
            raise ValueError('Research cutoff must be an ISO 8601 string')
        date_only = re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', research_cutoff) is not None
        if date_only:
            if historical is not True:
                raise ValueError('Research cutoff must include timezone')
            date.fromisoformat(research_cutoff)
        else:
            cutoff = datetime.fromisoformat(research_cutoff.replace('Z', '+00:00'))
            if cutoff.tzinfo is None:
                raise ValueError('Research cutoff must include timezone')
        hashes = methodology_hashes or {}
        if not isinstance(hashes, dict) or any(not re.fullmatch('[0-9a-f]{64}', str(v)) for v in hashes.values()):
            raise ValueError('Methodology hashes must be SHA256 digests')
        pins = dict(symbol=symbol, run_id=run_id, base_version_id=base_version_id,
                    research_cutoff=research_cutoff, methodology_hashes=hashes, historical=bool(historical))
        if date_only:
            pins['research_cutoff_precision'] = 'date'
        with LOCK:
            self.check_run_name(symbol, run_id)
            try:
                old = self.get(symbol, run_id)
            except KeyError:
                old = None
            if old:
                if any(old.get(k) != v for k, v in pins.items()):
                    raise ArchiveConflict('Evaluation ID already has different pins')
                return old
            if self.validate_create:
                self.validate_create(pins)
            manifest = dict(schema_version=1, **pins, created_at=now(), status='historical' if historical else 'in_progress', files={})
            atomic_json(self.path(symbol, run_id, 'manifest.json'), manifest)
            return manifest

    def upload(self, symbol, run_id, path, sha256, total_bytes, offset, content_base64, role='other',
               *, check_original=None):
        upload_name(path)
        if role not in ROLES or not re.fullmatch('[0-9a-f]{64}', str(sha256)):
            raise ValueError('Valid role and SHA256 required')
        if type(total_bytes) is not int or not 0 <= total_bytes <= MAX_FILE_BYTES or type(offset) is not int or offset < 0:
            raise ValueError('Invalid file size or offset')
        if not isinstance(content_base64, str) or len(content_base64) > (CHUNK_BYTES + 2) // 3 * 4:
            raise ValueError('Upload chunk exceeds 1 MiB')
        raw = base64.b64decode(content_base64, validate=True)
        if len(raw) > CHUNK_BYTES or offset + len(raw) > total_bytes:
            raise ValueError('Chunk exceeds declared bounds')
        with LOCK:
            m = self.get(symbol, run_id)
            # A case-insensitive folder lookup must refer to the exact journal
            # whose output ownership was checked before the upload.
            if m['run_id'] != run_id or m['symbol'] != symbol.upper():
                raise ArchiveConflict('Use the exact archived symbol and run ID')
            target = self.path(symbol.upper(), run_id, path)
            receipt = {'path': path, 'sha256': sha256, 'bytes': total_bytes, 'role': role}
            if path in m['files']:
                if m['files'][path] != receipt:
                    raise ArchiveConflict('Registered artifact is immutable; use a new filename or run')
                self.read(symbol, run_id, path)
                return dict(receipt, complete=True, uploaded_bytes=total_bytes)
            if any(name.casefold() == path.casefold() for name in m['files']):
                raise ArchiveConflict('Artifact filenames must be unique ignoring case')
            if m['status'] == 'accepted':
                raise ArchiveConflict('Accepted evaluation is immutable')
            # Staging key includes filename and content identity; different streams cannot mix.
            key = digest(json.dumps([path, sha256, total_bytes, role]).encode())
            part = self.path(symbol.upper(), run_id, '.uploads', key)
            part.parent.mkdir(parents=True, exist_ok=True)
            size = part.stat().st_size if part.exists() else 0
            if offset > size:
                raise ArchiveConflict(f'Upload gap; resume at byte {size}')
            overlap = min(len(raw), size - offset)
            if overlap:
                with part.open('rb') as f:
                    f.seek(offset)
                    if f.read(overlap) != raw[:overlap]:
                        raise ArchiveConflict('Retried chunk differs from existing bytes')
            if overlap < len(raw) or not part.exists():
                with part.open('ab') as f:
                    f.write(raw[overlap:])
                    f.flush()
                    os.fsync(f.fileno())
                size += len(raw) - overlap
            if size == total_bytes:
                original = part.read_bytes()
                if digest(original) != sha256:
                    part.unlink()
                    raise ValueError('Artifact checksum mismatch; restart upload')
                if check_original:
                    try:
                        check_original(original)
                    except ValueError:
                        part.unlink()
                        raise
                # Retry can adopt an orphaned final file left before a manifest write.
                if target.exists() and digest(target.read_bytes()) != sha256:
                    raise ArchiveConflict('Unregistered file has conflicting contents')
                os.replace(part, target)
                m['files'][path] = receipt
                m['updated_at'] = now()
                atomic_json(self.path(symbol.upper(), run_id, 'manifest.json'), m)
            return dict(receipt, complete=size == total_bytes, uploaded_bytes=size)

    def read(self, symbol, run_id, path):
        m = self.get(symbol, run_id)
        item = m['files'].get(token(path))
        if not item:
            raise KeyError('Artifact not registered')
        raw = self.path(symbol.upper(), run_id, path).read_bytes()
        if len(raw) != item['bytes'] or digest(raw) != item['sha256']:
            raise ArchiveConflict('Stored artifact failed integrity verification')
        return raw, item

    def accept(self, symbol, run_id, saved_version_id, submission_hash, components, verify_version, verify_source=None):
        """verify_version checks stored submission lineage against the real business DB."""
        with LOCK:
            m = self.get(symbol, run_id)
            if type(saved_version_id) is not int or saved_version_id < 1 or not re.fullmatch('[0-9a-f]{64}', str(submission_hash)):
                raise ValueError('Saved version ID and submission SHA256 required')
            if not isinstance(components, dict) or set(components) != COMPONENTS:
                raise ValueError('All four accepted component references required')
            for role, ref in components.items():
                raw, file = self.read(symbol, ref['run_id'], ref['path'])
                source = self.get(symbol, ref['run_id'])
                if file['role'] != role or ref.get('sha256') != file['sha256']:
                    raise ValueError('Component role/hash mismatch')
                if ref['run_id'] != run_id and (source['status'] != 'accepted' or not str(ref.get('continued_validity', '')).strip()):
                    raise ValueError('Reuse requires an accepted source and continued-validity explanation')
                if ref['run_id'] != run_id and verify_source:
                    verify_source(source, source['saved_version_id'], source['submission_hash'])
            # Expose proposed references for supervised validation before freezing
            # the archive. A replay must always verify the original manifest.
            candidate = m if m['status'] == 'accepted' else dict(m, components=components)
            verify_version(candidate, saved_version_id, submission_hash)
            accepted = dict(saved_version_id=saved_version_id, submission_hash=submission_hash, components=components)
            if m['status'] == 'accepted':
                if any(m[k] != v for k, v in accepted.items()):
                    raise ArchiveConflict('Accepted references are immutable')
                return m
            existing = self.index(symbol)['accepted_versions'].get(str(saved_version_id))
            if existing and existing['run_id'] != run_id:
                raise ArchiveConflict('This saved version already has an accepted archive')
            m.update(accepted, status='accepted', accepted_at=now())
            atomic_json(self.path(symbol.upper(), run_id, 'manifest.json'), m)
            # Index is a derived cache; GET reconstructs it from manifests after interruptions.
            self.index(symbol)
            return m

    def index(self, symbol):
        with LOCK:
            folder = self.path(symbol.upper())
            runs = []
            if folder.exists():
                for p in sorted(folder.iterdir()):
                    if p.is_symlink():
                        raise ValueError('Archive symlinks are not allowed')
                    if p.is_dir() and (p / 'manifest.json').exists():
                        runs.append(self.get(symbol, p.name))
            by_version = {}
            for m in runs:
                if m['status'] == 'accepted':
                    key = str(m['saved_version_id'])
                    if key in by_version:
                        raise ArchiveConflict('Multiple accepted archives for the same version')
                    by_version[key] = {'run_id': m['run_id'], 'components': m['components']}
            result = dict(schema_version=1, symbol=symbol.upper(), accepted_versions=by_version, evaluations=runs)
            if folder.exists():
                atomic_json(self.path(symbol.upper(), 'evaluation-index.json'), result)
            return result

    def verify_all(self):
        if not self.root.exists():
            return
        if self.root.is_symlink() or any(p.is_symlink() for p in self.root.rglob('*')):
            raise ValueError('Archive symlinks are not allowed')
        for folder in self.root.iterdir():
            if folder.is_symlink() or not folder.is_dir():
                raise ValueError('Invalid archive ticker folder')
            index = self.index(folder.name)
            for m in index['evaluations']:
                if (m.get('schema_version') != 1 or m.get('symbol') != folder.name
                        or m.get('status') not in {'in_progress', 'historical', 'accepted'}
                        or self.path(folder.name, m['run_id'], 'manifest.json').parent.name != m['run_id']):
                    raise ValueError('Invalid evaluation manifest')
                if m['status'] == 'accepted' and set(m.get('components', {})) != COMPONENTS:
                    raise ValueError('Incomplete accepted component references')
                for path, receipt in m['files'].items():
                    if receipt.get('role') not in ROLES or receipt.get('path') != path:
                        raise ValueError('Invalid artifact receipt')
                    self.read(folder.name, m['run_id'], path)
                if m['status'] == 'accepted':
                    for role, ref in m['components'].items():
                        _, file = self.read(folder.name, ref['run_id'], ref['path'])
                        if file['role'] != role or file['sha256'] != ref['sha256']:
                            raise ValueError('Invalid accepted component reference')
