"""Private, read-only feedback on the current author's own unfinished work.

No dispatch, archive mutation, network access, publication, verdict or budget reset.
Only the final original goes through the normal, independent admission gates.
"""
from agentic_review_provenance import canonical_hash, validate_variable_reviewer
from analysis_service import validate_scenario_rows
from economic_review import _model
from evidence_provenance import (validate_audit_coverage, validate_findings,
                                 validate_supervised_draft, validate_supervised_pack)
from review_recovery import check_evidence_identity, same_binding
from subscription_evidence import (AnalyticalHold, MalformedOutput, checked_json, output_texts)
from subscription_research_checks import (CASH, GROWTH, CompanionConflict, OutcomeConflict,
                                           companion, review_dispositions)

VERSION = 'review_draft_checks_v1'
MAX_CHECKS = 3
MAX_BYTES = 512 * 1024
VARIABLE_ROLES = dict(variable_evidence='evidence', variable_challenger='challenger',
                      variable_impact='financial_impact')


class DraftIssue(ValueError):
    """Fixed diagnostic or trusted calculated value. Never relay arbitrary draft text."""


def need(ok, explanation):
    if not ok:
        raise DraftIssue(explanation)


def coordinator_check(key, seed, originals, sources, *, opened=None):
    from review_proposal import _check_source_inventory
    from subscription_research import candidate_structure, coordinator_answer

    def check(text):
        answer = coordinator_answer(dict(clean=True, messages=[text]))
        need(answer['reading_complete'] and not answer['outstanding'],
             'Complete mandatory reading. Preserve outstanding issues and hold if unresolved.')
        need(answer['pair_id'] == key, 'Use the exact supplied pair_id.')
        value, _ = candidate_structure(key, seed['symbol'], answer, seed, originals)
        _check_source_inventory(value)
        cited = review_dispositions(answer, value, originals, sources)
        if opened is not None:
            missing = [i for i, row in enumerate(value['source_manifest'])
                       if row['source_id'] in cited and row.get('url') not in opened]
            if missing:
                return ('No matching completed page-open signal yet for source_manifest indexes '
                        + str(missing[:20]) + '. Reopen exact public URLs before final submission. '
                        'Only the final host transcript establishes access.')
    return check


def check_scenario(record, model, identity, common):
    need(model.get('run_id') == identity['agent_id'], 'Use your own agent ID as model.run_id.')
    if record.get('symbol') and identity.get('symbol'):
        need(isinstance(record['symbol'], str) and record['symbol'].strip().upper() == identity['symbol'],
             'Use the assigned company symbol.')
    checked = validate_scenario_rows(record)
    need(checked['ok'], 'Scenario response: ' + str(checked['reason']))
    assets = None
    if 'asset_inventory' in common:
        from economic_assets import inventory
        rows = common['asset_inventory']
        # The opening inventory can cite different sources from annual flows or
        # terminal values. Only the full assigned manifest can establish accessibility.
        manifest = common.get('source_manifest')
        if manifest is not None:
            allowed = {s['source_id'] for s in manifest if s['status'] == 'accessible'}
        else:
            references = list(rows)
            for scenario in model['scenarios']:
                for year in scenario['years']:
                    references.extend(year['asset_flows'])
                    references.extend(year['asset_transfers'])
                references.extend(scenario['valuation']['nonoperating_assets'])
            allowed = {source for row in references for source in row['source_ids']}
        assets = dict(inventory=inventory(rows, allowed), allowed=allowed)
    _model(model, record, 'model', assets=assets)
    digest = canonical_hash(record)
    need(model.get('run_hash') == digest, 'Use the hash of this exact scenario response: ' + digest)
    if assets is not None and common.get('source_manifest') is None:
        return ('Draft structure checked. Source manifest unavailable in this assignment. '
                'Recheck citations. Final economic review must verify source access.')


def check_research(stage, identity, record, files, seed):
    role = 'assembler' if stage == 'evidence_assembler' else stage
    output = record.get('output', record)
    check_evidence_identity(record, role, identity)
    check_evidence_identity(output, role, identity)
    if 'output' in record:
        need(record.get('independent_first_pass') is True and record.get('role') == role
             and record.get('input_hash') == identity['input_hash']
             and record.get('run_id') == identity['agent_id'],
             'Check independent first pass, role, run_id and input_hash against your assignment.')
    fields = ('draft_pack', 'draft_claims', 'findings') if role == 'assembler' else ('coverage', 'findings')
    for field in fields:
        if field in record:
            need(field in output and same_binding(output[field], record[field]),
                 f'The original and its envelope disagree on {field}.')
    validate_findings(output.get('findings'), role)
    if role == 'assembler':
        for name in (CASH, GROWTH):
            if name in files:
                companion(name, checked_json(files[name].encode()), seed)
        pack = output.get('draft_pack', {})
        need(pack.get('as_of') == seed['as_of'], 'Match draft_pack.as_of to the assigned cutoff.')
        validate_supervised_pack(pack, seed['symbol'])
        validate_supervised_draft(output)
    else:
        validate_audit_coverage(output)


