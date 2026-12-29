"""Validate the evidence trail for a full v2 Work review.

The coordinator opens sources and adjudicates the claims. These checks bind
its structured record and those of the three agents to the submitted pack.
"""

from datetime import date
from urllib.parse import urlsplit

from analysis_service import AnalysisValidationError
from agentic_review_provenance import _require, _text, canonical_hash


EVIDENCE_ROLES = ("assembler", "omission_auditor", "claim_verifier")
CLAIM_KINDS = {"reported_fact", "management_guidance", "announced_unrealized",
               "derived_fact", "third_party_context"}
COVERAGE_TOPICS = ("reporting_and_guidance", "operations_and_segments",
                   "cash_flow_and_capex", "funding_debt_and_leases",
                   "capital_structure_and_dilution", "contracts_and_customers",
                   "acquisitions_and_investments", "other_material_developments")


def _iso_date(value, field):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (TypeError, ValueError):
        pass
    _require(False, f"{field} must be a YYYY-MM-DD date")


def _records(items, key, label):
    _require(isinstance(items, list), f"{label} must be an array")
    indexed = {}
    for item in items:
        identifier = item.get(key) if isinstance(item, dict) else None
        _require(_text(identifier) and identifier not in indexed,
                 f"{label} needs distinct nonempty {key} values")
        indexed[identifier] = item
    return indexed


def _web_url(value):
    if not _text(value):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in ("http", "https") and bool(parsed.hostname)
    except ValueError:
        return False


def pack_claims(pack):
    """Map every factual entry in the normalized pack to a stable JSON pointer."""
    claims = {}
    for field, value in pack.items():
        if field == "reporting_context":
            for key, item in value.items():
                path = f"/reporting_context/{key}"
                if isinstance(item, list):
                    claims.update({f"{path}/{i}": text for i, text in enumerate(item)})
                else:
                    claims[path] = item
        elif isinstance(value, list) and field != "sources":
            claims.update({f"/{field}/{i}": text for i, text in enumerate(value)})
    return claims


def evidence_research_input(pack, source_manifest):
    """The assembler and omission auditor receive this input independently."""
    return {"symbol": pack["symbol"], "as_of": pack["as_of"],
            "source_manifest": source_manifest}


def evidence_verifier_input(research_input, pack, claims, assembler, auditor, source_manifest):
    """The verifier receives the candidate and both independent first passes."""
    return {"research_input": research_input, "core_evidence_pack": pack,
            "claims": claims, "assembler": assembler, "omission_auditor": auditor,
            "source_manifest": source_manifest}


def _require_string(value, field_name):
    if not isinstance(value, str):
        raise AnalysisValidationError(f"Core Evidence Pack field {field_name} must be a string")
    return value


def _require_string_list(value, field_name):
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise AnalysisValidationError(f"Core Evidence Pack field {field_name} must be an array of strings")
    return list(value)


def _reject_unexpected_keys(value, allowed_keys, field_name):
    extras = sorted(set(value.keys()) - set(allowed_keys))
    if extras:
        raise AnalysisValidationError(f"Core Evidence Pack field {field_name} has unexpected key(s): {', '.join(extras)}")


