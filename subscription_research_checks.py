"""Structural checks for the optional subscription research handoff, never a verdict."""
import math
import re

from evidence_provenance import (validate_audit_coverage, validate_findings, validate_supervised_draft,
                                 validate_supervised_pack, _text)
from review_runs import RunConflict

GROWTH = 'growth_trajectory.json'
CASH = 'cash_reconciliation.json'

HISTORY_CONTRACT = """Supply both historical companions as complete JSON objects. Keep all mandatory
methodology detail. Each needs symbol, as_of (same cutoff), status "complete", limitations, and a nonempty
rows array. In both files, limitations must be a nonblank JSON string or a nonempty JSON array of
nonblank strings. Explain any short series. Each row needs period, units, source_id and location (passage
or table). Use the same source IDs as the evidence ledger. For growth_trajectory.json include metric,
finite numeric value, basis "reported" or "derived" and calculation if derived. For cash_reconciliation.json
include operating_cash_flow, investment (positive spend net of proceeds), unadjusted_fcf (operating cash
less investment), adjustments (array of signed amount and reason), adjusted_fcf (unadjusted plus adjustments),
owner_cash and owner_cash_basis. Use finite numbers in matching units. Explain rounding in adjustments.
Retain uncertainty, comparable period history, recurrence, definitions and additional detail required by the
methodology. Never invent data to fill the structure. Return HOLD if incomplete."""


def require(condition, reason):
    if not condition:
        raise RunConflict(reason)