def negative_verdict(record):
    if not isinstance(record, dict):
        return False
    for report in (record, record.get('output')):
        if not isinstance(report, dict):
            continue
        checks = report.get('checks')
        if (report.get('correction_requests') or report.get('outcome') in ('rejected', 'broader_review')
                or report.get('material_change') is True or report.get('contrary_evidence_removed') is True
                or report.get('remaining_evidence_sufficient') is False
                or report.get('affected_conclusions_supported') is False
                or isinstance(checks, list) and any(isinstance(row, dict)
                    and row.get('status') in ('unsupported', 'uncertain') for row in checks)):
            return True
    return False


def author_check(body, formats):
    """Bind the check to the existing assignment. Never accept a path or role from a tool call."""
    identity = body['binding']
    stage = identity['stage']
    pin = body['role_input']
    common = checked_json(body['documents'][pin['path']].encode())
    outputs = body['outputs']

    def check(text):
        fresh_reviewer = stage in VARIABLE_ROLES and 'fresh_review' in common
        if stage == 'evidence_verifier' or fresh_reviewer:
            # A negative finding remains material even if a separate file or
            # the assignment binding needs repair. Do not coach it into a pass.
            try:
                proposed = checked_json(text.encode())
                for spec in outputs:
                    if spec['kind'] != 'output' or not spec['path'].lower().endswith('.json'):
                        continue
                    verdict = checked_json(proposed[spec['path']].encode())
                    if (negative_verdict(verdict) or fresh_reviewer and isinstance(verdict, dict)
                            and verdict.get('material_omissions')):
                        raise AnalyticalHold('Forward the original independent objection.')
            except AnalyticalHold:
                raise
            except (ValueError, KeyError, AttributeError, TypeError, RecursionError):
                pass  # Give ordinary file diagnostics for unparseable input.
        try:
            files = output_texts([text], outputs, formats=formats)
        except MalformedOutput:
            # Give the author a precise private diagnostic. Never put file text in a status update.
            proposed = checked_json(text.encode())
            need(isinstance(proposed, dict), 'Return a single JSON object mapping filenames to text.')
            for spec in formats:
                name = spec['path']
                raw = proposed.get(name)
                need(isinstance(raw, str) and raw.strip(), f'{name} requires its complete nonblank file text.')
                if spec['format'] == 'json':
                    try:
                        checked_json(raw.encode())
                    except ValueError as exc:
                        raise DraftIssue(f'{name} contains invalid JSON. Check line {getattr(exc, "lineno", 1)}, '
                                         'duplicate keys, UTF-8 and finite numbers.') from exc
            raise DraftIssue('Remove files outside the contract and check the requested file formats.')

        def document(kind):
            name, = [f['path'] for f in outputs if f['kind'] == kind and f['path'].lower().endswith('.json')]
            value = checked_json(files[name].encode())
            need(isinstance(value, dict), 'The contracted JSON original must be an object.')
            need('binding' not in value or same_binding(value['binding'], identity),
                 'Use the exact supplied binding, including the original pins and lease.')
            return value

        record = document('output')
        if stage in ('evidence_assembler', 'omission_auditor'):
            check_research(stage, identity, record, files, common)
        elif stage == 'evidence_verifier':
            from review_correction import verifier_output
            from verifier_dispatch import require_verdict_binding
            report = verifier_output(record)
            for item in (record, report):
                check_evidence_identity(item, 'claim_verifier', identity)
            require_verdict_binding(dict(package=body['assignment']), report, identity)
            from evidence_provenance import validate_verifier_checks
            paths = [row['path'] for row in report['checks']]
            need(len(set(paths)) == len(paths) and set(paths) == {c['path'] for c in common['claims']},
                 'Check each assigned claim path exactly once. Preserve all negative findings.')
            validate_verifier_checks(report, {c['path']: c for c in common['claims']})
        elif stage in VARIABLE_ROLES:
            need(record.get('role') == VARIABLE_ROLES[stage] and record.get('run_id') == identity['agent_id'],
                 'Match reviewer role and run_id to your assigned thread.')
            validate_variable_reviewer(record, identity['input_hash'],
                                       {row['driver_id' if 'fresh_review' in common else 'source_variable_id'] for row in common['variables']})
        elif stage.startswith('scenario_'):
            return check_scenario(record, document('companion'), identity, common)
        else:
            raise DraftIssue('Unsupported assignment. Hold for contract review.')
    return check


