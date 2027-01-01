"""Versioned, read-only targeted reviews. All transitions run under the journal writer."""
from collections import Counter
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import re

from agentic_review_provenance import canonical_hash
from review_preparation import _json
from review_recovery import check_archive_identity, check_file, receipt, same_binding
from review_runs import RunConflict

VERSION = 'targeted_review_v1'
POLICY = 'targeted-review.md'
ACTIONS = {'adopt_targeted_review', 'targeted_screen', 'targeted_intake', 'targeted_reconcile',
           'targeted_final', 'targeted_hold', 'resolve_targeted_hold', 'targeted_aggregate'}
IMPACT = ('impact_1', 'impact_2', 'impact_3')
PROPOSALS = ('proposal_1', 'proposal_2', 'proposal_3')
RECONCILER = 'edit_reconciler'
CLOSE = ('covered', 'immaterial', 'unsupported', 'deferred', 'supplement_only')
FIELDS = ('variable_text', 'variable_type', 'driver_category', 'confidence', 'importance')


def metadata(*, root=None):
    raw = ((Path(__file__).parent if root is None else Path(root)) / 'docs' / POLICY).read_bytes()
    return dict(version=VERSION, path=POLICY, sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))


def require(ok, message):
    if not ok:
        raise RunConflict(message)


def text_fields(obj, *fields):
    for key in fields:
        value = obj.get(key) if isinstance(obj, dict) else None
        require(isinstance(value, str) and 0 < len(value.strip()) <= 4000, 'Require targeted ' + key)


def key(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9._-]{1,100}', value)


def baseline(store, run):
    require(store.targeted_baseline and store.unsaved_validator and store.archive,
            'Targeted review requires live saved data, committed-result checks and managed archive')
    store.unsaved_validator(run)
    return store.targeted_baseline(run['symbol'], run['base_version_id'])


def check_separate_intent(runs, payload):
    """Keep the saved-variable and overlay path independent of targeted authorizations."""
    spec = payload['scenario_only_intent']
    require(isinstance(spec, dict) and set(spec) == {'intent', 'authorization_id'}
            and type(payload.get('base_version_id')) is int
            and key(spec['authorization_id']) and spec['intent'] in ('saved_variables', 'overlay')
            and payload.get('mode') == ('add_to_existing' if spec['intent'] == 'overlay' else 'new_version')
            and not any(k in payload for k in ('targeted', 'full_intent', 'targeted_decision_id', 'fresh_review',
                'fresh_lineage', 'fresh', 'work_review_run_id', 'key_variables',
                'removed_variables', 'key_variable_review_packet', 'review_provenance', 'economic_review')),
            'Require independent authorization for unchanged saved variables')
    for run in runs.values():
        if run.get('fresh'):
            require(spec['authorization_id'] != run['full_intent']['authorization_id'],
                    'A full-review authorization cannot authorize a separate scenario request')
        if run.get('targeted'):
            require(run['status'] in ('completed', 'cancelled')
                    and not run.get('restore_reconciliation_required')
                    and spec['authorization_id'] != run['targeted']['authorization_id']
                    and not (run.get('targeted_hold') and run['base_version_id'] == payload.get('base_version_id')),
                    'Resolve targeted work first and obtain independent authorization')


