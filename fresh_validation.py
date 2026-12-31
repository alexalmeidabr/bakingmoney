"""Separate verified economics, sealed author work, and post-seal administrative lineage."""
from collections import Counter

from agentic_review_provenance import canonical_hash
from economic_review import METHOD_FILES, challenge_input_hash
from fresh_review import current, explanation, marker, record, require
from review_proposal import fingerprint
from review_recovery import receipt, same_binding
from review_runs import RunConflict


def audit_input(payload, context):
    """Include actual original runs (also excluded ones), fresh evidence and frozen assumptions."""
    material = {k: payload[k] for k in ('fresh_review', 'scenario_runs', 'core_evidence_pack', 'key_variables',
                                        'key_variable_review_packet', 'final_base_reconciliation')}
    material['source_manifest'] = payload['evidence_provenance']['source_manifest']
    return dict(payload['economic_review'], context=context, fresh_material=material)


def check_submission(store, run, payload, *, context_only=False, sealing=False):
    from review_proposal import verify_authors, verify_archive_originals, clear_for_proposal
    from review_saved_results import check_supervised_versions
    from work_supervisor import global_hold, SCENARIOS, check_completed_transfers, check_activities
    from key_variable_scoring_preview import FIVE_YEAR_OUTCOME_V2
    from fresh_inputs import screen
    require(isinstance(payload, dict) and payload.get('fresh_review') == marker(run)
            and run.get('fresh_policy') and payload.get('work_review_run_id') == run['id']
            and payload.get('mode') == 'new_version' and type(payload.get('dry_run')) is bool
            and payload.get('score_methodology') == FIVE_YEAR_OUTCOME_V2
            and not {'removed_variables', 'economic_review_legacy_run_id', 'economic_review_legacy_reason',
                     'scenario_only_intent',
                     'full_intent', 'targeted_decision_id', 'current_price'}.intersection(payload),
            'Fresh submissions require the exact tracked full v2 new-version contract')
    check_supervised_versions(run, payload)
    reason = global_hold(run)
    require(not reason, reason)
    state = run['stages']['scenario_validation']
    require(state.get('output_contract') and state['status'] in ('running', 'completed')
            and all(run['stages'][s]['status'] == 'completed' for s in SCENARIOS)
            and not any(b['status'] in ('open', 'amendment_started', 'recovery_started')
                        for b in run.get('blockers', {}).values()), 'Complete A-E and clear all findings before validation')
    check_activities(run)
    snapshot = current(store, run)
    check_completed_transfers(store, run)
    verify_archive_originals(run, store.archive, store=store)
    review = payload.get('economic_review')
    packet = payload.get('key_variable_review_packet')
    require(isinstance(review, dict) and isinstance(packet, dict) and isinstance(packet.get('base_case'), dict)
            and review.get('methodology_hashes') == {k: run['input_hashes'][k] for k in METHOD_FILES}
            and isinstance(payload.get('scenario_runs'), list) and len(payload['scenario_runs']) == 5,
            'Require the full fresh five-author economics and pinned methods')
    base = packet['base_case']
    require(all(explanation(base.get(k)) and same_binding(base[k], payload.get(k)) and base[k] == base[k].strip()
                for k in ('business_model', 'business_summary'))
            and all(k in base and same_binding(base[k], review.get(k)) for k in ('growth_trajectory', 'cash_reconciliation')),
            'Reconcile the fresh business description and operating history without substitutions')
    if context_only:
        require(payload['dry_run'] and state['status'] == 'running' and not run.get('fresh_seal')
                and 'fresh_lineage' not in payload and not {'challenge', 'fresh_material', 'context'}.intersection(review),
                'Obtain fresh context before audit, seal and lineage only')
        screen(payload, snapshot, candidate_text=True)
    else:
        aggregate = run.get('fresh_aggregate', {})
        require(aggregate and aggregate['lease_id'] == state['lease_id']
                and aggregate['audit_hash'] == challenge_input_hash(review),
                'The challenge must cover this exact actual aggregate and all originals')
        challenge = review.get('challenge')
        require(isinstance(challenge, dict) and challenge.get('lead_id') == run['stages']['lead']['agent_id']
                and challenge.get('reviewer_id') != challenge.get('lead_id'),
                'Require an independent economic audit and the isolated lead')
        if sealing:
            require(payload['dry_run'] and 'fresh_lineage' not in payload and not run.get('fresh_seal'),
                    'Seal the original audit before opening comparison')
            screen(payload, snapshot, candidate_text=True)
            clear_for_proposal(run, store.archive, store)
        else:
            seal = run.get('fresh_seal', {})
            mapping = run.get('fresh_lineage', {})
            require(seal and mapping and seal['lease_id'] == state['lease_id']
                    and seal['originals_hash'] == originals_hash(run)
                    and seal['isolation_hash'] == fingerprint(run['fresh_contexts'])
                    and seal['aggregate'] == aggregate
                    and mapping['hash'] == fingerprint(payload.get('fresh_lineage'))
                    and seal['payload_hash'] == fingerprint(analytical(payload)),
                    'Require the exact sealed analytical payload and exhaustive lineage before preview')
    try:
        verify_authors(run, store.archive, payload, context_only=context_only)
    except (KeyError, AttributeError, IndexError, TypeError) as exc:
        raise RunConflict('Require every verified original and complete fresh provenance') from exc


