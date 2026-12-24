"""Administrative handoffs use synthetic inputs; no analytical work is dispatched."""
import copy
import hashlib
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import review_preparation as prepare
from work_review_preflight import capabilities, FEATURES


class _ReviewFiles:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = Path(__file__).parent
        deployed = capabilities()
        requirements = {k: v for k, v in deployed.items() if k.endswith('_version') or k == 'methodology_hashes'}
        requirements['required_features'] = list(FEATURES)
        methods = []
        for name in deployed['methodology_hashes']:
            source = self.repo / 'docs' / name
            if not source.exists():
                source = self.repo / 'docs' / 'methodology' / name
            methods.append(self.raw_file(name, source.read_bytes()))
        self.plan = dict(version='review_dispatch_v1', run_id='TEST_review', role='scenario_a',
            requirements=self.file('requirements.json', requirements),
            capabilities=self.file('observed-capabilities.json', deployed),
            methodology=methods,
            input=self.file('full-input.json', {'symbol': 'TEST', 'unexpected_findings': ['retain this'], 'base': {'cash': 13}}),
            contracts=[self.raw_file('economic-review.md', (self.repo/'docs'/'economic-review.md').read_bytes())],
            outputs=[dict(path='scenario_a.json', format='json'), dict(path='scenario_a_financials.json', format='json')])

    def raw_file(self, name, raw):
        (self.root/name).write_bytes(raw)
        return dict(path=name, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))

    def file(self, name, value):
        return self.raw_file(name, json.dumps(value, ensure_ascii=False).encode())

    def dispatch(self, plan=None):
        fn = getattr(prepare, 'dispatch_report', None)
        self.assertTrue(callable(fn), 'dispatch readiness operation is missing')
        return fn(self.root, self.plan if plan is None else plan)


