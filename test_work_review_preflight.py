"""Synthetic inputs only; no models, IB connections or live analysis saves."""
from copy import deepcopy
import importlib
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest import mock

import evidence_provenance as evidence
from agentic_review_provenance import canonical_hash
from test_agent_scenario_submission import evidence_pack, evidence_proof
from review_runs import ReviewRunStore


def candidate():
    pack = evidence_pack()
    proof = evidence_proof(pack)
    return evidence.evidence_verifier_input(
        evidence.evidence_research_input(pack, proof['source_manifest']), pack,
        proof['claims'], proof['agents'][0]['output'], proof['agents'][1]['output'],
        proof['source_manifest'])


class CandidateTests(unittest.TestCase):
    def check(self, value):
        fn = getattr(evidence, 'validate_evidence_candidate', None)
        self.assertTrue(callable(fn), 'candidate readiness check is missing')
        return fn(value)

    def test_candidate_receipt_binds_full_input_without_certifying_evidence(self):
        value = candidate(); original = deepcopy(value)
        receipt = self.check(value)
        self.assertEqual(value, original)
        self.assertEqual(receipt['status'], 'ready_for_independent_verification')
        self.assertEqual(receipt['verifier_input_hash'], canonical_hash(value))
        self.assertFalse(receipt['evidence_verified'])
        self.assertEqual(receipt['claim_count'], 9)
        # A readiness receipt never replaces the three-role evidence proof.
        with self.assertRaises(ValueError):
            evidence.validate_evidence_provenance(value['core_evidence_pack'], receipt)

    def test_candidate_rejects_references_bibliography_and_claim_defects(self):
        mutations = {
            'unknown_audit_source': lambda c: c['omission_auditor']['coverage'][0].update(source_ids=['alias-missing']),
            'missing_bibliography': lambda c: c['core_evidence_pack'].update(sources=[]),
            'unknown_anchor': lambda c: c['claims'][0]['anchors'][0].update(source_id='missing'),
            'missing_locator': lambda c: c['claims'][0]['anchors'][0].update(location=''),
            'missing_period': lambda c: c['claims'][0].update(period=''),
            'missing_units': lambda c: c['claims'][0].update(units=''),
            'different_text': lambda c: c['claims'][0].update(text='Changed after assembly'),
            'duplicate_claim': lambda c: c['claims'].append(deepcopy(c['claims'][0])),
            'derived_without_calculation': lambda c: c['claims'][0].update(kind='derived_fact'),
            'future_source': lambda c: c['source_manifest'][0].update(published_on='2027-01-01'),
            'changed_seed': lambda c: c['research_input']['source_manifest'][0].update(document_id='other'),
            'missing_first_pass': lambda c: c.pop('assembler'),
        }
        for name, mutate in mutations.items():
            value = candidate()
            # Keep original inventory independent of final manifest.
            value['research_input'] = deepcopy(value['research_input'])
            mutate(value)
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.check(value)

    def test_candidate_checks_all_sources_in_mixed_anchor_claim(self):
        value = candidate()
        # An additional anchor outside the pack bibliography must not be hidden
        # behind a valid first anchor.
        source = dict(value['source_manifest'][0], source_id='extra', document_id='extra', url='https://example.com/extra')
        value['source_manifest'].append(source)
        value['claims'][0]['anchors'].append(dict(source_id='extra', location='table', source_detail='Exact passage'))
        with self.assertRaises(ValueError): self.check(value)


class StartupTests(unittest.TestCase):
    def module(self):
        self.assertTrue(Path(__file__).with_name('work_review_preflight.py').is_file(), 'startup capability checks are missing')
        return importlib.import_module('work_review_preflight')

    def test_capabilities_match_declared_requirements_and_detect_drift(self):
        mod = self.module()
        caps = mod.capabilities()
        requirements = dict(capabilities_version='work_review_capabilities_v1',
            economic_review_version='economic_review_v1', policy_version='economic_safeguards_2026_12_17',
            candidate_preflight_version='evidence_candidate_v1', methodology_hashes=deepcopy(caps['methodology_hashes']))
        receipt = mod.check_startup(caps, requirements)
        self.assertEqual(receipt['status'], 'compatible')
        self.assertEqual(len(receipt['methodology_hashes']), 10)
        for field in ('economic_review_version', 'policy_version', 'candidate_preflight_version', 'capabilities_version'):
            broken = deepcopy(requirements); broken[field] = 'future-unsupported'
            with self.subTest(field=field), self.assertRaises(ValueError): mod.check_startup(caps, broken)
        for bad in ({}, {'missing.md': 'a' * 64}, dict(requirements['methodology_hashes'], **{'agent-scenario-api.md': 'a' * 64})):
            with self.subTest(hashes=bad), self.assertRaises(ValueError):
                mod.check_startup(caps, dict(requirements, methodology_hashes=bad))

    def test_capabilities_reads_actual_methodology_bytes_and_rejects_missing_files(self):
        mod = self.module()
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError): mod.capabilities(Path(td))