def validate_pack_structure(payload, symbol, *, normalize_symbol=None):
    """Use the submission schema before verification. Supervised inputs require the exact symbol."""
    if not isinstance(payload, dict):
        raise AnalysisValidationError("Core Evidence Pack must be a JSON object")
    _reject_unexpected_keys(
        payload,
        {
            "symbol",
            "as_of",
            "reporting_context",
            "guidance_and_outlook",
            "segment_and_operating_facts",
            "cash_flow_and_balance_sheet",
            "capital_structure_and_dilution",
            "material_recent_developments",
            "valuation_context",
            "sources",
        },
        "root",
    )
    normalized = {
        "symbol": _require_string(payload.get("symbol"), "symbol"),
        "as_of": _require_string(payload.get("as_of"), "as_of"),
    }
    actual = normalized["symbol"]
    if normalize_symbol is not None:
        actual, symbol = normalize_symbol(actual), normalize_symbol(symbol)
    if actual != symbol:
        raise AnalysisValidationError("Core Evidence Pack symbol does not match requested symbol")
    reporting = payload.get("reporting_context")
    if not isinstance(reporting, dict):
        raise AnalysisValidationError("Core Evidence Pack reporting_context must be an object")
    _reject_unexpected_keys(
        reporting,
        {"latest_reporting_period", "latest_release_date", "material_facts"},
        "reporting_context",
    )
    normalized["reporting_context"] = {
        "latest_reporting_period": _require_string(reporting.get("latest_reporting_period"), "reporting_context.latest_reporting_period"),
        "latest_release_date": _require_string(reporting.get("latest_release_date"), "reporting_context.latest_release_date"),
        "material_facts": _require_string_list(reporting.get("material_facts"), "reporting_context.material_facts"),
    }
    normalized["guidance_and_outlook"] = _require_string_list(payload.get("guidance_and_outlook"), "guidance_and_outlook")
    normalized["segment_and_operating_facts"] = _require_string_list(payload.get("segment_and_operating_facts"), "segment_and_operating_facts")
    normalized["cash_flow_and_balance_sheet"] = _require_string_list(payload.get("cash_flow_and_balance_sheet"), "cash_flow_and_balance_sheet")
    normalized["capital_structure_and_dilution"] = _require_string_list(payload.get("capital_structure_and_dilution"), "capital_structure_and_dilution")
    normalized["material_recent_developments"] = _require_string_list(payload.get("material_recent_developments"), "material_recent_developments")
    normalized["valuation_context"] = _require_string_list(payload.get("valuation_context"), "valuation_context")
    sources = payload.get("sources")
    if not isinstance(sources, list):
        raise AnalysisValidationError("Core Evidence Pack sources must be an array")
    normalized_sources = []
    for idx, source in enumerate(sources):
        if not isinstance(source, dict):
            raise AnalysisValidationError(f"Core Evidence Pack sources[{idx}] must be an object")
        _reject_unexpected_keys(source, {"title", "date", "source_type", "url"}, f"sources[{idx}]")
        normalized_sources.append(
            {
                "title": _require_string(source.get("title"), f"sources[{idx}].title"),
                "date": _require_string(source.get("date"), f"sources[{idx}].date"),
                "source_type": _require_string(source.get("source_type"), f"sources[{idx}].source_type"),
                "url": _require_string(source.get("url"), f"sources[{idx}].url"),
            }
        )
    normalized["sources"] = normalized_sources
    return normalized


def _pack_dates(pack):
    as_of = _iso_date(pack.get('as_of'), 'Core Evidence Pack as_of')
    release = _iso_date(pack['reporting_context'].get('latest_release_date'), 'Latest release date')
    _require(release <= as_of, 'Latest release date is after the pack as_of date')
    return as_of


def validate_supervised_pack(payload, symbol):
    pack = validate_pack_structure(payload, symbol)
    # An amendment can introduce sources for fresh review, but must be
    # capable of matching a dated, accessible manifest at this cutoff.
    as_of = _pack_dates(payload)
    _require(payload['sources'], 'Core Evidence Pack requires accessible sources')
    for source in payload['sources']:
        _require(_web_url(source['url']) and _iso_date(source['date'], 'Pack source date') <= as_of,
                 'Pack source requires a web URL and a date no later than as_of')
    for path, text in pack_claims(pack).items():
        _require(text.strip(), f'Nonblank evidence claim required at {path}')


def validate_source_inventory(manifest, as_of):
    """Check immutable source metadata before either first pass is scheduled."""
    sources = _records(manifest, "source_id", "Evidence source manifest")
    accessible = {}
    urls = set()
    for source_id, source in sources.items():
        url = source.get("url")
        _require(_web_url(url) and url not in urls and _text(source.get("document_id")),
                 f"Evidence source {source_id} needs a distinct URL and document identity")
        urls.add(url)
        published = _iso_date(source.get("published_on"), f"{source_id}.published_on")
        checked = _iso_date(source.get("checked_on"), f"{source_id}.checked_on")
        _require(published <= checked <= as_of,
                 f"Evidence source {source_id} has inconsistent publication/check dates")
        status = source.get("status")
        _require(status in ("accessible", "unavailable", "superseded"),
                 f"Evidence source {source_id} has an invalid status")
        if status == "accessible":
            _require(_text(source.get("source_type"))
                     and type(source.get("primary")) is bool,
                     f"Evidence source {source_id} needs its source type and primary designation")
            accessible[source_id] = source
    return accessible


