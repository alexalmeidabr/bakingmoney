"""Descriptive Work review baseline from the current journal snapshot only."""
from math import isfinite

from review_execution import stage_start_records
from review_workflow import (HOST_MILESTONES, MILESTONES, VALIDATION_PHASES,
                             execution_timings, phase_running_intervals, stage_node_id, timing_markers)


def _interval(start, end):
    if any(type(t) not in (int, float) or not isfinite(t) for t in (start, end)):
        return None
    return (start, end) if start <= end else None


def _union(intervals):
    covered, last = 0, None
    for start, end in sorted(intervals):
        if last is None or start >= last:
            covered += end - start
        elif end > last:
            covered += end - last
        last = end if last is None else max(last, end)
    return covered


def _group(intervals):
    if None in intervals:
        return dict(span_seconds=None, covered_seconds=None, start_spread_seconds=None)
    starts, ends = zip(*intervals)
    return dict(span_seconds=max(ends) - min(starts), covered_seconds=_union(intervals),
                start_spread_seconds=max(starts) - min(starts))


def _phase(phase, activities, validation):
    """Report only closed, separately timed successes within this validation lease."""
    attempts = [a for a in activities if a.get('phase') == phase]
    periods = []
    measured = 0
    for a in attempts:
        if a.get('status') != 'completed':
            continue
        period = _interval(a.get('started_at'), a.get('finished_at'))
        if (period and _interval(validation.get('started_at'), period[0])
                and (validation.get('finished_at') is None or _interval(period[1], validation['finished_at']))
                and (phase != 'economic_challenge' or a.get('kind') == 'agent')):
            spans = phase_running_intervals(a)
            if spans:
                measured += 1
                periods.extend(spans)
    return dict(attempts=len(attempts), measured_completions=measured,
                seconds=_union(periods) if periods else None)


def _volume(nodes):
    contracts = [s['output_contract'] for s in nodes if s.get('output_contract')]
    bundles = [s['output_bundle'] for s in nodes if s.get('output_bundle')]
    inputs = [p for c in contracts for p in c.get('dependencies', [])]
    outputs = [p for b in bundles for p in b.get('files', [])]
    unique = {p['sha256']: p['bytes'] for p in inputs}
    return dict(contracts=len(contracts), dependency_refs=len(inputs),
                dependency_bytes=sum(p['bytes'] for p in inputs) if inputs else None,
                distinct_dependency_bytes=sum(unique.values()) if unique else None,
                declared_outputs=sum(len(c.get('outputs', [])) for c in contracts),
                bundles=len(bundles), bundle_entries=len(outputs),
                bundle_bytes=sum(p['bytes'] for p in outputs) if outputs else None)


def _authors(run, names):
    coverage = dict.fromkeys(sorted(MILESTONES), 0)
    active = host_spans = 0
    for name in names:
        state = run['stages'].get(name, {})
        if not state.get('lease_id'):
            continue
        active += 1
        markers = timing_markers(run, stage_node_id(name, state))
        # Unsupervised/legacy observations lack the supervisor's receipt binding.
        verified = {k: m for k, m in markers.items() if k not in HOST_MILESTONES or
                    (run.get('supervisor_version') and m.get('host_event_id')
                     and m.get('source') in ('host_receipt', 'tool_receipt') and m.get('artifacts'))}
        for key in coverage.keys() & verified.keys():
            coverage[key] += 1
        host_ids = {verified[k]['host_event_id'] for k in HOST_MILESTONES if k in verified}
        if len(host_ids) == 2 and execution_timings(verified)['observed_host_span']['seconds'] is not None:
            host_spans += 1
    return dict(expected=len(names), leased=active, recorded=coverage, bound_host_spans=host_spans)


def _first_stage_start(run, names):
    # Administrative activities can start the server clock before any stage.
    # Retain earlier attempts and leave an uncertain stage origin unknown.
    starts = []
    for at, required in stage_start_records(run, names):
        if _interval(run.get('created_at'), at):
            starts.append(at)
        elif required:
            return None
    first = min(starts, default=None)
    if run.get('execution_started_at') is not None and not _interval(run['execution_started_at'], first):
        return None
    return first


def execution_baseline(run, stages):
    """Exclude setup, approval, save/readback and nested activities from stage time."""
    groups = dict(research=stages['evidence_verifier'], verification=['evidence_verifier'],
                  evidence_preflight=['evidence_preflight'], blind_reviews=stages['lead'],
                  lead_and_variables=['lead', 'variables_preflight'],
                  scenarios=stages['scenario_validation'], final_validation=['scenario_validation'])
    states = run['stages']
    validation = states.get('scenario_validation', {})
    # Journal reconciliation closes an earlier dry run. The intervening hold
    # is not analytical time and does not create another validation phase.
    reconciliation = validation.get('proposal', {}).get('reconciliation')
    if reconciliation:
        validation = dict(validation, finished_at=reconciliation['blocked_at'])
    completed = validation.get('status') == 'completed'
    periods = {}
    for names in groups.values():
        for name in names:
            s = validation if name == 'scenario_validation' else states.get(name, {})
            periods[name] = (_interval(s.get('started_at'), s.get('finished_at'))
                             if s.get('status') == 'completed' else None)
    first = _first_stage_start(run, periods)
    window = _interval(first, validation.get('finished_at')) if completed else None
    history = sum(h.get('stage') in periods for h in run.get('stage_history', []))
    # A missing or retired interval cannot safely be counted as a gap.
    span = window[1] - window[0] if window else None
    covered = outside = None
    if window and not history and all(p and window[0] <= p[0] <= p[1] <= window[1] for p in periods.values()):
        covered = _union(periods.values())
        outside = max(0, span - covered)
    activities = [a for a in run.get('activities', {}).values()
                  if not a.get('historical') and a.get('stage') == 'scenario_validation'
                  and a.get('phase') in VALIDATION_PHASES]
    phases = {name: _phase(name, activities, validation) for name in VALIDATION_PHASES}
    authors = [name for key in ('research', 'verification', 'blind_reviews', 'scenarios')
               for name in groups[key]]
    setup = _interval(run.get('created_at'), first)
    readback = states.get('readback', {})
    after = (_interval(validation.get('finished_at'), readback.get('finished_at'))
             if completed and readback.get('status') == 'completed' and run.get('save_required') else None)
    return dict(version='review_baseline_v1', validation_completed=completed,
                setup_seconds=setup[1] - setup[0] if setup else None,
                validation_to_readback_seconds=after[1] - after[0] if after else None,
                through_validation_seconds=span, covered_stage_seconds=covered,
                outside_stage_seconds=outside, retired_stages=history,
                groups={k: _group([periods[n] for n in names]) for k, names in groups.items()},
                validation_phases=phases,
                missing_phase_timings=[k for k, v in phases.items() if v['seconds'] is None],
                primary_authors=_authors(run, authors),
                volume=_volume([states.get(n, {}) for n in periods] + activities))