class DispatchTests(_ReviewFiles, unittest.TestCase):
    def test_dispatch_preserves_complete_inputs_contracts_and_reading_obligations(self):
        original = copy.deepcopy(self.plan)
        result = self.dispatch()
        self.assertEqual(result['plan'], original)
        self.assertEqual(self.plan, original)
        self.assertEqual(result['startup_receipt']['status'], 'compatible')
        self.assertEqual(len(result['methodology_hashes']), 10)
        self.assertEqual(result['input_hash'], prepare.canonical_hash(json.loads((self.root/'full-input.json').read_bytes())))
        self.assertFalse(result['evidence_verified'])
        self.assertEqual(result['agent_read_status'], 'not_recorded')
        self.assertFalse(result['stage_completion_permitted'])
        self.assertEqual(result['reading_scope'], 'Full current mandatory reading and independent discovery remain required.')

    def test_dispatch_rejects_mismatched_deployment_or_adopted_methodology(self):
        original_method = (self.root/self.plan['methodology'][0]['path']).read_bytes()
        for mode in ('deployment', 'file', 'incomplete', 'features'):
            plan = copy.deepcopy(self.plan)
            if mode == 'deployment':
                value = json.loads((self.root/'observed-capabilities.json').read_bytes())
                value['methodology_hashes']['agent-scenario-api.md'] = 'f'*64
                plan['capabilities'] = self.file('wrong-deployment.json', value)
            elif mode == 'file':
                plan['methodology'][0] = self.raw_file(plan['methodology'][0]['path'], b'changed rules')
            elif mode == 'incomplete':
                plan['methodology'] = plan['methodology'][1:]
            else:
                value = json.loads((self.root/'requirements.json').read_bytes())
                value['required_features'] = []
                plan['requirements'] = self.file('no-features.json', value)
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.dispatch(plan)
            (self.root/self.plan['methodology'][0]['path']).write_bytes(original_method)

    def test_dispatch_rejects_unknown_role_missing_contract_and_unsafe_outputs(self):
        for change in (dict(role='invented_role'), dict(contracts=[]), dict(outputs=[]),
                       dict(outputs=[dict(path='full-input.json', format='json')]),
                       dict(outputs=[dict(path='../escape.json', format='json')]),
                       dict(outputs=self.plan['outputs']*2),
                       dict(outputs=[dict(path='x.json', format='automatic_repair')]),
                       dict(financial_defaults={'growth': 0.1})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.dispatch(dict(self.plan, **change))

    def test_dispatch_reads_each_pinned_file_once_without_network_or_journal_events(self):
        with patch.object(prepare, '_read', wraps=prepare._read) as read:
            result = self.dispatch()
        self.assertEqual(read.call_count, len(result['files']))
        self.assertEqual(len({p['path'] for p in result['files']}), len(result['files']))

    def test_dispatch_json_output_cannot_disable_json_checks_by_declaring_binary(self):
        plan = dict(self.plan, outputs=[dict(path='scenario_a.json', format='binary')])
        with self.assertRaises(ValueError): self.dispatch(plan)

    def test_dispatch_requires_readable_nonempty_supporting_contracts(self):
        for raw in (b'', b'\xff\xfe'):
            plan = dict(self.plan, contracts=[self.raw_file('economic-review.md', raw)])
            with self.subTest(raw=raw), self.assertRaises(ValueError): self.dispatch(plan)

    def test_dispatch_uses_existing_journal_run_id_length_limit(self):
        self.dispatch(dict(self.plan, run_id='a'*100))
        with self.assertRaises(ValueError): self.dispatch(dict(self.plan, run_id='a'*101))

    def test_dispatch_rejects_windows_aliases_devices_and_nonfile_destinations(self):
        (self.root/'directory').mkdir()
        for name in ('cli.json.', 'cli.json ', './', 'full-input.json/result.json',
                     'directory', 'report/file.json', 'NUL.json', 'COM1.txt'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.dispatch(dict(self.plan, outputs=[dict(path=name, format='json')]))

    def test_dispatch_rejects_hard_link_to_input_when_platform_permits_links(self):
        try:
            os.link(self.root/'full-input.json', self.root/'alias.json')
        except OSError as exc:
            self.skipTest('Host cannot create hard links: '+str(exc))
        with self.assertRaises(ValueError):
            self.dispatch(dict(self.plan, outputs=[dict(path='alias.json', format='json')]))


class HandoffTests(_ReviewFiles, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.dispatch_pin = self.file('dispatch.json', self.dispatch())
        self.original = {'reasoning': 'Independent judgment; unexpected contrary evidence retained.',
                         'value': 12.3456789012345, 'gap': None, 'additional_findings': [{'text': 'new issue'}]}
        self.outputs = [self.file('scenario_a.json', self.original),
                        self.file('scenario_a_financials.json', {'annual_models': [], 'findings': ['needs substantive review']})]
        self.handoff_plan = dict(version='review_handoff_v1', dispatch=self.dispatch_pin, outputs=self.outputs)

    def handoff(self, plan=None):
        fn = getattr(prepare, 'handoff_report', None)
        self.assertTrue(callable(fn), 'completed-output handoff operation is missing')
        return fn(self.root, self.handoff_plan if plan is None else plan)

    def test_handoff_preserves_originals_and_additional_findings_without_approving_analysis(self):
        extra = self.file('additional_findings.json', {'finding': 'Unanticipated material evidence', 'value': None})
        before = {pin['path']: (self.root/pin['path']).read_bytes() for pin in self.outputs+[extra]}
        result = self.handoff(dict(self.handoff_plan, outputs=self.outputs+[extra]))
        self.assertEqual(result['status'], 'files_ready_for_role_validation')
        self.assertEqual(result['dispatch'], self.dispatch_pin)
        self.assertEqual(result['outputs'], self.outputs+[extra])
        self.assertEqual(result['output_checks'][-1]['additional'], True)
        self.assertFalse(result['stage_completion_permitted'])
        self.assertFalse(result['evidence_verified'])
        self.assertEqual(result['archive_status'], 'not_recorded')
        self.assertEqual(result['analytical_validation'], 'required')
        self.assertEqual(before, {name: (self.root/name).read_bytes() for name in before})

    def test_handoff_rejects_changed_dispatch_dependencies_and_forged_receipts(self):
        for pin in (self.plan['input'], self.plan['methodology'][0], self.plan['contracts'][0], self.plan['requirements']):
            path = self.root/pin['path']; original = path.read_bytes()
            path.write_bytes(original+b' ')
            with self.subTest(path=pin['path']), self.assertRaises(ValueError):
                self.handoff()
            path.write_bytes(original)
        forged = self.dispatch(); forged['stage_completion_permitted'] = True
        bad = self.file('forged-dispatch.json', forged)
        with self.assertRaises(ValueError): self.handoff(dict(self.handoff_plan, dispatch=bad))

    def test_handoff_rejects_missing_duplicate_or_conflicting_outputs(self):
        for outputs in (self.outputs[:1], self.outputs*2, self.outputs+[self.plan['input']],
                        self.outputs+[self.dispatch_pin], []):
            with self.subTest(outputs=outputs), self.assertRaises(ValueError):
                self.handoff(dict(self.handoff_plan, outputs=outputs))

    def test_handoff_rejects_malformed_and_nonfinite_json_without_repair(self):
        for raw in (b'{"reasoning":', b'{"a":1,"a":2}', b'{"value":NaN}', b'{"value":1e9999}'):
            pin = self.raw_file('scenario_a.json', raw)
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.handoff(dict(self.handoff_plan, outputs=[pin, self.outputs[1]]))
            self.assertEqual((self.root/'scenario_a.json').read_bytes(), raw)

    def test_handoff_reads_each_file_once_per_operation_and_rechecks_on_next_operation(self):
        with patch.object(prepare, '_read', wraps=prepare._read) as read:
            result = self.handoff()
        self.assertEqual(read.call_count, len(result['files']))
        (self.root/'full-input.json').write_text('{}')
        with self.assertRaises(ValueError): self.handoff()

    def test_cli_dispatch_and_handoff_publish_immutable_reports_and_protect_future_outputs(self):
        plan_pin = self.file('dispatch-plan.json', self.plan)
        args = ['dispatch', '--root', str(self.root), '--file', plan_pin['path'], '--output', 'cli-dispatch.json']
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(prepare.main(args), 0)
        published = json.loads(output.getvalue())['output']
        self.assertEqual(json.loads((self.root/published['path']).read_bytes())['plan_file'], plan_pin)
        plan = dict(self.handoff_plan, dispatch=published)
        self.file('handoff-plan.json', plan)
        args2 = ['handoff', '--root', str(self.root), '--file', 'handoff-plan.json', '--output', 'handoff.json']
        with redirect_stdout(io.StringIO()): self.assertEqual(prepare.main(args2), 0)
        before = (self.root/'handoff.json').read_bytes()
        with redirect_stdout(io.StringIO()): self.assertEqual(prepare.main(args2), 0)
        self.assertEqual((self.root/'handoff.json').read_bytes(), before)
        for path in ('scenario_a.json', 'full-input.json', 'dispatch-plan.json'):
            with self.subTest(path=path), self.assertRaises(ValueError): prepare.main(args[:-1]+[path])

    def test_cli_handoff_rechecks_original_dispatch_plan_file(self):
        self.file('dispatch-plan.json', self.plan)
        args = ['dispatch', '--root', str(self.root), '--file', 'dispatch-plan.json', '--output', 'cli-dispatch.json']
        with redirect_stdout(io.StringIO()) as output: prepare.main(args)
        published = json.loads(output.getvalue())['output']
        (self.root/'dispatch-plan.json').write_text('{}')
        with self.assertRaises(ValueError): self.handoff(dict(self.handoff_plan, dispatch=published))

    def test_cli_rejects_report_aliases_and_file_directory_conflicts(self):
        for expected, destination in ((['cli.json.'], 'cli.json'), (['report', 'report/file.json'], 'cli.json'),
                                      (['cli.json/result.json'], 'cli.json'), (['valid.json'], 'cli.json.')):
            plan = dict(self.plan, outputs=[dict(path=name, format='json') for name in expected])
            self.file('alias-plan.json', plan)
            args = ['dispatch', '--root', str(self.root), '--file', 'alias-plan.json', '--output', destination]
            with self.subTest(expected=expected, destination=destination), self.assertRaises(ValueError):
                prepare.main(args)
        self.assertFalse((self.root/'cli.json').exists())

    def test_handoff_rejects_additional_nonportable_filenames(self):
        nested = self.root/'nested'; nested.mkdir()
        raw = b'{"unexpected_findings":["preserve via a portable explicit filename"]}'
        (nested/'findings.json').write_bytes(raw)
        pin = dict(path='nested/findings.json', sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
        with self.assertRaises(ValueError):
            self.handoff(dict(self.handoff_plan, outputs=self.outputs+[pin]))


if __name__ == '__main__':
    unittest.main()