def number(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


class CompanionConflict(RunConflict):
    """Console-safe schema error. Never include author values or arbitrary paths."""


def companion(name, doc, seed):
    require(name in (CASH, GROWTH), 'Unknown historical companion')

    def check(condition, message):
        if not condition:
            raise CompanionConflict(f'Historical companion {name}{message}')

    check(isinstance(doc, dict), ' must be a JSON object')
    check(doc.get('symbol') == seed['symbol'], '.symbol differs from inventory')
    check(doc.get('as_of') == seed['as_of'], '.as_of must match the research cutoff')
    check(doc.get('status') == 'complete', '.status must be "complete"')
    limitations = doc.get('limitations')
    if isinstance(limitations, list):
        check(limitations, '.limitations must not be an empty array')
        for index, item in enumerate(limitations):
            check(_text(item), f'.limitations[{index}] must be a nonblank string')
    else:
        check(_text(limitations), '.limitations must be a nonblank string or a nonempty array of nonblank strings')
    check(isinstance(doc.get('rows'), list) and doc['rows'], '.rows must be a nonempty array')
    sources = set()
    for row in doc['rows']:
        require(isinstance(row, dict) and all(_text(row.get(k)) for k in
                ('period', 'units', 'source_id', 'location')), 'Missing historical source or period')
        sources.add(row['source_id'])
        if name == GROWTH:
            require(_text(row.get('metric')) and number(row.get('value'))
                    and (row.get('basis') == 'reported' or
                         row.get('basis') == 'derived' and _text(row.get('calculation'))),
                    'Incomplete growth observations')
        else:
            adjustments = row.get('adjustments')
            require(all(number(row.get(k)) for k in ('operating_cash_flow', 'investment',
                        'unadjusted_fcf', 'adjusted_fcf', 'owner_cash'))
                    and _text(row.get('owner_cash_basis')) and isinstance(adjustments, list)
                    and all(isinstance(a, dict) and number(a.get('amount')) and _text(a.get('reason'))
                            for a in adjustments), 'Incomplete cash reconciliation')
            unadjusted = row['operating_cash_flow'] - row['investment']
            adjusted = row['unadjusted_fcf'] + sum(a['amount'] for a in adjustments)
            require(number(unadjusted) and number(adjusted)
                    and math.isclose(unadjusted, row['unadjusted_fcf'], abs_tol=1e-8)
                    and math.isclose(adjusted, row['adjusted_fcf'], abs_tol=1e-8),
                    'Cash reconciliation does not balance')
    return sources


def first_passes(seed, originals, histories):
    draft, audit = originals['assembler'], originals['omission_auditor']
    pack = draft.get('draft_pack')
    require(isinstance(pack, dict) and pack.get('as_of') == seed['as_of']
            and isinstance(draft.get('draft_claims'), list), 'Incomplete or stale original draft')
    validate_supervised_pack(pack, seed['symbol'])
    validate_supervised_draft(draft)
    validate_audit_coverage(audit)
    for role, doc in originals.items():
        validate_findings(doc.get('findings'), role)
    return set().union(*(companion(name, histories.get(name), seed) for name in (CASH, GROWTH)))


def opened_sources(searches):
    """Use actual native page opens. A search query cannot establish a source read."""
    require(isinstance(searches, list) and searches, 'Missing source research')
    opened = set()
    for item in searches:
        require(isinstance(item, dict) and item.get('type') == 'webSearch' and not item.get('error')
                and item.get('status', 'completed') in ('completed', 'success')
                and isinstance(item.get('action'), dict), 'Unconfirmed web search')
        action = item['action']
        require(not action.get('error') and action.get('status', 'completed') in ('completed', 'success'),
                'Failed source lookup')
        if action.get('type') in ('openPage', 'findInPage', 'open_page', 'find_in_page') and _text(action.get('url')):
            opened.add(action['url'])
    return opened


# Structured discrepancies govern readiness. Screen the accompanying explanation
# for direct conflicts too, without treating "no unresolved gaps" as a rejection.
CLEAR = re.compile(r'\b(?:no|zero|without)(?: remaining)? unresolved '
                   r'(?:discrepanc(?:y|ies)|issues?|gaps?|differences?|findings?|items?|objections?)\b', re.I)
CONFLICT = re.compile(
    r'\b(?:hold|unresolved|unsupported|unavailable|unverified|inaccessible|unreconciled|'
    r'not (?:supported|verified|reconciled|accessible|verify|reconcile|support|confirm)|'
    r'(?:cannot|unable to|can\'t|couldn\'t|failed to) (?:verify|reconcile|support|confirm)|'
    r'refut(?:e|es|ed)|contradict(?:s|ed)?|remains? unexplained)\b', re.I)


# Only an addressed finding may document absent financing/dilution terms.
# Match a whole disclosure sentence, never erase a conflict token globally.
_TERM = (r'(?:cash restrictions?|restrictions?|debt maturit(?:y|ies)|maturit(?:y|ies)|'
         r'refinancing(?: terms)?|minimum (?:operating )?liquidity|(?:warrant )?exercise'
         r'(?: terms| prices?)?|(?:warrant )?proceeds|(?:a )?(?:weighted-average )?'
         r'diluted eps denominator)')
_TERMS = _TERM + r'(?:(?:, (?:and )?| and )' + _TERM + r')*'
_LIMITATION = re.compile(
    r'(?:flag unavailable ' + _TERMS + r' (?:information|details)|'
    + _TERMS + r' (?:is|are) unavailable)\.?', re.I)


class OutcomeConflict(RunConflict):
    """Safe diagnostic: section, ordinal and field, never free-form content."""


def consistent(text, *, disclosure=False):
    if not _text(text):
        return False
    normalized = ' '.join(text.split())
    if disclosure:
        normalized = ' '.join(part for part in re.split(r'(?<=\.) ', normalized)
                              if not _LIMITATION.fullmatch(part))
    # A missing term alone is not a disposition. Keep a substantive explanation.
    return bool(normalized) and not CONFLICT.search(CLEAR.sub('', normalized))


def disposition(row, status, *fields, path='outcome', disclosure=False):
    if (not isinstance(row, dict) or set(row) != {'status', 'discrepancies', *fields}
            or row['status'] != status or not isinstance(row['discrepancies'], list)):
        raise OutcomeConflict(f'{path} requires status {status}, a discrepancies array and '
                              + ', '.join(fields) + ' only.')
    for field in fields:
        if not consistent(row[field], disclosure=disclosure and field == 'detail'):
            raise OutcomeConflict(f'{path}.{field} is missing or conflicts with {status}. '
                                  'Recheck the source and preserve any unresolved objection.')
    for index, item in enumerate(row['discrepancies']):
        if (not isinstance(item, dict) or set(item) != {'issue', 'status', 'treatment'}
                or item['status'] != 'resolved' or not _text(item['issue'])
                or not consistent(item['treatment'])):
            raise OutcomeConflict(f'{path}.discrepancies[{index}] requires an issue, resolved '
                                  'status and supported treatment. Hold if unresolved.')


def review_dispositions(answer, value, originals, history_sources):
    disposition(answer.get('companion_review'), 'reconciled', 'growth', 'cash', path='companion_review')
    citations = {a['source_id'] for c in value['claims'] for a in c['anchors']} | history_sources
    citations.update(source for row in originals['omission_auditor']['coverage']
                     if row['status'] == 'reviewed' for source in row['source_ids'])
    findings = {role+'/'+f['id'] for role, doc in originals.items() for f in doc['findings']}
    for name, keys, status, fields in (
            ('findings', findings, 'addressed', ('detail',)),
            ('source_checks', citations, 'supported', ('location', 'detail'))):
        rows = answer.get(name)
        if not isinstance(rows, dict) or set(rows) != keys:
            raise OutcomeConflict('Incomplete coordinator review of ' + name + '. Check exact IDs.')
        for index, row in enumerate(rows.values()):
            disposition(row, status, *fields, path=f'{name}[{index}]', disclosure=name == 'findings')
    return citations


def review_outcomes(answer, value, originals, history_sources, searches):
    review_dispositions(answer, value, originals, history_sources)
    urls = {s['source_id']: s['url'] for s in value['source_manifest'] if s['status'] == 'accessible'}
    try:
        opened = opened_sources(searches)
    except RunConflict as exc:
        raise OutcomeConflict('Missing or failed source research. Inspect native page-open evidence.') from exc
    for index, key in enumerate(answer['source_checks']):
        if urls.get(key) not in opened:
            raise OutcomeConflict(f'Missing matching source page opens for source_checks[{index}].')
