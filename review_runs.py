"""Durable progress for external Work agents; never launches or cancels them."""
import hashlib
import json
import re
import sqlite3
import time
import uuid
from database_monitoring import connect as monitored_connect
from database_monitoring import READ_ONLY_REQUEST
from contextlib import contextmanager, nullcontext
from evaluation_archive import LOCK as ARCHIVE_LOCK
from pathlib import Path, PurePosixPath
from review_workflow import (HOST_MILESTONES, workflow, record_activity, preserve_attempts,
                             stage_node_id, record_measurement, phase_running_intervals)
STAGES = {'evidence_assembler': [], 'omission_auditor': [], 'evidence_verifier': ['evidence_assembler', 'omission_auditor'], 'evidence_preflight': ['evidence_verifier'], **{k: ['evidence_preflight'] for k in ('variable_evidence', 'variable_challenger', 'variable_impact')}, 'lead': ['variable_evidence', 'variable_challenger', 'variable_impact'], 'variables_preflight': ['lead'], **{'scenario_' + k: ['variables_preflight'] for k in 'abcde'}, 'scenario_validation': ['scenario_' + k for k in 'abcde'], 'save': ['scenario_validation'], 'readback': ['save']}
TERMINAL = {'completed', 'cancelled'}

class RunConflict(ValueError):
    pass