def _validate_sources(pack, manifest, as_of):
    accessible = validate_source_inventory(manifest, as_of)
    by_url = {source["url"]: source for source in accessible.values()}
    _require(pack["sources"], "Core Evidence Pack requires accessible sources")
    for source in pack["sources"]:
        entry = by_url.get(source["url"])
        _require(entry and entry["published_on"] == source["date"],
                 f"Pack source {source['url']} lacks a matching accessible dated manifest entry")
    return accessible


def _validate_claims(pack, claims, sources):
    rows = _records(claims, "path", "Evidence claim ledger")
    expected = pack_claims(pack)
    _require(rows.keys() == expected.keys(),
             "Evidence claim ledger must cover every pack entry exactly once")
    pack_urls = {source["url"] for source in pack["sources"]}
    for path, claim in rows.items():
        _require(claim.get("text") == expected[path],
                 f"Evidence claim text differs from the pack at {path}")
        kind = claim.get("kind")
        _require(isinstance(kind, str) and kind in CLAIM_KINDS,
                 f"Evidence claim {path} needs a factual claim type")
        _require(_text(claim.get("period")) and _text(claim.get("units")),
                 f"Evidence claim {path} needs its period and units (or not applicable)")
        if kind == "derived_fact":
            _require(_text(claim.get("calculation")), f"Derived evidence claim {path} needs its calculation")
        anchors = _records(claim.get("anchors"), "source_id", f"Evidence anchors for {path}")
        _require(anchors, f"Evidence claim {path} lacks source support")
        primary = False
        for source_id, anchor in anchors.items():
            source = sources.get(source_id)
            _require(source and source["url"] in pack_urls
                     and _text(anchor.get("location")) and _text(anchor.get("source_detail")),
                     f"Evidence claim {path} needs an accessible pack source with a passage or table locator")
            primary |= source["primary"]
        _require(primary or kind == "third_party_context",
                 f"Evidence claim {path} requires primary-source support")
    release_path = "/reporting_context/latest_release_date"
    _require(any(sources[anchor["source_id"]]["published_on"] == expected[release_path]
                 and sources[anchor["source_id"]]["primary"]
                 for anchor in rows[release_path]["anchors"]),
             "The latest report release date must match a primary source")
    return rows


def validate_supervised_draft(assembler):
    """Check each original draft citation against its own draft, before lead edits."""
    draft = assembler['draft_pack']
    claims = pack_claims(draft)
    rows = _records(assembler['draft_claims'], 'path', 'Assembler draft claims')
    _require(rows.keys() == claims.keys(), 'Assembler draft claims must cover the draft pack')
    for path, row in rows.items():
        _require(_text(row.get('text')) and row['text'] == claims[path],
                 f'Assembler draft claim text differs at {path}')
        kind = row.get('kind')
        _require(isinstance(kind, str) and kind in CLAIM_KINDS and _text(row.get('period'))
                 and _text(row.get('units')) and (kind != 'derived_fact' or _text(row.get('calculation'))),
                 f'Incomplete assembler draft claim at {path}')
        # A source cited in the draft can legitimately be dropped from the final pack.
        anchors = _records(row.get('anchors'), 'source_id', f'Assembler draft anchors for {path}')
        _require(anchors and all(_text(a.get('location')) and _text(a.get('source_detail'))
                                 for a in anchors.values()), f'Missing assembler draft citation at {path}')


