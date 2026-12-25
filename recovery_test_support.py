"""Synthetic canonical file identities; no production company/model fixtures."""
import base64
import hashlib
from economic_review import METHOD_FILES


def methods(root):
    hashes={};refs=[]
    for name in sorted(METHOD_FILES):
        raw=('Synthetic method fixture: '+name+'\n').encode()
        (root/name).write_bytes(raw)
        sha=hashlib.sha256(raw).hexdigest();hashes[name]=sha
        refs.append(dict(path=name,sha256=sha,bytes=len(raw)))
    return hashes,refs


def upload_methods(root, refs, request, prefix):
    for pin in refs:
        raw=(root/pin['path']).read_bytes()
        request(prefix+'/files',dict(path=pin['path'],sha256=pin['sha256'],total_bytes=len(raw),offset=0,
            content_base64=base64.b64encode(raw).decode()))