def valid_hash(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None

def relative_artifact(value):
    if not isinstance(value, str) or not value or '\\' in value or (':' in value):
        raise ValueError('Artifact path must be relative and use forward slashes')
    p = PurePosixPath(value)
    if p.is_absolute() or '..' in p.parts or value == '.':
        raise ValueError('Artifact escapes the run directory')
    return value

class ReviewRunStore:

    def __init__(self, db_path, clock=time.time, archive=None, unsaved_validator=None, base_validator=None,
                 preview_validator=None, readback_validator=None, targeted_baseline=None):
        self.db_path = str(db_path)
        self.clock = clock
        self.archive = archive
        self.unsaved_validator = unsaved_validator
        self.base_validator = base_validator
        self.preview_validator = preview_validator
        self.readback_validator = readback_validator
        self.targeted_baseline = targeted_baseline
        if READ_ONLY_REQUEST.get():
            return  # The LAN reader never initializes or migrates schemas.
        with self.connect() as c:
            c.execute('CREATE TABLE IF NOT EXISTS work_review_stop_approvals(run_id TEXT,lease_id TEXT,data TEXT NOT NULL,PRIMARY KEY(run_id,lease_id))')
            c.executescript('\n   CREATE TABLE IF NOT EXISTS work_review_runs(id TEXT PRIMARY KEY,symbol TEXT NOT NULL,\n     terminal INTEGER NOT NULL,updated REAL NOT NULL,data TEXT NOT NULL);\n   CREATE UNIQUE INDEX IF NOT EXISTS work_review_one_active_symbol\n     ON work_review_runs(symbol) WHERE terminal=0;\n   CREATE TABLE IF NOT EXISTS work_review_events(run_id TEXT,event_id TEXT,digest TEXT,\n     revision INTEGER,data TEXT,PRIMARY KEY(run_id,event_id));\n   ')

    @contextmanager
    def connect(self):
        c = monitored_connect(self.db_path, timeout=2, label='operations')
        try:
            with c:
                yield c
        finally:
            c.close()

    def _prepare_run(self, symbol, base_version_id, input_hashes, run_id=None, save_required=True, warning_seconds=180, blocked_seconds=300,
               review_kind='full', parent_run_id=None, *, supervised=False):
        if not isinstance(symbol, str) or not re.fullmatch('[A-Za-z0-9._-]{1,30}', symbol):
            raise ValueError('Invalid symbol')
        if type(base_version_id) is not int or base_version_id <= 0:
            raise ValueError('Pinned base_version_id required')
        if review_kind not in {'full', 'challenge'}:
            raise ValueError('review_kind must be full or challenge')
        if parent_run_id is not None:
            if not isinstance(parent_run_id,str) or not re.fullmatch('[A-Za-z0-9_-]{1,100}',parent_run_id):
                raise ValueError('Invalid parent review ID')
            try: parent = self.get(parent_run_id)
            except (KeyError, TypeError): raise ValueError('Parent review not found')
            if parent['symbol'] != symbol.upper():
                raise ValueError('Parent review must belong to the same company')
            if parent.get('targeted') and review_kind == 'full':
                raise RunConflict('A targeted review cannot become the parent of a full re-evaluation')
        if not isinstance(input_hashes, dict) or not input_hashes or (not all((valid_hash(v) for v in input_hashes.values()))):
            raise ValueError('Pinned input_hashes required')
        if type(save_required) is not bool or not (type(warning_seconds) is int and type(blocked_seconds) is int and (10 <= warning_seconds < blocked_seconds <= 86400)):
            raise ValueError('Invalid progress thresholds or save intent')
        run_id = run_id or str(uuid.uuid4())
        if not isinstance(run_id, str) or not re.fullmatch('[A-Za-z0-9_-]{1,100}', run_id):
            raise ValueError('Invalid run ID')
        now = self.clock()
        r = {'id': run_id, 'symbol': symbol.upper(), 'base_version_id': base_version_id, 'input_hashes': input_hashes, 'save_required': save_required, 'revision': 0, 'created_at': now, 'updated_at': now, 'status': 'running', 'warning_seconds': warning_seconds, 'blocked_seconds': blocked_seconds, 'stages': {k: {'status': 'pending', 'attempt': 0} for k in STAGES}}
        r.update(review_kind=review_kind, parent_run_id=parent_run_id)
        if type(supervised) is not bool:
            raise ValueError('supervised must be boolean')
        if supervised:
            from work_supervisor import VERSION, supporting_hashes
            if review_kind == 'challenge' and save_required:
                raise ValueError('Challenge proposals require read-only review')
            r['supervisor_version'] = VERSION
            r['supporting_hashes'] = supporting_hashes()
        return r

    def check_archive_slot(self, connection, run, *, replacing_supervised=False):
        """Check archive compatibility before claiming a company or abandoning its journal."""
        from evaluation_archive import token
        from review_recovery import check_archive_identity
        supervised = bool(run.get('supervisor_version'))
        from review_releases import check_admission
        # Both ordinary creation and authorized replacement use this admission check.
        check_admission(run)

        symbol, run_id = run['symbol'], run['id']
        if connection.execute("""SELECT 1 FROM work_review_runs
                WHERE symbol=? AND id=? COLLATE NOCASE
                  AND (? OR json_extract(data, '$.supervisor_version') IS NOT NULL) LIMIT 1""",
                (symbol, run_id, supervised or replacing_supervised)).fetchone():
            raise RunConflict('Choose a distinct archive run ID ignoring case')
        if not (supervised or replacing_supervised):
            return
        token(symbol)
        token(run_id)
        if not self.archive:
            return
        self.archive.check_run_name(symbol, run_id)
        try:
            manifest = self.archive.get(symbol, run_id)
        except KeyError:
            return  # The coordinator may create the archive after the journal.
        check_archive_identity(run, manifest)
        if manifest['status'] != 'in_progress' or manifest.get('historical'):
            raise RunConflict('A new review requires a writable archive')
        if supervised:
            from work_supervisor import check_existing_documents
            check_existing_documents(self.archive, run, manifest)

    def create(self, symbol, base_version_id, input_hashes, run_id=None, save_required=True, warning_seconds=180, blocked_seconds=300,
               review_kind='full', parent_run_id=None, supervised=False, targeted=None, full_intent=None, fresh=None):
        from targeted_review import admit
        if fresh is not None and (not run_id or targeted is not None):
            raise RunConflict('Require a stable fresh run ID and separate full intent')
        if targeted is not None and not run_id:
            raise ValueError('Require a stable targeted run ID')
        r = self._prepare_run(symbol, base_version_id, input_hashes, run_id, save_required, warning_seconds,
                              blocked_seconds, review_kind, parent_run_id, supervised=supervised)
        run_id = r['id']; now = r['created_at']
        # Serialize new supervised journals with archive creation in either order.
        with ARCHIVE_LOCK if supervised else nullcontext(), self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            old = c.execute('SELECT data FROM work_review_runs WHERE id=?', (run_id,)).fetchone()
            if old:
                data = json.loads(old[0])
                if any((data[k] != r[k] for k in ('symbol', 'base_version_id', 'input_hashes', 'save_required', 'warning_seconds', 'blocked_seconds'))):
                    raise RunConflict('Run ID already belongs to a different request')
                from review_recovery import same_binding
                if (data.get('supervisor_version') != r.get('supervisor_version') or data.get('review_kind', 'full') != review_kind
                        or data.get('parent_run_id') != parent_run_id or not same_binding(data.get('targeted'), targeted)
                        or not same_binding(data.get('fresh'), fresh)
                        or not same_binding(data.get('full_intent'), full_intent)):
                    raise RunConflict('Run ID already belongs to a different request')
                return self.get(run_id)
            admit(self, c, r, targeted, full_intent)
            if fresh is not None:
                import fresh_review
                fresh_review.admit(self, r, fresh)
            self.check_archive_slot(c, r)
            try:
                c.execute('INSERT INTO work_review_runs VALUES(?,?,?,?,?)', (run_id, r['symbol'], 0, now, json.dumps(r)))
            except sqlite3.IntegrityError as e:
                raise RunConflict('A review for this company is active; resume or close it') from e
        return self.get(run_id)

    def _snapshot(self, r, include_workflow=True, observed_at=None):
        # Frozen versions are selected individually, never duplicated in status/list responses.
        r = json.loads(json.dumps({k: v for k, v in r.items() if k != 'saved_version_views'}))
        now = self.clock() if observed_at is None else observed_at
        end = r.get('finished_at')
        if r['status'] == 'completed' and end is None:
            # Old journals already recorded the final analytical stage's end.
            final = 'readback' if r['save_required'] else 'scenario_validation'
            end = r['stages'].get(final, {}).get('finished_at')
        r['elapsed_seconds'] = (None if r['status'] in TERMINAL and end is None else
                                max(0, (end if end is not None else now) - r['created_at']))
        for s in r['stages'].values():
            if s['status'] == 'running':
                age = max(0, now - s['progress_at'])
                s['no_progress_seconds'] = age
                s['health'] = 'blocked' if age >= r['blocked_seconds'] else 'warning' if age >= r['warning_seconds'] else 'ok'
            else:
                s['health'] = s['status']
        if r.get('restore_reconciliation_required'):
            r['status'] = 'blocked'
        elif r['status'] not in TERMINAL:
            states = [s['health'] for s in r['stages'].values()]
            open_blockers = any(b['status'] in {'open','amendment_started'} for b in r.get('blockers', {}).values())
            r['status'] = 'failed' if 'failed' in states else 'blocked' if 'blocked' in states or open_blockers else 'running'
        from review_execution import execution_state
        r.update(execution_state(r, now, end, STAGES, self._closed_activity_updates(r)))
        from review_presentation import presentation, node_presentation
        from review_execution import lifecycle_events, runtime_accounting
        with self.connect() as connection:
            events = lifecycle_events(connection, r)
            if r.get('supervisor_version'):
                waiting = [s for s in r['stages'].values() if s.get('reservation', {}).get('phase') == 'reserved']
                if waiting:
                    from review_reservations import approved_stops
                    approved = approved_stops(connection, r['id'])
                    for state in waiting:
                        if state['lease_id'] in approved:
                            state['reservation']['release_approved'] = True
        if r.get('targeted'):
            import targeted_review
            if r['status'] not in TERMINAL:
                try:
                    targeted_review.check_current(self, r)
                except (KeyError, OSError, ValueError, sqlite3.Error) as exc:
                    r['targeted_error'] = str(exc)
            r['routing'] = targeted_review.status(r)
        if r.get('fresh'):
            import fresh_review
            if r['status'] not in TERMINAL and r['stages']['save']['status'] == 'pending' and r.get('fresh_policy'):
                try:
                    fresh_review.current(self, r)
                except (KeyError, OSError, ValueError, sqlite3.Error) as exc:
                    r['fresh_error'] = str(exc)
            r['routing'] = fresh_review.status(r)
        r.update(presentation(r, end if end is not None else now, STAGES, events))
        r.update(runtime_accounting(r, now, end, r, events))
        # Plan from the durable hold before projecting display-only boundary status.
        if r.get('supervisor_version') and set(STAGES) == set(r['stages']):
            from work_supervisor import plan
            r['supervision'] = plan(r, now)
        from review_infrastructure import projection
        r.update(projection(r, end if end is not None else now))
        if include_workflow:
            from review_baseline import execution_baseline
            r['workflow'] = workflow(r, STAGES)
            r['workflow']['execution_baseline'] = execution_baseline(r, STAGES)
            from review_coordinator import coordinator_summary
            r['workflow']['coordinator'] = coordinator_summary(r, events, end if end is not None else now)
            validation_phases = set(r.get('validation_phase_ids', ()))
            for node in r['workflow']['nodes']:
                node_end = node.get('finished_at')
                if node.get('historical'):
                    if node_end is None: node_end = node.get('retired_at')
                    if node['status'] in {'running', 'blocked', 'pending'}:
                        # Superseding a trace is not proof of worker completion/cancellation.
                        node['recorded_status'] = node['status']
                        node['status'] = 'superseded'
                    node['health'] = node['status']
                else:
                    if node_end is None:
                        node_end = end if end is not None else (None if r['status'] in TERMINAL else now)
                if node.get('origin') == 'stage' and node.get('stage') == 'scenario_validation':
                    node_end = node.get('proposal', {}).get('reconciliation', {}).get('blocked_at', node_end)
                node['elapsed_seconds'] = (None if node_end is None or
                    (node.get('started_at') is not None and node['started_at'] > node_end) or
                    ((node.get('phase') or node.get('historical')) and 'started_at' not in node) else
                    max(0, node_end - node.get('started_at', node_end)))
                if node['id'] in validation_phases:
                    spans = phase_running_intervals(node, observed_at=node_end)
                    node['phase_running_seconds'] = sum(b - a for a, b in spans) if spans else None
                if node['status'] == 'running' and not node.get('historical'):
                    age = max(0, now - node.get('progress_at', now))
                    node['health'] = 'blocked' if age >= r['blocked_seconds'] else 'warning' if age >= r['warning_seconds'] else 'ok'
                node['presentation_status'] = node_presentation(node, r, end if end is not None else now)
        else:
            r.pop('workflow', None)
        return r

    def _closed_activity_updates(self, run):
        from review_execution import closed_activity_updates
        with self.connect() as connection:
            return closed_activity_updates(connection, run)

    def _remember_saved_view(self, run, now):
        save = run['stages'].get('save', {})
        if save.get('status') != 'completed' or not save.get('saved_version_id'):
            return
        frozen = {k: v for k, v in run.items() if k not in {'saved_version_views', 'workflow', 'events'}}
        # Copy before invalidation changes pins, retires invocations or clears stage receipts.
        frozen = json.loads(json.dumps(frozen))
        run.setdefault('saved_version_views', {})[str(save['saved_version_id'])] = dict(
            captured_at=now, run=frozen)

    def _version_snapshot(self, run, version_id, include_workflow):
        if run['stages'].get('save', {}).get('saved_version_id') == version_id:
            return self._snapshot(run, include_workflow)
        frozen = run.get('saved_version_views', {}).get(str(version_id))
        if frozen:
            result = self._snapshot(frozen['run'], include_workflow, frozen['captured_at'])
        else:
            # Pre-snapshot journals retain a trustworthy receipt, but not a full prior graph.
            save = next(x['state'] for x in reversed(run.get('stage_history', []))
                        if x['stage'] == 'save' and x['state'].get('saved_version_id') == version_id)
            retained = {k: run[k] for k in ('id', 'symbol', 'base_version_id', 'save_required',
                        'revision', 'created_at', 'updated_at', 'warning_seconds', 'blocked_seconds')}
            retained.update(stages={'save': save}, input_hashes={}, status='historical')
            result = self._snapshot(retained, False, save.get('finished_at'))
            # A retained save receipt cannot establish the missing execution origin.
            result.update(execution_started_at=None, execution_elapsed_seconds=None)
            if include_workflow:
                node = dict(result['stages']['save'], id=stage_node_id('save', save), label='Save',
                            stage='save', kind='system', origin='stage', inputs=[],
                            elapsed_seconds=max(0, save.get('finished_at', 0) - save.get('started_at', 0)))
                result['workflow'] = dict(nodes=[node], edges=[], historical_gaps=True)
        result['status'] = 'historical'
        result['execution_status'] = 'historical'
        result.update(presentation_status='historical', presentation_label='Historical',
                      execution_clock_running=False, active_work_count=0, progress_warning_nodes=[])
        result['version_view'] = dict(saved_version_id=version_id, historical=True,
                                      snapshot_available=bool(frozen))
        return result

    def get(self, run_id):
        if READ_ONLY_REQUEST.get() and not Path(self.db_path).is_file():
            raise KeyError('Review run not found')
        with self.connect() as c:
            row = c.execute('SELECT data FROM work_review_runs WHERE id=?', (run_id,)).fetchone()
            if not row:
                raise KeyError('Review run not found')
            r = self._snapshot(json.loads(row[0]))
            r['events'] = [json.loads(x[0]) for x in c.execute('SELECT data FROM work_review_events WHERE run_id=? ORDER BY revision DESC LIMIT 100', (run_id,))][::-1]
        return r

    def list(self, symbol=None, version_id=None, status=None, limit=30, include_workflow=False, summary=False):
        if READ_ONLY_REQUEST.get() and not Path(self.db_path).is_file():
            return []
        if version_id is not None and (type(version_id) is not int or version_id <= 0):
            raise ValueError('Invalid version ID')
        if status not in {None, 'active'} or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Use status=active and a limit between 1 and 100')
        conditions, params = [], []
        if symbol:
            conditions.append('symbol=?')
            params.append(symbol.upper())
        if version_id is not None:
            conditions.append("""(json_extract(data, '$.stages.save.saved_version_id')=? OR EXISTS (
                SELECT 1 FROM json_each(data, '$.stage_history') AS history
                WHERE json_extract(history.value, '$.stage')='save'
                AND json_extract(history.value, '$.state.saved_version_id')=?))""")
            params.extend((version_id, version_id))
        if status == 'active':
            conditions.append('terminal=0')
        params.append(limit)
        with self.connect() as c:
            if READ_ONLY_REQUEST.get() and not c.execute("SELECT 1 FROM sqlite_master WHERE name='work_review_runs' AND type='table'").fetchone():
                return []
            rows = c.execute('SELECT data FROM work_review_runs ' + ('WHERE ' + ' AND '.join(conditions) + ' ' if conditions else '') + 'ORDER BY updated DESC LIMIT ?', params).fetchall()
        results = [self._version_snapshot(json.loads(x[0]), version_id, include_workflow)
                   if version_id is not None else self._snapshot(json.loads(x[0]), include_workflow) for x in rows]
        if summary:
            return [{**{key: r.get(key) for key in ('id','symbol','base_version_id','review_kind','parent_run_id',
                        'status','review_outcome','created_at','updated_at','finished_at','elapsed_seconds',
                        'execution_status','execution_started_at','execution_elapsed_seconds','abandonment','replaces_run_id',
                        'presentation_status','presentation_label','unresolved_blockers','active_work_count',
                        'progress_warning_nodes','total_elapsed_seconds','execution_time_quality','execution_time_note',
                        'execution_excluded_seconds','execution_clock_running','infrastructure_recovery')},
                     **({key: r[key] for key in ('validation_context', 'routing', 'full_intent') if key in r}),
                     'saved_version_id': r['stages'].get('save', {}).get('saved_version_id')} for r in results]
        return results

    def update(self, run_id, event):
        # A contract claim and an archive upload cannot pass each other between
        # ownership validation and commit. Always acquire archive before SQLite.
        with ARCHIVE_LOCK if self.archive is not None else nullcontext():
            return self._update(run_id,event)

    def operator_decision(self, run_id, event):
        # Local administrator command only. Never copy a transport flag here.
        with ARCHIVE_LOCK:
            return self._update(run_id, event, local=True)

    def _update(self, run_id, event, *, local=False):
        if not isinstance(event, dict):
            raise ValueError('Event must be an object')
        local_action = event.get('action') in ('decide_proposal', 'observe_terminal')
        if local_action != local:
            raise RunConflict('Operator decisions require the local administration command')
        event_id = event.get('event_id') or str(uuid.uuid4())
        if not isinstance(event_id, str) or len(event_id) > 100:
            raise ValueError('Invalid event ID')
        fingerprint = hashlib.sha256(json.dumps(event, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute('SELECT data FROM work_review_runs WHERE id=?', (run_id,)).fetchone()
            if not row:
                raise KeyError('Review run not found')
            replay = c.execute('SELECT digest FROM work_review_events WHERE run_id=? AND event_id=?', (run_id, event_id)).fetchone()
            if replay:
                if replay[0] != fingerprint:
                    raise RunConflict('Event ID reused with different content')
                return self.get(run_id)
            r = json.loads(row[0])
            now = self.clock()
            if type(event.get('expected_revision')) is not int or event['expected_revision'] != r['revision']:
                raise RunConflict('Revision changed; refresh before updating')
            if r['status'] in TERMINAL and event.get('action') not in {'activity', 'measurement', 'recovery_dispatch_receipt', 'correction_dispatch_receipt'}:
                raise RunConflict('Review is closed')
            action = event.get('action')
            if isinstance(action, str) and action.startswith('adopt_') and ('revision' in event or 'at' in event):
                # The writer supplies these after fingerprinting the request. Overwriting
                # client values would make the immutable adoption unverifiable.
                raise ValueError('Adoption time and resulting revision are server-assigned')
            # Validate new claims in both journal formats. Exact replay, observation
            # and late host acknowledgements must stay available during a hold.
            if action in ('recovery_dispatch', 'correction_dispatch') or (r.get('supervisor_version') and (
                    action in ('prepare_assignment', 'activate', 'recover_output', 'recover_legacy_output')
                    or (action == 'start' and event.get('stage') in ('scenario_validation', 'save'))
                    or (local and action == 'decide_proposal' and event.get('outcome') == 'approve'))):
                from review_release_history import check_execution
                check_execution(c, self.archive, r)
            if r.get('supervisor_version'):
                from work_supervisor import before
                if event.get('action') == 'activate':
                    # Local stop approval uses this database without advancing the
                    # journal revision. Recheck it under the same writer lock.
                    from review_reservations import approved_stops
                    lease = event.get('lease_id')
                    if isinstance(lease, str) and lease in approved_stops(c, run_id):
                        raise RunConflict('Waiting worker stopped. Complete the approved release before reassignment')
                if r.get('targeted'):
                    import targeted_review
                    targeted_review.guard(self, r, event)
                if r.get('fresh'):
                    import fresh_review
                    fresh_review.guard(self, r, event)
                before(self, r, event)
            if local:
                if not r.get('supervisor_version') or r.get('restore_reconciliation_required'):
                    raise RunConflict('A current supervised run is required')
                from review_proposal import local_decision
                local_decision(self, r, event, now)
            else:
                self._transition(r, event, now, journal=c)
                if event['action'] in {'adopt_recovery_policy', 'adopt_economic_contract'}:
                    from review_releases import check_policy_pair
                    check_policy_pair(r)
                if r.get('supervisor_version') and event['action'] in {
                        'adopt_recovery_policy', 'adopt_evidence_correction', 'adopt_economic_contract',
                        'adopt_verifier_dispatch', 'evidence_amendment', 'correction_candidate'}:
                    # Reject unusable shared inputs before committing immutable pins or retiring work.
                    from work_supervisor import check_mandatory_dependencies
                    check_mandatory_dependencies(self.archive, r, event['action'])
                    if r.get('fresh'):
                        from fresh_inputs import check_shared_inputs
                        check_shared_inputs(self.archive, r, fresh_review.current(self, r))
                        if event['action'] in {'evidence_amendment', 'correction_candidate'}:
                            fresh_review.retire_discovery(r, event, now)
            if (r.get('supervisor_version') and event['action'] in {
                    'recover_output', 'retry', 'invalidate', 'cancel', 'evidence_amendment',
                    'adopt_economic_contract', 'reconcile_save', 'reconcile_readback'}
                    and isinstance(event.get('host_stops'), dict)):
                # The full journal is rechecked at approval, including earlier
                # validator stops. Never record unrelated, unverified receipts.
                from review_correction import check_stop_map
                check_stop_map(r, event['host_stops'])
            r['revision'] += 1
            r['updated_at'] = now
            record = {**event, 'event_id': event_id, 'at': now, 'revision': r['revision']}
            c.execute('INSERT INTO work_review_events VALUES(?,?,?,?,?)', (run_id, event_id, fingerprint, r['revision'], json.dumps(record)))
            c.execute('UPDATE work_review_runs SET data=?,updated=?,terminal=? WHERE id=?', (json.dumps(r), now, int(r['status'] in TERMINAL), run_id))
        return self.get(run_id)

    def _verify_artifacts(self, run, artifacts, verified=()):
        """Check additional receipts under the same lock as the journal update."""
        if not run.get('supervisor_version') or not artifacts:
            return
        from review_recovery import check_archive_identity, check_file
        if not self.archive:
            raise RunConflict('Managed archive required for supervised artifacts')
        try:
            check_archive_identity(run, self.archive.get(run['symbol'], run['id']))
            for pin in artifacts:
                if pin not in verified:
                    check_file(self.archive, run, pin)
        except (KeyError, OSError, ValueError) as exc:
            raise RunConflict('Restore missing or damaged supervised artifacts first') from exc

    def _transition(self, r, e, now, *, journal=None):
        action = e.get('action')
        if r.get('abandonment'):
            raise RunConflict('Abandoned reviews are immutable; late events cannot publish')
        stage = e.get('stage')
        message = e.get('message', '')
        if not isinstance(message, str) or len(message) > 2000:
            raise ValueError('Invalid progress message')
        if action == 'reconcile_restore':
            if not r.get('restore_reconciliation_required') or not e.get('reason') or e.get('worker_stopped') is not True:
                raise ValueError('Restore reconciliation needs verified artifacts, stopped workers and a reason')
            r['restore_reconciliation_required'] = False
            return
        if r.get('restore_reconciliation_required') and action not in {'cancel', 'recovery_dispatch_receipt', 'correction_dispatch_receipt'}:
            raise RunConflict('Reconcile restored run and artifacts before continuing')
        from review_infrastructure import ACTIONS as INFRA_ACTIONS, transition as infrastructure_transition, guard
        if action in INFRA_ACTIONS:
            infrastructure_transition(self, r, e, now)
            return
        guard(r, e)
        import targeted_review
        import fresh_review
        if action in fresh_review.ACTIONS:
            fresh_review.transition(self, r, e, now)
            return
        if action in targeted_review.ACTIONS:
            targeted_review.transition(self, r, e, now)
            return
        reconciliation = None
        if action == 'reconcile_validation':
            from review_validation_reconciliation import prepare
            from work_supervisor import before
            e, reconciliation = prepare(self, r, e, now, journal)
            before(self, r, e)
            action, message = e['action'], e['message']
        if action in {'reconcile_save', 'reconcile_readback'}:
            from review_proposal import reconcile_commit
            reconcile_commit(self, r, e, now)
            return
        if action in {'prepare_assignment', 'checkpoint_assignment'}:
            if not r.get('supervisor_version'):
                raise ValueError('Supervised events require explicit opt-in at creation')
            from work_supervisor import prepare, checkpoint
            (prepare if action == 'prepare_assignment' else checkpoint)(self, r, e, now)
            return
        from review_correction import ACTIONS as CORRECTION_ACTIONS, transition as correct_evidence, check_gate as correction_gate
        if action in CORRECTION_ACTIONS:
            correct_evidence(self, r, e, now, STAGES)
            return
        if action in {'start', 'reserve', 'activate', 'complete', 'retry', 'invalidate', 'evidence_amendment'}:
            correction_gate(r, stage, action, e)
        from economic_contract_compatibility import ACTION as ECONOMIC_ACTION, transition as adopt_economic_contract
        if action == ECONOMIC_ACTION:
            adopt_economic_contract(self, r, e, now)
            return
        from review_continuation import ACTIONS as CONTINUATION_ACTIONS, transition as continue_review, check_gate, check_budget
        if action in CONTINUATION_ACTIONS:
            continue_review(self, r, e, now, STAGES)
            if action in {'resolve_blocker', 'recovery_dispatch_receipt'}:
                from review_correction import resume_reconciled_hold
                resume_reconciled_hold(self, r, e, now)
            return
        if action in {'start', 'reserve', 'activate', 'complete'}:
            check_gate(r, stage, STAGES)
        if action in {'invalidate','retry','cancel'} and r.get('continuation'):
            from review_continuation import check_host_certainty, descendants
            check_host_certainty(r, None if stage == 'all' or action == 'cancel' else descendants(stage, STAGES))
        if action in {'recover_output','recover_legacy_output'} and r.get('continuation'):
            from review_continuation import check_recovery_gate, check_host_certainty
            check_recovery_gate(r, stage, STAGES, activity_id=e.get('activity_id'))
            check_host_certainty(r, {stage})
        if action == 'invalidate' and stage == 'all' and r.get('continuation'):
            raise RunConflict('Explicit continuation cannot silently change global pins')
        if action == 'recover_legacy_output':
            from legacy_review_recovery import transition
            transition(self,r,e,now)
            return
        from review_reservations import ACTIONS as RESERVATION_ACTIONS, transition as reservation_transition
        if action in RESERVATION_ACTIONS:
            reservation_transition(self,r,e,now,STAGES)
            return
        from review_recovery import ACTIONS, record_output
        if action in ACTIONS:
            record_output(self.archive, r, e, now)
            if action == 'output_bundle' and not e.get('activity_id'):
                from review_correction import observe_bundle
                observe_bundle(self, r, stage, now, STAGES, e)
            if action == 'recover_output' and r.get('continuation') and not e.get('activity_id'):
                from review_continuation import mark_recovery_started
                mark_recovery_started(r, stage)
            return
        if action == 'activity':
            body=e.get('activity',{})
            old=r.get('activities',{}).get(body.get('id'),{}) if isinstance(body,dict) else {}
            if old.get('output_contract') and old['status'] in {'blocked','failed'} and body.get('status') in {'running','completed'}:
                raise RunConflict('Use verified output recovery or a new explicit analytical invocation; do not reset blocked work')
            # A first report may already be blocked. Classify it against the
            # prior timing data, then attach the finding to the persisted node.
            failure = None
            status = body.get('status') if isinstance(body, dict) else None
            if r.get('supervisor_version') and 'failure_kind' in e:
                # Activity patches inherit status just as record_activity does.
                # Never acknowledge a classification that would be discarded.
                status = body.get('status', old.get('status')) if isinstance(body, dict) else None
                if status not in {'blocked', 'failed'}:
                    raise ValueError('Activity failure_kind requires a blocked or failed activity')
            if status in {'blocked','failed'}:
                from review_recovery import record_failure
                prior = dict(old)
                record_failure(prior,dict(e,message=body.get('message','')),now,r)
                failure = prior.get('failure')
            verified = ()
            if old.get('output_contract') and body.get('status')=='completed':
                from review_recovery import read_bundle
                if not self.archive or not old.get('output_bundle'):
                    raise RunConflict('Complete independently verified activity output bundle required')
                bundle=read_bundle(self.archive,r,old.get('stage'),old['output_bundle']['manifest'],old['id'])
                if any(pin not in body.get('artifacts',[]) for pin in bundle['files']):
                    raise ValueError('Activity completion must retain every original bundle artifact')
                verified = bundle['files']
            record_activity(r, e, now, STAGES)
            self._verify_artifacts(r, body.get('artifacts'), verified)
            if failure:
                r['activities'][body['id']]['failure'] = failure
            if not old:
                from economic_contract_compatibility import mark_invocation
                mark_invocation(r, r['activities'][body['id']])
            return
        if action == 'measurement':
            target = record_measurement(r, e, now, STAGES)
            host_time = e['milestone'] in HOST_MILESTONES
            if r.get('supervisor_version') and host_time and e['source'] == 'coordinator_observation':
                raise RunConflict('Host measurement requires an archived execution record')
            if r.get('supervisor_version') and e.get('artifacts'):
                # Store callers also include local tools outside the HTTP validator.
                from review_recovery import check_archive_identity, check_file
                if not self.archive:
                    raise RunConflict('Managed archive required for measurement evidence')
                try:
                    check_archive_identity(r, self.archive.get(r['symbol'], r['id']))
                    if host_time:
                        from work_supervisor import check_host_measurement
                        marker = r['execution_measurements'][target['id']][e['milestone']]
                        marker['host_event_id'] = check_host_measurement(self.archive, r, target, e)
                    elif e['source'] == 'coordinator_observation':
                        for pin in e['artifacts']:
                            check_file(self.archive, r, pin)
                    else:
                        from work_supervisor import check_record
                        check_record(self.archive, r, e['artifacts'], 'measurement receipt', exclude_documents=True)
                except (KeyError, OSError, ValueError) as exc:
                    raise RunConflict('Restore the original measurement evidence before recording it') from exc
            return
        if action == 'challenge_decision':
            if r.get('review_kind') != 'challenge':
                raise ValueError('Challenge decision requires a challenge review')
            decision, reason, ids = e.get('decision'), e.get('reason'), e.get('reviewers')
            if decision not in {'no_change','supplement_only','re_evaluate'} or not isinstance(reason,str) or not reason.strip() or len(reason)>2000:
                raise ValueError('Challenge decision and evidence-backed reason required')
            if not isinstance(ids,list) or len(ids)!=3 or not all(isinstance(x,str) for x in ids) or len(set(ids))!=3:
                raise ValueError('Three completed independent reviewer invocations required')
            reviewers = [r.get('activities',{}).get(id,{}) for id in ids]
            if any(x.get('kind')!='agent' or x.get('status')!='completed' or x.get('historical') or not x.get('artifacts') for x in reviewers) or len({x.get('agent_id') for x in reviewers})!=3 or len({x.get('input_hash') for x in reviewers})!=1:
                raise ValueError('Three completed distinct reviewers on identical inputs required')
            artifacts = e.get('artifacts')
            if not isinstance(artifacts,list) or not artifacts:
                raise ValueError('Challenge disposition artifacts required')
            for a in artifacts:
                if not isinstance(a,dict) or not valid_hash(a.get('sha256')) or type(a.get('bytes')) is not int or a['bytes']<0:
                    raise ValueError('Artifact digest/size required')
                relative_artifact(a.get('path'))
            if r.get('supervisor_version'):
                from work_supervisor import check_challenge_decision
                check_challenge_decision(self, r, reviewers, artifacts, decision)
            record = dict(decision=decision,reason=reason,reviewers=ids,artifacts=artifacts,at=now)
            r.setdefault('challenge_decisions',[]).append(record)
            r['challenge_decision'] = record
            r['review_outcome'] = 're_evaluation_required' if decision=='re_evaluate' else decision
            if decision!='re_evaluate':
                if any(s.get('reservation',{}).get('phase')=='reserved' for s in r['stages'].values()):
                    raise RunConflict('Reconcile waiting reservations before closing a challenge')
                if any(s['status']=='running' for s in r['stages'].values()) or any(a.get('status')=='running' and not a.get('historical') for a in r.get('activities',{}).values()):
                    raise RunConflict('Finish or reconcile running work before closing a challenge')
                r.update(status='completed',finished_at=now)
            return
        if action == 'cancel':
            if not e.get('reason'):
                raise ValueError('Closing needs a reason; this does not cancel external workers')
            r['status'] = 'cancelled'
            r['finished_at'] = now
            return
        if action == 'invalidate' and stage == 'all':
            hashes = e.get('input_hashes')
            if not e.get('reason') or not isinstance(hashes, dict) or not hashes or not all(valid_hash(v) for v in hashes.values()) or hashes == r['input_hashes']:
                raise ValueError('Global invalidation needs genuinely changed input hashes and a reason')
            if any(s.get('reservation',{}).get('phase')=='reserved' for s in r['stages'].values()):
                raise RunConflict('Reconcile waiting reservations explicitly before invalidation')
            from review_reservations import requires_stop
            if any(requires_stop(s) for s in r['stages'].values()) and e.get('worker_stopped') is not True:
                raise RunConflict('Stop all affected workers before changing global inputs')
            from review_releases import check_admission
            check_admission(dict(r, input_hashes=hashes))
            self._remember_saved_view(r, now)
            r['input_hashes'] = hashes
            preserve_attempts(r, list(STAGES), now, retire_all=True)
            from review_reservations import used
            r['stages'] = {k: {'status': 'pending', 'attempt': s['attempt'], 'execution_attempts':used(s)} for k,s in r['stages'].items()}
            return
        if stage not in STAGES:
            raise ValueError('Unknown stage')
        s = r['stages'][stage]
        if action == 'start':
            from review_reservations import AUTHOR_STAGES
            if r.get('continuation') and stage in AUTHOR_STAGES:
                raise RunConflict('Adopted continuation requires reserve/contract/activate for authors')
            if s['status'] != 'pending':
                raise RunConflict('Stage is not pending')
            if any((r['stages'][d]['status'] != 'completed' for d in STAGES[stage])):
                raise RunConflict('Complete predecessor stages first')
            if not valid_hash(e.get('input_hash')) or not isinstance(e.get('agent_id'), str) or (not e['agent_id'].strip()):
                raise ValueError('Real agent_id and input_hash required')
            if s.get('required_input_hash') and s['required_input_hash'] != e['input_hash']:
                raise RunConflict('Start must use the newly pinned stage input')
            from review_reservations import used
            check_budget(r, stage)
            if 'execution_attempts' in s:s['execution_attempts']=used(s)+1
            s.update(status='running', attempt=s['attempt'] + 1, lease_id=str(uuid.uuid4()), agent_id=e['agent_id'], input_hash=e['input_hash'], started_at=now, progress_at=now, heartbeat_at=now, message=message)
            from economic_contract_compatibility import mark_invocation
            mark_invocation(r, s)
        elif action in ('heartbeat', 'progress', 'complete', 'fail', 'block'):
            objection = action == 'block' and e.get('subscription_objection') is True
            late = objection and s['status'] in ('blocked', 'failed')
            if not late and s['status'] != 'running' and not (s['status']=='reserved' and action in {'fail','block'}):
                raise RunConflict('Stage is not running')
            if not e.get('lease_id') or e['lease_id'] != s.get('lease_id'):
                raise RunConflict('Worker lease is missing or obsolete; never publish a superseded output')
            if 'attempt' in e and (e['attempt'] != s['attempt'] or
                                   (r.get('supervisor_version') and type(e['attempt']) is not int)):
                raise RunConflict('Obsolete worker attempt')
            if objection:
                from subscription_evidence import record_objection
                objection_id = record_objection(self.archive, r, e, now)
                if late:
                    # Preserve the earlier failure, its timestamps and its recovery history.
                    return
            s['heartbeat_at'] = now
            if action == 'progress':
                if not message.strip() or message == s.get('message'):
                    raise ValueError('Progress requires a new substantive milestone')
                s.update(progress_at=now, message=message)
            elif action in ('fail', 'block'):
                if not message.strip():
                    raise ValueError('Failure/block needs a reason')
                from review_recovery import record_failure
                record_failure(s,e,now,r)
                if objection:
                    s['failure']['blocker_id'] = objection_id
                s.update(status='failed' if action == 'fail' else 'blocked', message=message, finished_at=now)
            elif action == 'complete':
                if stage == 'evidence_preflight' and r.get('evidence_correction'):
                    from review_correction import validate_preflight
                    validate_preflight(self, r, e.get('artifacts'))
                if stage == 'save' and (type(e.get('saved_version_id')) is not int or not valid_hash(e.get('submission_hash'))):
                    raise ValueError('Save completion requires its version ID and exact submission hash')
                artifacts = e.get('artifacts')
                if not isinstance(artifacts, list) or not artifacts:
                    raise ValueError('Accepted output artifacts required')
                for a in artifacts:
                    if not isinstance(a, dict) or not valid_hash(a.get('sha256')) or type(a.get('bytes')) is not int or (a['bytes'] < 0):
                        raise ValueError('Artifact digest/size required')
                    relative_artifact(a.get('path'))
                verified = ()
                if s.get('output_contract'):
                    from review_recovery import read_bundle
                    if not self.archive or not s.get('output_bundle'):
                        raise RunConflict('Complete independently verified output bundle required before analytical completion')
                    b=read_bundle(self.archive,r,stage,s['output_bundle']['manifest'])
                    if any(pin not in artifacts for pin in b['files']):
                        raise ValueError('Completion must retain every original bundle artifact')
                    verified = b['files']
                    if r.get('supervisor_version'):
                        from work_supervisor import AUTHOR_STAGES, check_peer_dependencies
                        if stage in AUTHOR_STAGES:
                            files = self.archive.get(r['symbol'], r['id'])['files']
                            check_peer_dependencies(self.archive, r, stage, s['output_contract']['dependencies'], files)
                        if stage == 'evidence_verifier' and 'source_captures' in s.get('package', {}):
                            from review_proposal import original_document, verify_verdict
                            verify_verdict(r, s, original_document(r, self.archive, s, 'output'), None)
                if stage not in {'save', 'readback'}:
                    self._verify_artifacts(r, artifacts, verified)
                if s.get('legacy_output_recovery'):
                    from legacy_review_recovery import verify
                    pin=s['legacy_output_recovery']['manifest']
                    b=verify(self.archive,r,stage,pin)
                    if any(p not in artifacts for p in b['files']+[pin]):
                        raise ValueError('Legacy completion must retain every original, companion and manifest')
                if stage == 'scenario_validation' and r.get('supervisor_version'):
                    from review_proposal import capture
                    s['proposal'] = capture(self, r, e, reconciliation=reconciliation)
                if stage in {'save', 'readback'} and r.get('supervisor_version'):
                    # Direct journal calls and reconciliations need the same live readback
                    # under the archive lock as ordinary HTTP completions.
                    from review_recovery import check_file, read_bundle
                    if not self.archive:
                        raise RunConflict('Managed archive required for supervised completion')
                    try:
                        proposal = r['stages']['scenario_validation']['proposal']
                        # The database commit can outlive a partial archive restore.
                        # Recheck the approved preview and the previous save evidence
                        # before closing the journal, even on a reconciliation event.
                        from work_supervisor import check_record
                        check_record(self.archive, r, artifacts, stage + ' receipt')
                        required = [proposal['preview']]
                        if stage == 'readback':
                            saved = r['stages']['save']
                            required.extend(saved['artifacts'])
                            if saved.get('output_bundle'):
                                read_bundle(self.archive, r, 'save', saved['output_bundle']['manifest'])
                        for pin in required:
                            check_file(self.archive, r, pin)
                    except RunConflict:
                        raise
                    except (KeyError, OSError, ValueError) as exc:
                        raise RunConflict('Restore missing or damaged supervised completion artifacts first') from exc
                    if e.get('submission_hash') != proposal['submission_hash']:
                        raise RunConflict('Completion receipt differs from approved submission')
                    if stage == 'readback':
                        if (saved['status'] != 'completed' or type(e.get('saved_version_id')) is not int
                                or e['saved_version_id'] != saved.get('saved_version_id')
                                or e['submission_hash'] != saved.get('submission_hash')):
                            raise RunConflict('Readback must match the committed version and submission')
                s.update(status='completed', artifacts=artifacts, finished_at=now, progress_at=now, message=message)
                if 'saved_version_id' in e:
                    s['saved_version_id'] = e['saved_version_id']
                if 'submission_hash' in e:
                    s['submission_hash'] = e['submission_hash']
                if stage in {'save','readback'} and r.get('supervisor_version'):
                    if not self.readback_validator:
                        raise RunConflict('Actual saved-result verification required')
                    self.readback_validator(r, e.get('saved_version_id'))
        elif action == 'retry':
            if s.get('reservation',{}).get('phase')=='reserved':
                raise RunConflict('Cancel a proven never-activated reservation explicitly; uncertain dispatch must be held')
            if (s.get('output_bundle') or s.get('legacy_output_recovery')) and s.get('failure',{}).get('kind')!='analytical_validation':
                raise RunConflict('Reconcile preserved bundle and resume validation before author retry')
            health = self._snapshot(r)['stages'][stage]['health']
            if s['status'] != 'failed' and health != 'blocked':
                raise RunConflict('Only failed/blocked work can be retried')
            from review_reservations import requires_stop
            if (health == 'blocked' or requires_stop(s)) and e.get('worker_stopped') is not True:
                raise RunConflict('Confirm old worker stopped before retry')
            from review_reservations import used
            check_budget(r, stage)
            if not e.get('reason'):
                raise ValueError('Retry reason required')
            preserve_attempts(r, [stage], now, require_inactive_agents=e.get('worker_stopped') is not True)
            r['stages'][stage] = {'status': 'pending', 'attempt': s['attempt'],
                **({'execution_attempts':used(s)} if 'execution_attempts' in s else {})}
            if r.get('supervisor_version') and s.get('reservation'):
                # Retry the same frozen assignment. A changed input needs invalidation.
                r['stages'][stage]['required_input_hash'] = s['input_hash']
        elif action == 'invalidate':
            if not e.get('reason'):
                raise ValueError('Invalidation reason required')
            if 'input_hashes' in e and e['input_hashes'] != r['input_hashes']:
                raise RunConflict('Global input changes require stage all; narrow invalidation cannot mix generations')
            changed = e.get('new_input_hash')
            if changed is not None and (not valid_hash(changed) or changed == s.get('input_hash')):
                raise ValueError('new_input_hash must identify genuinely changed stage input')
            affected = {stage}
            while True:
                updated = affected | {k for k, deps in STAGES.items() if any((d in affected for d in deps))}
                if updated == affected:
                    break
                affected = updated
            if any(r['stages'][k].get('reservation',{}).get('phase')=='reserved' for k in affected):
                raise RunConflict('Reconcile waiting reservations explicitly before invalidation')
            from review_reservations import requires_stop
            if any(requires_stop(r['stages'][k]) for k in affected) and e.get('worker_stopped') is not True:
                raise RunConflict('Stop affected workers before invalidating')
            self._remember_saved_view(r, now)
            preserve_attempts(r, affected, now, require_inactive_agents=e.get('worker_stopped') is not True)
            for k in affected:
                prior=r['stages'][k]
                from review_reservations import used
                r['stages'][k] = {'status': 'pending', 'attempt': prior['attempt'], 'execution_attempts':used(prior)}
            if changed:
                r['stages'][stage]['required_input_hash'] = changed
            elif r.get('supervisor_version'):
                pinned = s.get('required_input_hash') or (s.get('input_hash') if s.get('reservation') else None)
                if pinned:
                    r['stages'][stage]['required_input_hash'] = pinned
        else:
            raise ValueError('Unknown action')
        if action in {'start', 'progress', 'complete', 'fail', 'block'}:
            s.setdefault('updates', []).append(dict(at=now, status=s['status'], message=message))
        final = 'readback' if r['save_required'] else 'scenario_validation'
        if r['stages'][final]['status'] == 'completed':
            r['status'] = 'completed'
            r['finished_at'] = now
            if not r['save_required']:
                r['review_outcome'] = ('awaiting_approval' if r.get('review_kind')=='challenge' else 'dry_run_complete')