def validate_evidence_candidate(candidate):
    """Check the complete verifier input before dispatch, without a verifier verdict."""
    fields = {'research_input', 'core_evidence_pack', 'claims', 'assembler', 'omission_auditor', 'source_manifest'}
    _require(isinstance(candidate, dict) and set(candidate) == fields,
             'Candidate must contain the complete six-part evidence_verifier_input')
    pack = candidate['core_evidence_pack']
    _require(isinstance(pack, dict) and _text(pack.get('symbol'))
             and isinstance(pack.get('reporting_context'), dict)
             and isinstance(pack.get('sources'), list), 'Candidate requires a dated Core Evidence Pack')
    as_of = _pack_dates(pack)
    sources = _validate_sources(pack, candidate['source_manifest'], as_of)
    claims = _validate_claims(pack, candidate['claims'], sources)
    research = candidate['research_input']
    _require(isinstance(research, dict) and set(research) == {'symbol', 'as_of', 'source_manifest'}
             and research['symbol'] == pack['symbol'] and research['as_of'] == pack['as_of'],
             'Research inventory must match the candidate company and cutoff')
    seed = _records(research['source_manifest'], 'source_id', 'Original research inventory')
    final = _records(candidate['source_manifest'], 'source_id', 'Final source manifest')
    _require(seed and all(final.get(key) == value for key, value in seed.items()),
             'Final manifest must preserve the original source inventory identities and metadata')
    _validate_first_pass_outputs(pack, candidate['assembler'], candidate['omission_auditor'], sources)
    for role in ('assembler', 'omission_auditor'):
        findings = _records(candidate[role].get('findings'), 'id', role + ' findings')
        _require(all(_text(row.get('detail')) for row in findings.values()), role + ' findings need descriptions')
    return dict(version='evidence_candidate_v1', status='ready_for_independent_verification',
                verifier_input_hash=canonical_hash(candidate), pack_hash=canonical_hash(pack),
                claim_count=len(claims), source_count=len(sources), evidence_verified=False,
                scope='Structure and references only; source content, independence and claim support require the full evidence preflight.')


def _validate_first_pass_outputs(pack, assembler, auditor, sources):
    _require(isinstance(assembler, dict) and isinstance(auditor, dict),
             'Original assembler and omission-auditor outputs are required')
    draft = assembler.get('draft_pack')
    _require(isinstance(draft, dict) and draft.get('symbol') == pack['symbol']
             and draft.get('as_of') == pack['as_of'] and isinstance(draft.get('reporting_context'), dict),
             'Evidence assembler needs its dated draft pack')
    draft_claims = _records(assembler.get('draft_claims'), 'path', 'Assembler draft claims')
    _require(draft_claims and draft_claims.keys() == pack_claims(draft).keys(),
             'Assembler draft claims must cover the draft pack')
    return validate_audit_coverage(auditor, sources)


def validate_audit_coverage(auditor, sources=None):
    # Independent discovery may introduce new IDs before the lead assembles
    # the final manifest. At verification every reference must resolve.
    coverage = _records(auditor.get('coverage'), 'topic', 'Evidence audit coverage')
    _require(set(coverage) == set(COVERAGE_TOPICS), 'Evidence audit must address every coverage topic')
    _require(all(row.get('status') in ('reviewed', 'gap', 'not_applicable') and _text(row.get('detail'))
                 for row in coverage.values()),
             'Evidence audit coverage needs a disposition and explanation for each topic')
    for topic, row in coverage.items():
        if row['status'] == 'reviewed':
            references = row.get('source_ids')
            _require(isinstance(references, list) and references
                     and all(_text(item) and (sources is None or item in sources) for item in references),
                     f'Reviewed coverage topic {topic} needs accessible source IDs')
    return coverage


def validate_findings(items, role):
    findings = _records(items, "id", f"{role} findings")
    for identifier, finding in findings.items():
        _require(_text(finding.get("detail")), f"{role} finding {identifier} needs a description")
    return findings


def validate_verifier_checks(report, claim_rows):
    checks = _records(report.get("checks"), "path", "Evidence verifier checks")
    _require(checks.keys() == claim_rows.keys(),
             "Evidence verifier must check every final claim once")
    _require(all(check.get("status") == "supported" and _text(check.get("detail"))
                 for check in checks.values()),
             "Evidence verifier has unsupported or unresolved final claims")