def feedback(check, draft, remaining):
    """Machine-readable, bounded coaching. An objection is never a request to change a verdict."""
    try:
        need(isinstance(draft, str) and 0 < len(draft.encode()) <= MAX_BYTES,
             'Invalid draft size. Preserve all required content and hold if it cannot fit.')
        advice = check(draft)
    except AnalyticalHold:
        return dict(status='preserve_objection', remaining=0,
                    guidance='Return the negative verdict with original file contents unchanged or explicitly hold.')
    except MalformedOutput:
        reason = 'Check exact JSON fields and types. Authors must map every output name to its full text.'
    except (DraftIssue, CompanionConflict, OutcomeConflict) as exc:
        reason = str(exc)
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError, RecursionError) as exc:
        # Keep any author-controlled values inside the same private turn.
        reason = (' '.join(str(exc).split())[:300] if isinstance(exc, ValueError)
                  else 'Check required fields, types, finite values and original assignment.')
    else:
        return dict(status='checked', remaining=remaining,
                    guidance=advice or 'Draft structure checked only. Recheck sources, arithmetic and objections before returning.')
    return dict(status='revise' if remaining != 0 else 'exhausted', remaining=remaining, issue=reason,
                guidance=('Fix your own draft and recheck. For disputed inputs, investigate public primary sources. '
                          'Preserve genuine objections. Never change a conclusion merely to pass.'
                          if remaining != 0 else 'Hold with the exact remaining issue and affected upstream input.'))


def private_draft_report(root, plan):
    """Local Work roles operate on private pinned copies, never the journal or a model endpoint."""
    from review_preparation import _read, inventory
    from agentic_review_provenance import validate_lead_adjudication
    from economic_review import validate_challenge, ASSET_VERSION, SUPPORTED_VERSIONS
    need(isinstance(plan, dict) and set(plan) == {'role', 'input', 'draft'}
         and plan['role'] in ('lead', 'economic_challenger'), 'Expected role, input and draft pins.')
    report = inventory(root, [plan['input'], plan['draft']])
    inputs = checked_json(_read(root, plan['input']))
    need(isinstance(inputs, dict), 'Expected a JSON input object.')
    text = _read(root, plan['draft']).decode('utf-8-sig')

    def check(raw):
        draft = checked_json(raw.encode())
        need(isinstance(draft, dict), 'Expected a JSON draft object.')
        if plan['role'] == 'lead':
            if 'fresh_review' in inputs:
                from fresh_inputs import candidate_ids, final_set
                final_set(inputs, draft['key_variables'])
                expected = candidate_ids(inputs)
                frozen = dict(fresh_review=inputs['fresh_review'], key_variables=draft['key_variables'])
            else:
                frozen = {k: draft[k] for k in ('key_variables', 'removed_variables')}
                expected = {r['source_variable_id'] for r in inputs['variables']}
            lead = draft['lead']
            if lead.get('unresolved_issue_count'):
                raise AnalyticalHold('Unresolved lead issues.')
            need(type(lead.get('unresolved_issue_count')) is int, 'Require an integer issue count.')
            validate_lead_adjudication(lead, canonical_hash(frozen), expected)
        else:
            review = inputs if 'fresh_material' in inputs else inputs['economic_review']
            need(review['version'] in SUPPORTED_VERSIONS and 'challenge' not in review,
                 'Use the frozen pre-challenge economic review.')
            if draft.get('unresolved_material_count'):
                raise AnalyticalHold('Unresolved economic challenge.')
            source = inputs.get('fresh_material', inputs)
            allowed = {s['source_id'] for s in source['source_manifest'] if s['status'] == 'accessible'}
            validate_challenge(dict(review, challenge=draft), review['context'], allowed,
                               review['version'] == ASSET_VERSION)

    # A standalone observation has no authority to allocate a check or an execution.
    result = feedback(check, text, None)
    return dict(report, role=plan['role'], draft_checks=VERSION, feedback=result)