def analytical(payload):
    return {k: v for k, v in payload.items() if k not in ('dry_run', 'fresh_lineage')}


def aggregate(store, run, event, now):
    require(store.preview_validator and not run.get('fresh_aggregate'), 'One verified aggregate per validation')
    req, resp = (receipt(event.get(k)) for k in ('request', 'response'))
    payload = record(store.archive, run, req)
    actual = store.preview_validator(run, payload, economic_context_only=True)
    from review_proposal import _archived_preview, _matches_preview
    from review_recovery import check_file
    saved = _archived_preview(check_file(store.archive, run, resp))
    require(actual.get('status') == 'economic_context_only' and actual.get('save_permitted') is False
            and _matches_preview(actual, saved), 'Preserve the actual read-only aggregate receipt')
    audit = audit_input(payload, actual['economic_review_context'])
    run['fresh_aggregate'] = dict(at=now, artifacts=[req, resp], lease_id=event['lease_id'],
                                  audit_hash=challenge_input_hash(audit), context_hash=fingerprint(actual))


def originals_hash(run):
    from work_supervisor import current_economic_challenge
    manifests = [s['output_bundle']['manifest'] for name,s in run['stages'].items()
                 if name not in ('scenario_validation', 'save', 'readback') and s.get('output_bundle')]
    manifests.append(current_economic_challenge(run)['output_bundle']['manifest'])
    return fingerprint(manifests)


def seal(store, run, event, now):
    aggregate = run.get('fresh_aggregate')
    require(aggregate and not run.get('fresh_seal') and store.preview_validator,
            'Verify the actual aggregate before sealing once')
    pins = [receipt(event.get(k)) for k in ('request', 'adjudication')]
    payload, decision = [record(store.archive, run, p) for p in pins]
    original, context = [record(store.archive, run, p) for p in aggregate['artifacts']]
    review = audit_input(original, context['economic_review_context'])
    require(isinstance(payload.get('economic_review'), dict), 'Supply the audited economic record')
    challenge = payload.get('economic_review', {}).get('challenge')
    require(isinstance(challenge, dict) and same_binding(payload, dict(original, economic_review=dict(review, challenge=challenge))),
            'Only the verified context, fresh material and original audit may be added')
    require(set(decision) == {'fresh_review', 'lead_id', 'audit_hash', 'challenge_hash', 'resolution', 'unresolved',
                              'finding_ids'} and decision['fresh_review'] == marker(run)
            and decision['lead_id'] == run['stages']['lead']['agent_id']
            and decision['audit_hash'] == aggregate['audit_hash']
            and decision['challenge_hash'] == canonical_hash(challenge)
            and decision['unresolved'] is False and explanation(decision['resolution'])
            and isinstance(challenge.get('findings'), list)
            and decision['finding_ids'] == [f.get('id') for f in challenge['findings'] if isinstance(f, dict)],
            'Archive the isolated lead adjudication of every audit finding')
    result = store.preview_validator(run, payload, seal_only=True)
    sealed = dict(lease_id=event['lease_id'], fresh_review=marker(run), artifacts=pins, at=now,
                  aggregate=aggregate, payload_hash=fingerprint(analytical(payload)), economics=result,
                  originals_hash=originals_hash(run), isolation_hash=fingerprint(run['fresh_contexts']))
    run['fresh_seal'] = dict(sealed, id=canonical_hash(sealed))