def admit(store, c, run, targeted, full_intent, *, replacing_full=False):
    """Serialize event identity and Base checks with both news and review admission."""
    history = [dict(id=row[0], targeted=json.loads(row[1]) if row[1] else None,
                    full_intent=json.loads(row[2]) if row[2] else None) for row in c.execute("""
        SELECT id, json_extract(data,'$.targeted'), json_extract(data,'$.full_intent')
        FROM work_review_runs WHERE symbol=? AND json_extract(data,'$.base_version_id')=?
        AND (json_type(data,'$.targeted') IS NOT NULL OR json_type(data,'$.full_intent') IS NOT NULL)
        ORDER BY rowid
        """, (run['symbol'], run['base_version_id']))]
    if targeted is None:
        if run['review_kind'] == 'challenge':
            raise RunConflict('New challenges require targeted_review_v1, supervision and read-only intent')
        if history or full_intent is not None:
            require(run['review_kind'] == 'full' and isinstance(full_intent, dict)
                    and set(full_intent) == {'intent', 'authorization_id', 'reason'}
                    and full_intent['intent'] == 'full' and key(full_intent['authorization_id'])
                    and run.get('supervisor_version')
                    and not any((r['id'] == run.get('parent_run_id') and not replacing_full)
                                or full_intent['authorization_id'] == (r.get('targeted') or r['full_intent'])['authorization_id']
                                for r in history),
                    'Require independent authorization for a new full review, never relabel targeted work')
            text_fields(full_intent, 'reason')
            run['full_intent'] = full_intent
        return
    require(isinstance(targeted, dict) and full_intent is None and run['review_kind'] == 'challenge'
            and run.get('supervisor_version') and not run['save_required'],
            'Targeted work requires a supervised, read-only challenge')
    t = targeted
    require(set(t) == {'version', 'intent', 'issue_id', 'revision', 'event_id', 'cutoff',
                       'reason', 'authorization_id', 'policy_sha256'}
            and t['version'] == VERSION and t['policy_sha256'] == metadata()['sha256']
            and t['intent'] in ('user_challenge', 'news', 'company_update')
            and all(key(t[k]) for k in ('event_id', 'issue_id', 'authorization_id'))
            and type(t['revision']) is int and t['revision'] > 0, 'Incomplete targeted identity or policy mismatch')
    text_fields(t, 'reason', 'cutoff')
    cutoff = t['cutoff']
    require(cutoff.endswith('Z') and 'T' in cutoff and datetime.fromisoformat(cutoff).tzinfo,
            'Use an exact UTC cutoff')
    require(date.fromisoformat(cutoff[:10]).isoformat() == cutoff[:10], 'Require dated cutoff')
    run['targeted'] = t
    run['targeted_baseline'] = baseline(store, run)
    if t['intent'] == 'news':
        require(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='news_story_revisions'").fetchone(),
                'Record the news revision first')
        row = c.execute("""SELECT revision,digest,data,overview FROM news_story_revisions
                         WHERE symbol=? AND story_id=? ORDER BY revision DESC LIMIT 1""",
                        (run['symbol'], t['issue_id'])).fetchone()
        require(row and row[0] == t['revision'] and
                json.loads(row[2]).get('base_version_id', run['base_version_id']) == run['base_version_id'],
                'Require current news revision and matching issuer and Base')
        run['story_digest'] = row[1]
    event_owner = prior_news = None
    for prior in history:
        p = prior.get('targeted')
        if not p:
            continue
        if p['issue_id'].casefold() == t['issue_id'].casefold():
            require(t['revision'] > p['revision'], 'Reconcile existing issue revision in ' + prior['id'])
            if p['intent'] == t['intent'] == 'news' and p['event_id'].casefold() == t['event_id'].casefold():
                prior_news = prior
        if event_owner is None and p['event_id'].casefold() == t['event_id'].casefold():
            event_owner = prior
    # Syndication never transfers ownership of the underlying event. A later
    # revision of its original issue gets a fresh novelty assessment.
    if event_owner and event_owner['targeted']['issue_id'].casefold() != t['issue_id'].casefold():
        require(t['intent'] != 'user_challenge', 'Reconcile existing event in ' + event_owner['id'])
        run['duplicate_of'] = event_owner['id']
    elif prior_news:
        # A progress or decision write advances the News revision on its own.
        # It is never a second material development for the same event.
        from company_news import disclosure
        p = prior_news['targeted']
        earlier = c.execute("""SELECT data,overview FROM news_story_revisions
                             WHERE symbol=? AND story_id=? AND revision=?""",
                            (run['symbol'], p['issue_id'], p['revision'])).fetchone()
        require(earlier, 'Restore the earlier news revision before assessing novelty')
        base = run['base_version_id']
        if (disclosure(json.loads(earlier[0]), json.loads(earlier[1])['material_at'], base)
                == disclosure(json.loads(row[2]), json.loads(row[3])['material_at'], base)):
            run['duplicate_of'] = prior_news['id']
    run['target_id'] = canonical_hash(dict(symbol=run['symbol'], base=run['base_version_id'],
        baseline=run['targeted_baseline'], methodology=run['input_hashes'], targeted=t,
        story=run.get('story_digest'), save_required=False, run_id=run['id']))


def fields(row):
    require(isinstance(row, dict), 'Invalid variable')
    values = {k: row.get(k) for k in FIELDS}
    for long, short in (('variable_text', 'variable'), ('variable_type', 'type')):
        if short in row:
            require(long not in row or row[long] == row[short], 'Conflicting variable fields')
            values[long] = row[short]
    text_fields(values, 'variable_text')
    # Match the financial endpoint. Cosmetic outer whitespace is never an edit.
    values['variable_text'] = values['variable_text'].strip()
    require(values['variable_type'] in ('Bullish', 'Bearish')
            and values['driver_category'] in ('Core Driver', 'Potential Driver'), 'Invalid type or category')
    for field in ('confidence', 'importance'):
        n = values[field]
        require(type(n) in (float, int) and 0 <= n <= 10 and round(n, 1) == n, 'Invalid score')
    return values