class TimingTests(unittest.TestCase):
    def test_pending_phase_cancellation_keeps_duration_unmeasured_and_replays_safely(self):
        with tempfile.TemporaryDirectory() as td:
            now = [1000]
            store = ReviewRunStore(Path(td)/'ops.db', clock=lambda: now[0])
            run = store.create('TEST', 1, {'method': 'a'*64}, run_id='cancel-pending')
            for phase in ('economic_challenge', 'payload_preparation', 'final_dry_run'):
                run = store.update(run['id'], dict(expected_revision=run['revision'], event_id=phase+'-pending',
                    action='activity', activity=dict(id=phase, label=phase, kind='system',
                    stage='scenario_validation', phase=phase, status='pending')))
                now[0] += 60
                cancel = dict(expected_revision=run['revision'], event_id=phase+'-cancel',
                              action='activity', activity=dict(id=phase,status='cancelled'))
                run = store.update(run['id'], cancel)
                self.assertEqual(store.update(run['id'], cancel)['revision'], run['revision'])
                now[0] += 3600
                run = store.get(run['id'])
                node = next(n for n in run['workflow']['nodes'] if n['id']==phase)
                self.assertEqual(node['status'], 'cancelled')
                self.assertNotIn('started_at', node)
                self.assertIsNone(node['elapsed_seconds'])
                self.assertIsNone(run['workflow']['phase_timings'][phase]['recorded_seconds'])
                self.assertEqual(run['workflow']['phase_timings'][phase]['unfinished_count'], 0)
                with self.assertRaises(ValueError):
                    store.update(run['id'],dict(expected_revision=run['revision'],action='activity',
                        activity=dict(id=phase,status='running')))
            self.assertEqual(run['stages']['scenario_validation']['status'], 'pending')
            self.assertEqual(run['status'], 'running')

    def test_phase_totals_include_started_cancellation_but_not_queued_cancellation(self):
        with tempfile.TemporaryDirectory() as td:
            now = [1000]
            store = ReviewRunStore(Path(td)/'ops.db', clock=lambda: now[0])
            run = store.create('TEST', 1, {'method': 'a'*64}, run_id='mixed-cancel')
            for id, status in (('started','running'), ('queued','pending')):
                run = store.update(run['id'],dict(expected_revision=run['revision'],action='activity',
                    activity=dict(id=id,label=id,kind='system',stage='scenario_validation',
                                  phase='payload_preparation',status=status)))
                now[0] += 12
                run = store.update(run['id'],dict(expected_revision=run['revision'],action='activity',
                    activity=dict(id=id,status='cancelled')))
            summary = run['workflow']['phase_timings']['payload_preparation']
            self.assertEqual(summary['recorded_seconds'],12)
            self.assertEqual(summary['unfinished_count'],0)
            started = next(n for n in run['workflow']['nodes'] if n['id']=='started')
            self.assertEqual(started['elapsed_seconds'],12)

    def test_phase_completion_requires_a_recorded_start_and_valid_scope(self):
        with tempfile.TemporaryDirectory() as td:
            store = ReviewRunStore(Path(td)/'ops.db')
            run = store.create('TEST', 1, {'method': 'a'*64}, run_id='scope')
            for extra in (dict(status='completed'), dict(stage='lead'), dict(phase='unknown')):
                body = dict(id='phase', label='Payload preparation', kind='system', status='running',
                            stage='scenario_validation', phase='payload_preparation')
                body.update(extra)
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    store.update('scope',dict(expected_revision=run['revision'],action='activity',activity=body))

    def test_validation_phases_are_separate_replay_safe_and_not_stage_completion(self):
        with tempfile.TemporaryDirectory() as td:
            now = [1000]
            store = ReviewRunStore(Path(td) / 'ops.db', clock=lambda: now[0])
            run = store.create('TEST', 1, {'method': 'a' * 64}, run_id='timing')
            for i, phase in enumerate(('economic_challenge', 'payload_preparation', 'final_dry_run')):
                start = dict(expected_revision=run['revision'], event_id=phase+'-start', action='activity',
                    activity=dict(id=phase, label=phase, kind='agent' if i == 0 else 'system',
                        agent_id='actual-author' if i == 0 else 'coordinator', input_hash='b'*64,
                        stage='scenario_validation', phase=phase, status='running'))
                run = store.update('timing', start)
                now[0] += 10*(i+1)
                done = dict(expected_revision=run['revision'], event_id=phase+'-done', action='activity',
                            activity=dict(id=phase, status='completed'))
                run = store.update('timing', done)
                revision = run['revision']
                self.assertEqual(store.update('timing', done)['revision'], revision)
            summary = run['workflow']['phase_timings']
            self.assertEqual([summary[p]['recorded_seconds'] for p in
                ('economic_challenge', 'payload_preparation', 'final_dry_run')], [10, 20, 30])
            self.assertEqual(run['stages']['scenario_validation']['status'], 'pending')
            self.assertEqual(run['status'], 'running')
            with self.assertRaises(ValueError):
                store.update('timing', dict(expected_revision=run['revision'], action='activity',
                    activity=dict(id='economic_challenge', phase='final_dry_run')))

    def test_old_journals_do_not_invent_zero_duration_phase_measurements(self):
        with tempfile.TemporaryDirectory() as td:
            run = ReviewRunStore(Path(td)/'ops.db').create('TEST', 1, {'method': 'a'*64})
            self.assertEqual(run['workflow'].get('phase_timings', {}).get('economic_challenge', {}).get('status'), 'not_recorded')


