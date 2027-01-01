# Backup and restore

This guide describes backup behavior in releases containing PR #200. The earlier
512 MiB compressed and 2 GiB expanded limits in the pinned
[evaluation archive guide](evaluation-archive.md#backup-and-restore) describe older
releases. That guide is retained byte for byte because offline Work-reference
inventories inspect its exact historical text. Use this guide for current backup
limits and operation.

## Export a backup

Open **Backup & Restore**, choose whether to include the environment file, and
click **Download Backup**. The version 2 ZIP includes the main SQLite snapshot,
operations SQLite snapshot if present, managed evaluation files, manifests and
indexes, and a SHA256/size inventory. Including `.env` also includes the portable
tunnel identity when available. Store backups containing secrets securely.

Export requires the in-app AI worker to be idle and exclusive HTTP maintenance
admission. It builds the ZIP in a private temporary file, verifies the archive
and accepted-version lineage, and sends bounded 1 MiB reads. The compressed cap
is enforced as the ZIP is written, including its metadata.

Supported browsers stream directly to a chosen file. Other browsers use the
native download manager. Neither path builds the entire ZIP as a JavaScript
Blob. The streamed path checks for a ZIP response with a body before opening the
destination; failed transfers abort that destination. A native download request
does not prove completion: check the browser's download result. An interrupted
download cannot be used as a backup.

## Shared export and restore limits

| Resource | Limit |
| --- | ---: |
| Compressed ZIP | 8 GiB |
| Expanded contents, including the manifest | 32 GiB |
| ZIP entries, including the manifest | 50,000 |
| Package manifest | 16 MiB |
| HTTP copy buffer | 1 MiB |

ZIP64 is supported. Existing version 1/2 backups remain compatible. The restoring
computer needs this update for larger packages. The MCP bridge retains its
smaller transport limits; use the local **Backup & Restore** screen for large
packages.

Allow sufficient free space in the OS temporary directory for the ZIP and the
export's staged snapshots/archive. Restore also needs room under `backups` for
the extracted files and the retained pre-restore safety copy. Temporary ZIP files
close on success, validation failure, I/O failure and client disconnect.

Upload and download socket operations have a 60-second timeout; total transfer
duration may exceed that. A timed-out upload returns HTTP 408 before installation
starts. A timed-out download closes without appending an error document to the
partial ZIP.

## Restore a backup

Pause paper execution and reconcile or cancel owned orders before restoring.
Choose the ZIP in **Backup & Restore**, choose whether to restore its `.env`,
and click **Restore Backup**. Confirm the replacement only when ready to replace
the current database, review history and evaluation files.

The browser uploads the selected File directly. The server receives the declared
upload in bounded 1 MiB reads into a private temporary file. It validates the full
package, file checksums, SQLite integrity, archive contents and accepted-version
lineage before replacement. An archive for a deleted historical analysis is
retained with a warning and cannot supply current coverage.

Restore retains a pre-restore safety folder and a durable rollback marker. A
failed installation rolls back; a process crash is rolled back at next server
startup. Leave the app stopped while manually inspecting safety copies.

Restored in-app jobs become interrupted. Unfinished Work runs require
`action: reconcile_restore` with the expected revision, a reason and
`worker_stopped: true` after verifying files, version pins and actual host worker
status. Blocked stages retain their original retry/invalidation rules. Paper
execution remains paused for broker reconciliation and explicit enabling.

Legacy backups preserve the existing local journal/archive and display a warning
that those items were absent and need reconciliation against the restored
analyses. They cannot recover missing artifacts or missing old-PC journals.
Files that remain only in ChatGPT need importing before BakingMoney's backup can
protect them.

## Compatibility checks

The historical archive guide, source inventories, coverage maps and independent
comparison pins remain unchanged by the backup feature. Check both the backup
regressions and the offline inventory suites before merging:

```text
python -B -X utf8 -S -m unittest test_work_reference test_role_materials test_reading_order
python -B -X utf8 -S -m maintenance.work_reference.build
python -B -X utf8 -S -m maintenance.reading_order.check
python -m unittest test_backup_streaming test_evaluation_backup test_backup_restore test_evaluation_archive_http
node --test test_backup_streaming_ui.js
```

The reading-order command retains a new private inspection directory. Its
contents are engineering fixtures, not a live review or evidence of an approved
reader pilot. Optional large-package validation is documented in
`test_backup_streaming.py` and uses only synthetic temporary files.