def changes(previous, final, removed):
    """Match by exhaustive predecessor lineage, independently of order, totals or rating."""
    old = {r['id']: fields(r) for r in previous}
    require(isinstance(final, list) and isinstance(removed, list), 'Require complete final and removed sets')
    links, uses, retired = [], Counter(), set()
    for row in final:
        require(isinstance(row, dict), 'Invalid successor')
        ids = row.get('source_variable_ids', [])
        single = row.get('source_variable_id')
        require(isinstance(ids, list) and all(type(i) is int and i in old for i in ids)
                and len(set(ids)) == len(ids) and (single is None or type(single) is int and ids == [single]),
                'Invalid predecessor lineage')
        links.append((ids, fields(row)))
        uses.update(ids)
    delta = []
    for i, (ids, new) in enumerate(links):
        before = [dict(id=k, **old[k]) for k in ids]
        if len(ids) != 1 or uses[ids[0]] != 1 or old[ids[0]] != new:
            delta.append(dict(prior=before, new=new, index=i))
    for row in removed:
        n = row.get('source_variable_id') if isinstance(row, dict) else None
        require(type(n) is int and n in old and n not in uses and n not in retired, 'Invalid retirement')
        text_fields(row, 'justification')
        retired.add(n)
        delta.append(dict(prior=[dict(id=n, **old[n])], new=None, reason=row['justification']))
    require(set(uses) | retired == set(old), 'Account for every predecessor')
    return delta


def active_finding(run):
    if run.get('targeted_error'):
        return run['targeted_error']
    if run.get('targeted_hold'):
        return run['targeted_hold']['remedy']
    if run.get('scenario_decision') and any(
            not a.get('historical') and a.get('failure', {}).get('kind') == 'analytical_validation'
            for a in run.get('activities', {}).values()):
        return 'Resolve the analytical finding before proceeding'


def hold(run):
    reason = active_finding(run)
    if reason:
        return reason
    if not run.get('targeted_policy'):
        return 'Verify and adopt targeted review policy'
    if not run.get('screen'):
        return 'Compare the issue with the saved case'
    if not run.get('intake'):
        return 'Record impact disposition'
    if run['intake']['decision'] != 'investigate':
        return 'Record final no-change decision'
    if not run.get('reconciliation'):
        return 'Reconcile three independent edit proposals'
    if run['reconciliation']['decision'] != 'verify':
        return 'Record withdrawn or rejected changes'


def status(run):
    t = run['targeted']
    final = run.get('scenario_decision', {})
    finding = run.get('targeted_hold', {})
    return dict(intent=t['intent'], reason=t['reason'], issue_id=t['issue_id'], revision=t['revision'],
                intake=run.get('intake', {}).get('decision'), outcome=final.get('decision'),
                explanation=final.get('reason') or run.get('intake', {}).get('reason'),
                hold=active_finding(run),
                finding=finding.get('reason'), sensitivity=finding.get('sensitivity'),
                decision_id=final.get('id'), changes=len(final.get('changes', [])))


def originals(run, *, decisions_only=False):
    if run.get('targeted_policy'):
        yield run['targeted_policy']
    for name in ('screen', 'intake', 'reconciliation', 'scenario_decision', 'targeted_aggregate'):
        if name in run:
            if not decisions_only:
                yield from run[name]['artifacts']
            elif name != 'targeted_aggregate':
                yield run[name]['artifacts'][0]
    for entry in run.get('targeted_findings', []):
        yield entry['document']


def check_current(store, run):
    require(same_binding(baseline(store, run), run['targeted_baseline']),
            'Saved Base, variables, overlay or settings changed. Reconcile first')
    # Check the decision chain even before the first formal reservation. The
    # complete archive (including models) is checked at the analytical gates.
    for pin in originals(run, decisions_only=True):
        try:
            check_file(store.archive, run, pin)
        except (KeyError, OSError, ValueError) as exc:
            raise RunConflict('Restore the original targeted file ' + pin['path']) from exc


def check_ready(store, run):
    """No decision can consume incomplete work, disappear a finding or infer a stop."""
    from work_supervisor import global_hold, check_activities, check_completed_transfers
    from review_proposal import verify_archive_originals
    from review_correction import current
    reason = global_hold(run, deciding_challenge=True)
    require(not reason, reason)
    require(not run.get('targeted_hold'), 'Resolve the open targeted finding first')
    require(not any(b['status'] in {'open', 'amendment_started', 'recovery_started'}
                    for b in run.get('blockers', {}).values()), 'Resolve open findings first')
    cycle = current(run)
    require(not cycle or cycle['status'] in ('accepted', 'superseded'), 'Finish evidence correction')
    require(not any(s['status'] in ('running', 'blocked', 'failed')
                    or s.get('reservation', {}).get('phase') == 'reserved' for s in run['stages'].values()),
            'Reconcile outstanding stages and reservations')
    check_activities(run)
    check_completed_transfers(store, run)
    check_archive_identity(run, store.archive.get(run['symbol'], run['id']))
    verify_archive_originals(run, store.archive, store=store)


def document(store, run, pin):
    doc = _json(check_file(store.archive, run, pin))
    require(isinstance(doc, dict) and doc.get('target_id') == run['target_id'],
            'Require a record for this exact issue, run and saved case')
    return doc