def translate(rows, mapping, prior=None):
    """Add storage metadata to copies only. Never zip an untrusted mapping to the freeze."""
    links, retired = mapping.get('links'), mapping.get('retired')
    require(isinstance(links, list) and len(links) == len(rows) and isinstance(retired, list),
            'Map all fresh drivers and every predecessor')
    indexed, counts, removed = {}, Counter(), []
    for link in links:
        require(isinstance(link, dict) and set(link) == {'driver_id', 'predecessor_ids', 'reason'}
                and isinstance(link['driver_id'], str) and link['driver_id'] not in indexed
                and explanation(link['reason']) and isinstance(link['predecessor_ids'], list)
                and all(type(v) is int and v > 0 for v in link['predecessor_ids'])
                and len(set(link['predecessor_ids'])) == len(link['predecessor_ids']),
                'Each fresh ID requires distinct integer predecessors and a complete reason')
        indexed[link['driver_id']] = link
        counts.update(link['predecessor_ids'])
    result, classifications = [], []
    for row in rows:
        link = indexed.pop(row['driver_id'], None)
        require(link, 'Mapping missing a sealed driver')
        ids = link['predecessor_ids']
        result.append(dict(row, source_variable_ids=ids, justification=link['reason']))
        if prior is not None:
            from targeted_review import fields
            require(all(v in prior for v in ids), 'Unknown predecessor')
            kinds = []
            if not ids:
                kinds.append('added')
            if len(ids) > 1:
                kinds.append('merged')
            if any(counts[v] > 1 for v in ids):
                kinds.append('split')
            if not kinds:
                kinds.append('retained' if fields(row) == fields(prior[ids[0]]) else 'revised')
            classifications.append(dict(driver_id=row['driver_id'], dispositions=kinds))
    for item in retired:
        require(isinstance(item, dict) and set(item) == {'predecessor_id', 'reason'}
                and type(item['predecessor_id']) is int and item['predecessor_id'] not in counts
                and explanation(item['reason']), 'Require separate reasons for unique, unretained predecessors')
        counts[item['predecessor_id']] += 1
        removed.append(dict(source_variable_id=item['predecessor_id'], justification=item['reason']))
    require(prior is None or set(counts) == set(prior), 'Account for every saved predecessor exactly by disposition')
    return result, removed, classifications


def lineage(store, run, event, now):
    sealed = run.get('fresh_seal')
    require(sealed and not run.get('fresh_lineage') and sealed['lease_id'] == event['lease_id'],
            'Reconcile once, only after sealing')
    pin = receipt(event.get('document'))
    doc = record(store.archive, run, pin)
    require(set(doc) == {'fresh_review', 'seal_id', 'links', 'retired', 'late_omission'}
            and doc['fresh_review'] == marker(run) and doc['seal_id'] == sealed['id']
            and doc['late_omission'] is False, 'Report late omissions separately. Never retune sealed work')
    payload = record(store.archive, run, sealed['artifacts'][0])
    prior = {r['id']: r for r in current(store, run)['variables']}
    _, _, kinds = translate(payload['key_variables'], doc, prior)
    run['fresh_lineage'] = dict(at=now, artifacts=[pin], hash=fingerprint(doc), dispositions=kinds)