def validate_evidence_provenance(pack, proof):
    """Validate evidence preflight and full review inputs using the same rules."""
    _require(isinstance(proof, dict), "A full v2 review requires evidence_provenance")
    as_of = _iso_date(pack["as_of"], "Core Evidence Pack as_of")
    release = _iso_date(pack["reporting_context"]["latest_release_date"], "Latest release date")
    _require(release <= as_of, "Latest release date is after the pack as_of date")
    pack_hash = canonical_hash(pack)
    _require(proof.get("pack_hash") == pack_hash,
             "Evidence provenance pack hash differs from the submitted pack")
    manifest = proof.get("source_manifest")
    sources = _validate_sources(pack, manifest, as_of)
    seed_ids = proof.get("research_source_ids")
    _require(isinstance(seed_ids, list) and seed_ids and all(_text(item) for item in seed_ids)
             and len(set(seed_ids)) == len(seed_ids)
             and set(seed_ids) <= {item["source_id"] for item in manifest},
             "Evidence research_source_ids must identify the original source inventory")
    seed_sources = {row["source_id"]: row for row in manifest}
    claims = proof.get("claims")
    claim_rows = _validate_claims(pack, claims, sources)
    agents = _records(proof.get("agents"), "role", "Evidence agent artifacts")
    _require(set(agents) == set(EVIDENCE_ROLES), "All three evidence agent roles are required")
    run_ids = [agents[role].get("run_id") for role in EVIDENCE_ROLES]
    _require(all(_text(run_id) for run_id in run_ids) and len(set(run_ids)) == len(EVIDENCE_ROLES),
             "Evidence agent run IDs must be nonempty and distinct")
    research_input = evidence_research_input(pack, [seed_sources[source_id] for source_id in seed_ids])
    research_hash = canonical_hash(research_input)
    outputs = {}
    for role in EVIDENCE_ROLES:
        agent = agents[role]
        output = agent.get("output")
        _require(isinstance(output, dict), f"Evidence role {role} needs its original structured output")
        if role == "claim_verifier":
            verifier_input = evidence_verifier_input(
                research_input, pack, claims, outputs["assembler"], outputs["omission_auditor"], manifest,
            )
            input_hash = canonical_hash(verifier_input)
        else:
            _require(agent.get("independent_first_pass") is True,
                     f"Evidence role {role} must attest to an independent first pass")
            input_hash = research_hash
        _require(agent.get("input_hash") == input_hash,
                 f"Evidence role {role} input hash differs from its required input")
        outputs[role] = output

    coverage = _validate_first_pass_outputs(pack, outputs['assembler'], outputs['omission_auditor'], sources)
    validate_verifier_checks(outputs["claim_verifier"], claim_rows)

    lead = proof.get("lead")
    _require(isinstance(lead, dict) and lead.get("pack_hash") == pack_hash
             and type(lead.get("unresolved_material_count")) is int
             and lead["unresolved_material_count"] == 0,
             "Evidence lead must attest to the final pack and zero unresolved material errors")
    findings = {}
    for role, output in outputs.items():
        for identifier, finding in validate_findings(output.get("findings"), role).items():
            findings[(role, identifier)] = finding
    resolutions = _records(lead.get("resolutions"), "finding_ref", "Evidence lead resolutions")
    _require(set(resolutions) == {f"{role}/{identifier}" for role, identifier in findings},
             "Evidence lead must resolve every agent finding exactly once")
    _require(all(row.get("disposition") in ("corrected", "dismissed_with_evidence", "disclosed_gap")
                 and _text(row.get("detail")) for row in resolutions.values()),
             "Evidence findings must have a resolved disposition and explanation")
    gaps = _records(lead.get("gaps"), "id", "Evidence lead gaps")
    _require(all(_text(row.get("detail")) and _text(row.get("modeling_impact"))
                 for row in gaps.values()),
             "Evidence gaps need a description and modeling impact")
    _require(all(any(gap.get("topic") == topic for gap in gaps.values())
                 for topic, row in coverage.items() if row["status"] == "gap"),
             "Evidence audit coverage gaps must be disclosed by the lead")
    for row in resolutions.values():
        if row["disposition"] == "disclosed_gap":
            gap_id = row.get("gap_id")
            _require(_text(gap_id) and gap_id in gaps,
                     "A disclosed finding gap must identify its lead gap record")
    return {"status": "structurally_validated", "pack_hash": pack_hash,
            "source_manifest_hash": canonical_hash(manifest), "claim_count": len(claim_rows),
            "source_count": len(sources), "agent_run_ids": dict(zip(EVIDENCE_ROLES, run_ids)),
            "finding_count": len(findings), "gap_count": len(gaps)}