def read_reviewers(store, run, roles, pin, *, resolving=False):
    from review_proposal import original_document
    from work_supervisor import check_challenge_decision
    people = [run.get('activities', {}).get(role, {}) for role in roles]
    require(all(p.get('kind') == 'agent' and p.get('stage') is None and p['status'] == 'completed' and not p.get('historical')
                and p.get('output_bundle') and p.get('artifacts') for p in people)
            and len({p['agent_id'] for p in people}) == len(roles)
            and len({p['input_hash'] for p in people}) == 1, 'Require all independent ' + ', '.join(roles))
    check_challenge_decision(store, run, people, [pin], 'resolve_targeted_hold' if resolving else 'no_change')
    reports = []
    for person in people:
        report = original_document(run, store.archive, person, 'output')
        require(isinstance(report, dict) and report.get('agent_id') == person['agent_id']
                and report.get('input_hash') == person['input_hash']
                and report.get('target_id') == run['target_id'], 'Report identity differs from assignment')
        text_fields(report, 'reason', 'evidence')
        require(report.get('model_only', False) is False and type(report.get('unresolved')) is bool and
                (not report['unresolved'] or resolved(run, person['id'])),
                'Resolve outstanding reviewer objections independently')
        reports.append(report)
    return reports


def resolved(run, role):
    return any(f.get('resolution_of') == role for f in run.get('targeted_findings', []))


def screen(run, doc):
    t = run['targeted']
    text_fields(doc, 'claim', 'date', 'uncertainty', 'would_change', 'contrary_evidence',
                'saved_coverage', 'overlay', 'classification')
    require(date.fromisoformat(doc['date']) <= date.fromisoformat(t['cutoff'][:10])
            and isinstance(doc.get('sources'), list) and doc['sources']
            and all(isinstance(s, str) and s.strip() for s in doc['sources']),
            'Require dated sources within cutoff')
    require(type(doc.get('calculation')) is bool, 'Identify attached calculations')
    if doc['calculation']:
        text_fields(doc.get('checks'), 'formulas', 'periods', 'units', 'cash_flow', 'claims', 'dilution', 'per_share')
    if t['intent'] != 'user_challenge':
        text_fields(doc, 'development', 'model_action', 'milestone', 'novelty')
        require(doc['novelty'] in ('duplicate', 'incremental', *CLOSE), 'Classify material novelty')
        if run.get('duplicate_of'):
            require(doc['novelty'] == 'duplicate' and doc.get('duplicate_of') == run['duplicate_of'],
                    'Record duplicate event without a second investigation')
        return doc['novelty']
    return 'incremental'


def vote(report):
    text_fields(report, 'driver', 'action', 'direction')
    return tuple(report[n].strip().casefold() for n in ('driver', 'action', 'direction'))


def disposition(store, run, doc, pin):
    previous = run['screen']
    require(doc.get('screen_id') == previous['id'], 'Pin the exact saved-case comparison')
    decision = doc['decision']
    if previous['decision'] != 'incremental':
        require(decision == previous['decision'], 'Preserve the triage outcome for this revision')
        return
    reviews = read_reviewers(store, run, IMPACT, pin)
    supported = Counter()
    for review in reviews:
        require(review.get('stance') in ('support', *CLOSE), 'Invalid impact disposition')
        if review['stance'] == 'support':
            supported[vote(review)] += 1
    require(decision in ('investigate', *CLOSE), 'Invalid impact decision')
    if decision == 'investigate':
        require(supported[vote(doc)] >= 2, 'Require two votes for the same driver, action and direction')
    else:
        require(not any(count >= 2 for count in supported.values()) or decision == 'deferred',
                'Reconcile the supported change or explicitly defer it')


def reconcile(store, run, doc, pin):
    require(run.get('intake', {}).get('decision') == 'investigate'
            and doc.get('intake_id') == run['intake']['id'], 'An immutable escalation is required')
    reports = read_reviewers(store, run, PROPOSALS, pin)
    accepted = []
    for report in reports:
        text_fields(report, 'mechanism', 'uncertainty', 'interaction', 'double_counting')
        delta = changes(run['targeted_baseline']['variables'], report.get('key_variables'),
                        report.get('removed_variables'))
        require(canonical_hash(delta) == canonical_hash(report.get('changes')),
                'Proposal must show exact prior and proposed fields')
        accepted.append(canonical_hash(report))
    agreement, = read_reviewers(store, run, [RECONCILER], pin)
    require(agreement.get('proposals') == accepted, 'Reconciler must cover all three original proposals')
    text_fields(agreement, 'accepted', 'rejected', 'dissent')
    require(doc.get('reconciler_hash') == canonical_hash(agreement)
            and doc['decision'] in ('verify', 'withdrawn', 'rejected'), 'Pin independent reconciliation')
    text_fields(doc, 'accepted', 'rejected')
    delta = changes(run['targeted_baseline']['variables'], doc.get('key_variables'), doc.get('removed_variables'))
    require(canonical_hash(delta) == canonical_hash(doc.get('changes')) and bool(delta) == (doc['decision'] == 'verify'),
            'Require exactly one reconciled candidate, or preserve the unchanged case')


