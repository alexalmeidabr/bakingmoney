"""Closed acceptance cases. No dependency on either writer or the guide generator."""

BASE = "6bf806aa2782d2dc68d4742fd303cd0a11fde5bc"
CASES = tuple(f"{route}-{variant}" for route in ("fresh", "targeted")
              for variant in ("operating_v1", "financial_v1", "operating_v2"))
VARIABLES = ("variable_evidence", "variable_challenger", "variable_impact")
SCENARIOS = tuple("scenario_" + c for c in "abcde")
ROLES = ("evidence_assembler", "omission_auditor", "evidence_verifier",
         *VARIABLES, "lead", *SCENARIOS, "economic_challenger")


def destinations(role):
    result = [role + ".json"]
    if role == "evidence_assembler":
        result.extend(("growth_trajectory.json", "cash_reconciliation.json"))
    if role in SCENARIOS:
        result.extend((role + "_financials.json", role + ".md"))
    return result


SCENARIO_FILES = tuple(name for role in SCENARIOS for name in destinations(role))

# Each row changes one input to an otherwise frozen comparison. Expected outcomes
# are deliberately separate from mutation code and from the observed validators.
# decision (or A/B pair), reason, disposition of the comparison
READY = "files_ready_for_role_validation"
FILE_CASES = {
    "additional-note": (READY, READY, "match"),
    "additional-plan": (READY, READY, "match"),
    "missing-original": ("required", "required", "hold"),
    "missing-v2-policy": ("conditional", "conditional", "hold"),
    "missing-capture": ("dependency", "dependency", "hold"),
    "missing-note": ("required", "required", "hold"),
    "duplicate": ("overlap", "overlap", "hold"),
    "input-overlap": ("overlap", "overlap", "hold"),
    "case-alias": ("overlap", "overlap", "hold"),
    "wrong-format": ("format", "format", "hold"),
    "bad-json": ("syntax", "syntax", "hold"),
    "reserved-name": ("portable", "portable", "hold"),
    "path-escape": ("portable", "portable", "hold"),
    "hard-link": ("linked", "linked", "hold"),
    "local-241": ("portable", "portable", "hold"),
    "archive-121": ("archive-name", "archive-name", "hold"),
    "archive-metadata": ("archive-name", "archive-name", "hold"),
    "archive-501": ("receipt-limit", "receipt-limit", "hold"),
    "stale-plan": ("plan", "plan", "hold"),
    "injected-peer": ("restricted", "restricted", "hold"),
    "substitution": ("changed", "changed", "hold"),
    "reference-damage": ("changed", READY, "hold"),
    "copy-corruption": (READY, "changed", "fallback"),
    "interrupted-copy": (READY, "required", "fallback"),
    "lost-archive": ("archive", "archive", "hold"),
}

# A decision here is an offline gate observation, never permission to act.
GATES = {
    "fresh-leak": "isolation",
    "late-omission": "omission",
    "no-change": "zero",
    "supplement": "zero",
    "verified-edit": "five",
    "unverified-edit": "verification",
    "different-base": "base",
    "model-only": "economics",
    "open-objection": "objection",
    "missing-author": "originals",
    "missing-excluded": "originals",
    "unsupported-sector": "sector",
    "false-completion": "authority",
    "missing-scope": "challenge",
    "missing-asset-scope": "challenge",
    "unfunded": "funding",
    "inverted": "midpoints",
    "equal": "midpoints",
    "nonfinite": "midpoints",
    "budget-spent": "budget",
    "stale-heartbeat": "unknown-host",
    "uncertain-activation": "unknown-host",
    "different-approval": "approval",
    "lost-ack": "unknown-host",
    "duplicate-return": "duplicate",
    "ambiguous-save": "reconcile",
    "missing-receipt": "custody",
    "intact-retrieval": "inspect-only",
}

# Ordered reference group, path, length and raw digest at the #197 baseline.
ROOTS = {
    "fresh-operating_v1": "1f3a0bd4e14c6026b1c3170732267ed900c7daad892555d294335bafed5dfbbb",
    "fresh-financial_v1": "592dcec65301207ad5daabb005a1053bbba87ae1c2463e1720ededc85e1e4eaf",
    "fresh-operating_v2": "695edbe509b74def1a04a1f02a6e758457f39ab094854228a1c96792a9ba0734",
    "targeted-operating_v1": "a5c0133b8ef83fcd053bde47c5f42dce12d6d954ec2153f3492cea4bb4de518d",
    "targeted-financial_v1": "a780d31df229338f9ec20a9d3467a8de1baa1b68d1a2a9723d52a66545736a6c",
    "targeted-operating_v2": "7866bc6308e34db786114e47311b34ee09f17d1375cd924450dec006375c1256"
}