class PreflightHTTPTests(unittest.TestCase):
    from test_evaluation_archive_http import ArchiveHTTPTests as _fixture
    setUp = _fixture.setUp
    tearDown = _fixture.tearDown
    request = _fixture.request

    def test_capabilities_and_candidate_routes_never_open_analysis_or_operations_db(self):
        import web_server as web
        with mock.patch.object(web, 'get_db_connection', side_effect=AssertionError('analysis DB accessed')), \
             mock.patch.object(web, 'operational_db_path', side_effect=AssertionError('operations DB accessed')):
            code, caps = self.request('/api/work-review/capabilities')
            self.assertEqual(code, 200)
            self.assertEqual(caps['economic_review_version'], 'economic_review_v1')
            route = '/api/analysis/TEST/core-evidence/candidate-preflight'
            value = candidate(); before = deepcopy(value)
            code, result = self.request(route, value)
            self.assertEqual(code, 200)
            self.assertFalse(result['candidate_receipt']['evidence_verified'])
            self.assertEqual(value, before)
            value['omission_auditor']['coverage'][0]['source_ids'] = ['unknown']
            self.assertEqual(self.request(route, value)[0], 400)
            self.assertEqual(self.request(route.replace('/TEST/', '/OTHER/'), before)[0], 400)

    def test_new_routes_are_available_through_read_only_mcp_tools(self):
        import bakingmoney_mcp_server as mcp
        expected = {'get_work_review_capabilities': ('GET', '/api/work-review/capabilities'),
            'preflight_evidence_candidate': ('POST', '/api/analysis/{symbol}/core-evidence/candidate-preflight')}
        for name, operation in expected.items():
            self.assertEqual(mcp.ENDPOINT_BY_NAME.get(name), operation)
            method, template = operation
            self.assertTrue(any(p.fullmatch(template.replace('{symbol}', 'TEST')) for p in mcp.ROUTES[method]))
            self.assertTrue(mcp.endpoint_tool(name, method, template)['annotations']['readOnlyHint'])

    def test_startup_cli_uses_declared_pins_and_stops_before_creating_run(self):
        from work_review_preflight import capabilities
        caps = capabilities()
        with tempfile.TemporaryDirectory() as td:
            file = Path(td)/'requirements.json'
            file.write_text(json.dumps({key: caps[key] for key in ('capabilities_version', 'economic_review_version',
                'policy_version', 'candidate_preflight_version', 'methodology_hashes')}), encoding='utf-8')
            command = [sys.executable, 'tools/review_inputs.py', 'startup', '--api', self.url, '--file', str(file)]
            result = subprocess.run(command, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(json.loads(result.stdout)['status'], 'compatible')
            file.write_text(json.dumps({'economic_review_version':'old'}), encoding='utf-8')
            result = subprocess.run(command, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 2)
            # The existing create helper must perform the same startup check
            # before POSTing a new journal, not merely offer an unused probe.
            spec = Path(td)/'run.json'
            spec.write_text(json.dumps(dict(symbol='NVDA',base_version_id=1,input_hashes={'method':'a'*64},run_id='must-not-start')))
            create = [sys.executable,'tools/review_run.py','create','--api',self.url,'--file',str(spec)]
            result = subprocess.run(create,capture_output=True,timeout=15)
            self.assertEqual(result.returncode,2)
            self.assertIn(b'requirements',result.stderr)
            self.assertEqual(self.request('/api/review-runs?symbol=NVDA')[1]['runs'],[])
            # Mismatched documents and missing journal pins also stop before POST.
            requirements = {key: caps[key] for key in ('capabilities_version', 'economic_review_version',
                'policy_version', 'candidate_preflight_version', 'methodology_hashes')}
            file.write_text(json.dumps(requirements))
            create += ['--requirements',str(file)]
            result = subprocess.run(create,capture_output=True,timeout=15)
            self.assertEqual(result.returncode,2)
            self.assertEqual(self.request('/api/review-runs?symbol=NVDA')[1]['runs'],[])
            pins = dict(caps['methodology_hashes'])
            pins['agent-scenario-api.md'] = 'a'*64
            file.write_text(json.dumps(dict(requirements,methodology_hashes=pins)))
            result = subprocess.run(create,capture_output=True,timeout=15)
            self.assertEqual(result.returncode,2)
            self.assertEqual(self.request('/api/review-runs?symbol=NVDA')[1]['runs'],[])
            file.write_text(json.dumps(requirements))
            spec.write_text(json.dumps(dict(symbol='NVDA',base_version_id=1,input_hashes=caps['methodology_hashes'],run_id='compatible-start')))
            result = subprocess.run(create,capture_output=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr.decode())
            runs = self.request('/api/review-runs?symbol=NVDA')[1]['runs']
            self.assertEqual([r['id'] for r in runs],['compatible-start'])
            self.assertTrue(all(s['status']=='pending' for s in runs[0]['stages'].values()))

    def test_candidate_cli_preserves_input_bytes_and_returns_bound_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            file = Path(td)/'input.json'
            value = candidate(); raw = json.dumps(value,indent=2).encode()
            file.write_bytes(raw)
            result = subprocess.run([sys.executable,'tools/review_inputs.py','candidate','--api',self.url,
                '--symbol','TEST','--file',str(file)],capture_output=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr.decode())
            self.assertEqual(file.read_bytes(),raw)
            self.assertEqual(json.loads(result.stdout)['candidate_receipt']['verifier_input_hash'], canonical_hash(value))

    def test_candidate_remains_available_during_conflicting_business_work(self):
        import web_server as web
        from types import SimpleNamespace
        route = '/api/analysis/TEST/core-evidence/candidate-preflight'
        self.assertEqual(web.request_resources(SimpleNamespace(path=route), 'POST', route), ())
        value = candidate(); value['claims'][0]['anchors'][0]['location'] = '  '
        self.assertEqual(self.request(route,value)[0],400)

    def test_create_reconciles_original_pins_without_current_requirements_or_dispatch(self):
        import web_server as web
        original = dict(symbol='NVDA',base_version_id=1,input_hashes={'old-method':'a'*64},run_id='original-run')
        self.assertEqual(self.request('/api/review-runs',original)[0],201)
        with tempfile.TemporaryDirectory() as td:
            file = Path(td)/'run.json'; file.write_text(json.dumps(original))
            command = [sys.executable,'tools/review_run.py','create','--api',self.url,'--file',str(file)]
            # Deployed docs may since have changed or become unavailable.
            with mock.patch.object(web,'work_review_capabilities',side_effect=ValueError('deployment drift')):
                result = subprocess.run(command,capture_output=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr.decode())
            replay = json.loads(result.stdout)
            self.assertEqual(replay['input_hashes'],original['input_hashes'])
            self.assertEqual(replay['revision'],0)
            self.assertTrue(all(s['status']=='pending' for s in replay['stages'].values()))
            file.write_text(json.dumps(dict(original,input_hashes={'replacement':'b'*64})))
            result = subprocess.run(command,capture_output=True,timeout=15)
            self.assertEqual(result.returncode,2)
            self.assertEqual(self.request('/api/review-runs/original-run')[1]['run']['revision'],0)
            file.write_text(json.dumps(dict(original,base_version_id=True)))
            result = subprocess.run(command,capture_output=True,timeout=15)
            self.assertEqual(result.returncode,2,'boolean IDs must not match integer create identity')


if __name__ == '__main__': unittest.main()