def freeze_binding(run):
    """Fingerprint immutable prerequisites only. Exclude clocks, status projections and later work."""
    from work_supervisor import SCENARIOS
    return canonical_hash({name: {k: state.get(k) for k in (
        'status', 'attempt', 'lease_id', 'input_hash', 'agent_id', 'artifacts', 'output_bundle', 'output_contract')}
        for name, state in run['stages'].items()
        if name not in (*SCENARIOS, 'scenario_validation', 'save', 'readback')})


def final(store, run, doc, event, record, now):
    from review_proposal import verify_scenario_inputs
    from work_supervisor import eligible
    intake = run['intake']
    candidate = run.get('reconciliation')
    require(doc.get('intake_id') == intake['id'] and
            doc.get('reconciliation_id') == (candidate and candidate['id']), 'Bind both prior decisions')
    require(intake['decision'] != 'investigate' or candidate, 'Complete proposal reconciliation')
    delta = []
    if candidate and candidate['decision'] == 'verify':
        require(run['stages']['variables_preflight']['status'] == 'completed', 'Complete formal variable review')
        common_pin = receipt(event.get('frozen_input'))
        common = _json(check_file(store.archive, run, common_pin))
        require(doc.get('frozen_sha256') == common_pin['sha256'], 'Bind the exact reviewed freeze')
        verify_scenario_inputs(run, store.archive, common)
        require(common['core_evidence_pack'].get('as_of') == run['targeted']['cutoff'][:10],
                'Evidence and targeted cutoff must agree')
        delta = changes(run['targeted_baseline']['variables'], common['key_variables'], common['removed_variables'])
        record.update(frozen_input=common_pin, frozen_hash=canonical_hash(common), preflights=freeze_binding(run))
        record['artifacts'].append(common_pin)
        # Reuse the ordinary prerequisite, adoption, finding and budget gates for all five.
        for letter in 'abcde':
            eligible(run, 'scenario_' + letter, deciding_targeted=True)
    else:
        require('frozen_input' not in event and 'frozen_sha256' not in doc, 'Unexpected scenario inputs')
    decision = doc['decision']
    require(canonical_hash(doc.get('changes')) == canonical_hash(delta), 'Report every actual final field change and predecessor')
    expected = 'five' if delta else 'supplement_only' if intake['decision'] == 'supplement_only' else 'no_change'
    require(decision == expected and event.get('decision') == expected, 'Final decision differs from verified changes')
    if expected == 'supplement_only':
        text_fields(doc, 'supplement')
    record.update(intake_id=intake['id'], reconciliation_id=candidate and candidate['id'], changes=delta,
                  baseline=run['targeted_baseline']['sha256'], target_id=run['target_id'])
    if not delta:
        require(not any(a.get('status') == 'running' and not a.get('historical')
                        for a in run.get('activities', {}).values()), 'Reconcile current activities before closing')
        run.update(status='completed', finished_at=now, review_outcome=decision)
    else:
        run['review_outcome'] = 'five_scenarios_required'


def finding(store, run, event, now, pin, doc):
    """A hold is append-only. Resolution needs a new, independent original, never a changed vote."""
    previous = run.get('targeted_hold')
    if event['action'] == 'targeted_hold':
        require(not previous, 'Resolve the current finding before opening another')
        text_fields(doc, 'reason', 'remedy')
        require(doc.get('kind') in ('evidence', 'dissent', 'contract', 'economics', 'model_only'),
                'Classify the open question')
        if doc['kind'] in ('model_only', 'economics'):
            text_fields(doc, 'sensitivity')
        if 'subject' in doc:
            require(isinstance(doc['subject'], str) and doc['subject'] in run.get('activities', {})
                    and run['activities'][doc['subject']]['status'] == 'completed',
                    'Bind dissent to an existing completed original')
        item = dict(kind=doc['kind'], remedy=doc['remedy'], reason=doc['reason'], document=pin,
                    subject=doc.get('subject'), sensitivity=doc.get('sensitivity'), at=now)
        run['targeted_hold'] = item
    else:
        require(previous and previous['kind'] != 'model_only' and same_binding(doc.get('finding'), previous['document'])
                and doc.get('model_only', False) is False and doc.get('unresolved', False) is False,
                'Model-only issues require a separate decision. Preserve the exact open finding')
        reviewer = 'resolution_' + str(len(run['targeted_findings']))
        report, = read_reviewers(store, run, [reviewer], pin, resolving=True)
        require(report.get('resolved') is True and same_binding(report.get('finding'), previous['document']),
                'Independent verification of this finding required')
        text_fields(doc, 'reason')
        item = dict(resolution_of=previous['subject'], reviewer=reviewer, document=pin, at=now)
        del run['targeted_hold']
    run.setdefault('targeted_findings', []).append(item)


