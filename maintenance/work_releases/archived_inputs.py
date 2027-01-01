"""Read exact, run-local originals. Never extract, search by content or repair an archive."""
from copy import copy
import io
import stat
import zipfile
import zlib

from evaluation_archive import ROLES, token, upload_name
from review_preparation import _json, _pin
from review_proposal import journal_originals
from review_recovery import check_archive_identity, same_binding
from review_workflow import receipt


MAX_BYTES = 16 * 1024 * 1024
MAX_MEMBERS = 2048


def _regular(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or info.st_size > MAX_BYTES):
        raise ValueError('Require a bounded regular archive file without aliases')


def _members(raw):
    """Check all names, types and bounds first. No nested lookup or recursive ZIPs."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries = z.infolist()
            if (not 0 < len(entries) <= MAX_MEMBERS
                    or sum(e.file_size for e in entries) > 4 * MAX_BYTES):
                raise ValueError('Unsupported checkpoint size')
            names = set()
            for e in entries:
                name = e.orig_filename
                for part in name.split('/'):
                    token(part)
                if (len(name) > 240 or e.filename != name or name.casefold() in names
                        or e.flag_bits & ~0x800 or e.file_size > MAX_BYTES
                        or e.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                        or stat.S_IFMT(e.external_attr >> 16) not in (0, stat.S_IFREG)
                        or e.external_attr & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_DIRECTORY)):
                    raise ValueError('Unsafe or ambiguous checkpoint member')
                names.add(name.casefold())
            flat = {}
            for e in entries:
                parts = e.filename.split('/')
                if any('/'.join(parts[:i]).casefold() in names for i in range(1, len(parts))):
                    raise ValueError('Conflicting checkpoint path')
                # ZipExtFile truncates at the declared size before checking CRC.
                # Give it one extra byte so a valid prefix cannot hide a suffix.
                probe = copy(e)
                probe.file_size += 1
                with z.open(probe) as stream:
                    data = stream.read(probe.file_size)
                if len(data) != e.file_size:
                    raise ValueError('Incomplete checkpoint member')
                if len(parts) == 1:
                    flat[e.filename] = data
            return flat
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError) as exc:
        raise ValueError('Invalid checkpoint ZIP') from exc


class ArchivedInputs:
    def __init__(self, archive, run, bundle):
        self.archive, self.run = archive, run
        self.folder = (token(run['symbol']), token(run['id']))
        self.manifest = self._manifest()
        check_archive_identity(run, self.manifest)
        if type(self.manifest['base_version_id']) is not int:
            raise ValueError('Invalid historical base')
        self.files = self.manifest['files']
        self.names = {}
        self.members = {}
        self.zipped = {}
        for name in self.files:
            self._reserve(name)
        self.recorded = {}
        for original in journal_originals(run):
            pin = receipt(original)
            self._reserve(pin['path'])
            if self.recorded.setdefault(pin['path'], pin) != pin:
                raise ValueError('Conflicting journal receipts')
        if bundle is not None:
            name = receipt(bundle)['path']
            if (not name.endswith('.zip') or self.files.get(name, {}).get('role') != 'audit'
                    or self.recorded.get(name) != bundle or self.registered(name) != bundle):
                raise ValueError('Require an exact registered audit ZIP receipt')
            self.zipped = _members(self.direct(bundle))
            for path in self.zipped:
                self._reserve(path)

    def _reserve(self, name):
        if self.names.setdefault(token(name).casefold(), name) != name:
            raise ValueError('Archive paths conflict ignoring case')

    def _manifest(self):
        path = self.archive.path(*self.folder, 'manifest.json')
        for folder in (path.parent, path.parent.parent, self.archive.root):
            if getattr(folder.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError('Linked archive directory')
        _regular(path)
        return _json(path.read_bytes())

    def check_unchanged(self):
        if not same_binding(self._manifest(), self.manifest):
            raise ValueError('Archive manifest changed during inspection')

    def registered(self, name):
        item = self.files.get(upload_name(name))
        if not item or item.get('path') != name or item.get('role') not in ROLES:
            raise ValueError('Missing or conflicting archive registration')
        return receipt({k: item[k] for k in ('path', 'bytes', 'sha256')})

    def get(self, symbol, run_id):
        if (symbol, run_id) != self.folder:
            raise ValueError('Different historical archive')
        return self.manifest

    def read(self, symbol, run_id, name):
        """The policy reader can only access directly registered originals."""
        self.get(symbol, run_id)
        return self.direct(self.registered(name)), self.files[name]

    def direct(self, pin):
        name = pin['path']
        if self.registered(name) != pin or self.recorded.get(name, pin) != pin:
            raise ValueError('Conflicting registered receipt')
        path = self.archive.path(*self.folder, name)
        _regular(path)
        # Bind every read to the same manifest, rechecked at the end.
        with path.open('rb') as f:
            raw = f.read(min(MAX_BYTES, pin['bytes']) + 1)
        if _pin(name, raw) != pin:
            raise ValueError('Damaged direct original')
        if name in self.zipped and self.zipped[name] != raw:
            raise ValueError('Conflicting flat and checkpoint originals')
        return raw

    def resolve(self, pin):
        name = upload_name(receipt(pin)['path'])
        self._reserve(name)
        if name in self.files:
            return self.direct(pin)
        if name in self.recorded or self.archive.path(*self.folder, name).exists():
            raise ValueError('Checkpoint cannot replace a direct journal original or loose file')
        raw = self.zipped.get(name)
        if raw is None or _pin(name, raw) != pin:
            raise ValueError('Missing or conflicting member receipt')
        self.members[name] = pin
        return raw