def transition(store, run, event, now):
    action = event['action']
    require(run.get('targeted'), 'Targeted events require targeted admission')
    if action == 'targeted_aggregate':
        aggregate(store, run, event, now)
        return
    pin = receipt(event.get('document'))
    if action == 'adopt_targeted_review':
        require(not run.get('targeted_policy') and event.get('version') == VERSION
                and pin['path'] == POLICY and pin['sha256'] == run['targeted']['policy_sha256']
                and event.get('readback_sha256') == pin['sha256'], 'Read back the exact pinned policy once')
        from economic_review import METHOD_FILES
        manifest = store.archive.get(run['symbol'], run['id'])
        check_archive_identity(run, manifest)
        for name in METHOD_FILES:
            require(name in manifest['files'], 'Archive all canonical methods before policy adoption')
            check_file(store.archive, run, dict(path=name, sha256=run['input_hashes'][name],
                                                bytes=manifest['files'][name]['bytes']))
        check_file(store.archive, run, pin)
        run['targeted_policy'] = pin
        return
    require(run.get('targeted_policy'), 'Adopt targeted policy first')
    doc = document(store, run, pin)
    if action in ('targeted_hold', 'resolve_targeted_hold'):
        finding(store, run, event, now, pin, doc)
        return
    check_ready(store, run)
    name = {'targeted_screen': 'screen', 'targeted_intake': 'intake',
            'targeted_reconcile': 'reconciliation', 'targeted_final': 'scenario_decision'}[action]
    require(name not in run and (name == 'screen' or run.get('screen'))
            and (name in ('screen', 'intake') or run.get('intake')), 'Missing prior or already sealed decision')
    require(doc.get('unresolved') is False and doc.get('model_only') is False,
            'Record a targeted hold for missing evidence, material dissent or unresolved economics')
    record = dict(version=VERSION, at=now, artifacts=[pin], input_hash=canonical_hash(doc))
    if name == 'screen':
        record['decision'] = screen(run, doc)
    else:
        text_fields(doc, 'decision', 'reason', 'dissent', 'monitoring')
        record.update({k: doc[k] for k in ('decision', 'reason', 'dissent', 'monitoring')})
        if name == 'intake':
            disposition(store, run, doc, pin)
        elif name == 'reconciliation':
            reconcile(store, run, doc, pin)
        else:
            final(store, run, doc, event, record, now)
    record['id'] = canonical_hash(dict(target=run['target_id'], stage=name, record=record,
                                       originals=list(originals(run)), findings=run.get('targeted_findings', []),
                                       reviews={k: v.get('output_bundle') for k, v in run.get('activities', {}).items()}))
    run[name] = record


def check_role(store, run, role, activity):
    """These are single-use unassigned activities, never substitutes for the formal stages."""
    condition = False
    if run.get('targeted_hold') and not role.startswith('resolution_'):
        raise RunConflict('Resolve the open targeted finding first')
    if role in IMPACT:
        common = run.get('screen', {})
        condition = common.get('decision') == 'incremental' and not run.get('intake')
    elif role in (*PROPOSALS, RECONCILER):
        common = run.get('intake', {})
        condition = common.get('decision') == 'investigate' and not run.get('reconciliation')
        if role == RECONCILER:
            condition = condition and all(run['activities'].get(k, {}).get('status') == 'completed' for k in PROPOSALS)
    else:
        finding = run.get('targeted_hold')
        condition = (finding and finding['kind'] != 'model_only'
                     and role == 'resolution_' + str(len(run['targeted_findings'])))
        common = dict(input_hash=canonical_hash(document(store, run, finding['document']))) if condition else {}
    require(condition and activity.get('kind') == 'agent' and activity.get('stage') is None
            and activity.get('input_hash') == common['input_hash']
            and not activity.get('inputs') and not activity.get('depends_on')
            and activity.get('status') == 'running', 'Require the next independent role and identical pinned input')
    agent = activity.get('agent_id')
    require(isinstance(agent, str) and agent.strip() == agent
            and all(a is activity or a.get('agent_id') != agent for a in
                    [*run.get('activities', {}).values(), *run['stages'].values(),
                     *(h['state'] for h in run.get('stage_history', []))]),
            'Distinct targeted reviewers and reconciler required')


def role_contract(store, run, event):
    """Allow only shared inputs. Reconciliation alone consumes the sealed proposal originals."""
    from work_supervisor import adopted_dependencies, global_hold
    from economic_review import METHOD_FILES
    aid = event['activity_id']
    require(isinstance(aid, str) and aid in run.get('activities', {}), 'Unknown targeted reviewer')
    reason = global_hold(run, deciding_challenge=True)
    require(not reason, reason)
    check_role(store, run, aid, run['activities'][aid])
    required = list(adopted_dependencies(run))
    required += run.get('screen', {}).get('artifacts', [])
    if aid in (*PROPOSALS, RECONCILER):
        required += run['intake']['artifacts']
    if aid == RECONCILER:
        for role in PROPOSALS:
            required += run['activities'][role]['output_bundle']['files']
    if aid.startswith('resolution_'):
        require(run.get('targeted_hold'), 'No open finding')
        required.append(run['targeted_hold']['document'])
        subject = run['targeted_hold'].get('subject')
        required.extend(run['activities'].get(subject, {}).get('artifacts', []))
    deps = event.get('dependencies')
    require(isinstance(deps, list) and all(pin in deps for pin in required)
            and all(pin in required or isinstance(pin, dict) and pin.get('path') in METHOD_FILES for pin in deps),
            'Use only complete common inputs and applicable sealed reports')
    outputs = event.get('outputs', [])
    require(isinstance(outputs, list) and len(outputs) == 2 and all(isinstance(p, dict) and
            (p.get('kind') == 'handoff' or p.get('kind') == 'output' and str(p.get('path')).lower().endswith('.json'))
            for p in outputs) and outputs[0]['kind'] != outputs[1]['kind'],
            'Declare a JSON report and handoff before review')


def check_group(run):
    decision = run.get('scenario_decision', {})
    require(decision.get('decision') == 'five' and decision.get('preflights') == freeze_binding(run),
            'Require one verified, unchanged targeted freeze')


def guard(store, run, event):
    """Also applied to direct journal and recovery actions, without blocking late receipts."""
    from work_supervisor import SCENARIOS, global_hold, AUTHOR_STAGES
    action, stage = event.get('action'), event.get('stage')
    require(isinstance(action, str), 'A targeted journal action is required')
    if action == 'challenge_decision':
        raise RunConflict('Use distinct targeted intake and final decision records')
    if action == 'retry' and stage == 'scenario_validation' and run.get('targeted_aggregate'):
        raise RunConflict('Reconcile the existing validation lease and audit before any further work')
    if action in ('invalidate', 'evidence_amendment', 'adopt_economic_contract', 'correction_candidate'):
        require(not run.get('scenario_decision') and not (action == 'invalidate' and stage == 'all'),
                'Cannot change a targeted freeze or its creation pins')
    if action == 'activity':
        body = event.get('activity', {})
        require(isinstance(body, dict) and isinstance(body.get('id'), str), 'Activity identity required')
        role = body['id']
        old = run.get('activities', {}).get(role)
        if old:
            if (old['kind'] == 'agent' and body.get('status') == 'completed'
                    and (not old.get('stage') or old.get('phase') == 'economic_challenge')):
                require(old.get('output_bundle'), 'Read back the original review bundle')
            return
        stage = body.get('stage')
        if role in (*IMPACT, *PROPOSALS, RECONCILER) or re.fullmatch(r'resolution_[0-9]+', role):
            require(stage is None and body.get('kind') == 'agent', 'Reserved targeted reviewer identity')
        if not stage and body.get('kind') != 'agent':
            return
        if not stage:
            check_current(store, run)
            require(run.get('targeted_policy') and not global_hold(run, deciding_challenge=True),
                    'Resolve host state and adopt targeted policy before assignment')
            check_role(store, run, role, body)
            return
        if stage in AUTHOR_STAGES:
            state = run['stages'][stage]
            require(state['status'] == 'running' and body.get('agent_id') == state['agent_id']
                    and body.get('input_hash') == state['input_hash'], 'Require an active matching author')
        if stage == 'scenario_validation':
            require(run['stages'][stage]['status'] == 'running', 'Open validation after all five originals')
            if body.get('phase') == 'economic_challenge' or body.get('kind') == 'agent':
                require(body.get('phase') == 'economic_challenge' and body.get('kind') == 'agent'
                        and body.get('status') == 'running' and run.get('targeted_aggregate')
                        and body.get('input_hash') == run['targeted_aggregate']['audit_hash']
                        and not any(a.get('agent_id') == body.get('agent_id') and not a.get('stage')
                                    and a['kind'] == 'agent' for a in run.get('activities', {}).values())
                        and not any(a.get('phase') == 'economic_challenge' and not a.get('historical')
                                    for a in run.get('activities', {}).values()),
                        'Require one independent audit of the actual server aggregate')
                from work_supervisor import check_economic_reviewer
                require(isinstance(body.get('agent_id'), str), 'Require a real economic reviewer')
                check_economic_reviewer(run, body)
            if body.get('phase') == 'final_dry_run':
                from work_supervisor import current_economic_challenge
                reviewer = current_economic_challenge(run)
                require(reviewer['status'] == 'completed' and reviewer.get('output_bundle'), 'Complete the independent audit')
    elif action == 'output_contract' and event.get('activity_id') and not stage:
        role_contract(store, run, event)
    if action not in ACTIONS | {'prepare_assignment', 'start', 'activate', 'reserve', 'complete', 'retry',
                                'activity', 'output_contract', 'recovery_dispatch', 'correction_dispatch',
                                'recover_output', 'recover_legacy_output', 'evidence_amendment'}:
        return
    check_current(store, run)
    if action in ACTIONS:
        return
    require(run.get('targeted_policy'), 'Adopt targeted policy before analytical work')
    if event.get('activity_id') and not stage:
        return
    reason = global_hold(run)
    require(not reason, reason)
    if action == 'prepare_assignment':
        if stage in ('evidence_assembler', 'omission_auditor'):
            research = _json(check_file(store.archive, run, event.get('role_input')))
            require(isinstance(research, dict) and research.get('as_of') == run['targeted']['cutoff'][:10],
                    'Use the original targeted cutoff')
        require(not any(a.get('agent_id') == event.get('agent_id') and a.get('kind') == 'agent'
                        and not a.get('stage') for a in run.get('activities', {}).values()),
                'Use independent formal authors after targeted investigation')
    if stage in (*SCENARIOS, 'scenario_validation'):
        check_group(run)
        if stage in SCENARIOS:
            expected = run['scenario_decision']['frozen_input']
            state = run['stages'][stage]
            supplied = event.get('role_input') if action == 'prepare_assignment' else state.get('package', {}).get('input')
            require(supplied == expected and (action != 'retry' or state['status'] != 'completed'),
                    'Use the exact frozen input once per scenario author')
        if action in ('prepare_assignment', 'start', 'activate', 'recovery_dispatch', 'recover_output'):
            from review_proposal import verify_archive_originals
            verify_archive_originals(run, store.archive, store=store)


def check_submission(store, run, payload, context_only):
    from economic_review import METHOD_FILES, challenge_input_hash
    from review_proposal import verify_scenario_inputs, verify_authors, verify_archive_originals
    from work_supervisor import global_hold, SCENARIOS, check_completed_transfers, check_activities
    if not run or not run.get('targeted'):
        require('targeted_decision_id' not in payload, 'Targeted preview requires the matching current journal')
        return
    check_current(store, run)
    check_group(run)
    check_activities(run)
    reason = global_hold(run)
    require(not reason, reason)
    final = run['scenario_decision']
    review = payload.get('economic_review')
    require(isinstance(review, dict) and review.get('methodology_hashes') ==
            {name: run['input_hashes'][name] for name in METHOD_FILES},
            'Require the original methodology in the economic model')
    if not context_only:
        require(run.get('targeted_aggregate', {}).get('audit_hash') == challenge_input_hash(review),
                'Audit must bind the actual targeted aggregate')
        require(isinstance(review.get('challenge'), dict) and type(review['challenge'].get('unresolved_material_count')) is int
                and review['challenge']['unresolved_material_count'] == 0,
                'Resolve outstanding economic objections')
    from review_saved_results import check_supervised_versions
    check_supervised_versions(run, payload)
    require(payload.get('work_review_run_id') == run['id'] and payload.get('targeted_decision_id') == final['id']
            and 'scenario_only_intent' not in payload and 'full_intent' not in payload
            and payload.get('mode') == 'new_version' and payload.get('dry_run') is True,
            'Targeted reviews require the exact read-only new-version preview')
    require(run['stages']['scenario_validation']['status'] == 'running'
            and run['stages']['scenario_validation'].get('output_contract')
            and all(run['stages'][s]['status'] == 'completed' for s in SCENARIOS)
            and not any(b['status'] in ('open', 'amendment_started', 'recovery_started')
                        for b in run.get('blockers', {}).values()), 'Complete A–E and resolve findings before validation')
    check_completed_transfers(store, run)
    verify_archive_originals(run, store.archive, store=store)
    common = _json(check_file(store.archive, run, final['frozen_input']))
    verify_scenario_inputs(run, store.archive, common)
    try:
        verify_authors(run, store.archive, payload, context_only=context_only)
    except (TypeError, KeyError, IndexError, AttributeError) as exc:
        raise RunConflict('Provide the complete verified originals for this decision') from exc


def aggregate(store, run, event, now):
    """Reproduce the read-only server aggregate before accepting the independent audit input."""
    from economic_review import challenge_input_hash
    require(store.preview_validator and not run.get('targeted_aggregate')
            and event.get('lease_id') == run['stages']['scenario_validation'].get('lease_id'),
            'Require a current validation lease and a single aggregate')
    request, response = (receipt(event.get(k)) for k in ('request', 'response'))
    payload = _json(check_file(store.archive, run, request))
    require(isinstance(payload, dict) and type(payload.get('base_version_id')) is int
            and payload['base_version_id'] == run['base_version_id'], 'Use the exact targeted Base')
    check_submission(store, run, payload, True)
    review = payload['economic_review']
    require('challenge' not in review, 'Obtain the aggregate before the independent challenge')
    actual = store.preview_validator(run, payload, economic_context_only=True)
    saved = _json(check_file(store.archive, run, response))
    if isinstance(saved, dict) and saved.get('ok') is True:
        saved.pop('ok')
    require(canonical_hash(saved) == canonical_hash(actual)
            and actual.get('status') == 'economic_context_only' and actual.get('save_permitted') is False,
            'Require the authentic economic-context receipt')
    audit = dict(review, context=actual['economic_review_context'])
    run['targeted_aggregate'] = dict(lease_id=event['lease_id'], at=now, audit_hash=challenge_input_hash(audit),
                                     artifacts=[request, response])
