"""Synthetic economics comparison. Executed in each disposable checkout by rehearse."""
import json
from agentic_review_provenance import blind_reviewer_input, canonical_hash
from test_economic_review import EconomicReviewTests, build_review, rebind, web_server
from test_economic_contract_submission import CompatibleSubmissionTests
from economic_review import review_context


def compare():
    result = {}
    for case in ('operating', 'v2', 'financial', 'legacy'):
        fixture = CompatibleSubmissionTests() if case == 'v2' else EconomicReviewTests()
        try:
            fixture.setUp()
            if case == 'v2':
                response = fixture.final_dry_run()
            else:
                body = {**fixture.payload, 'dry_run': True}
                if case == 'legacy':
                    body = fixture.legacy_checkpoint(compressed=True)[0]
                elif case == 'financial':
                    review = build_review(body, kind='financial')
                    body['key_variable_review_packet']['base_case']['metrics']['common_equity'] = {
                        'value': 1500, 'unit': 'USD million'}
                    base = body['key_variable_review_packet']['base_case']
                    db = fixture.fixture
                    rows = db.conn.execute(
                        "SELECT id, variable_text, variable_type, driver_category FROM analysis_version_key_variables "
                        "WHERE analysis_version_id = ? ORDER BY id", (db.version_id,)).fetchall()
                    packet = blind_reviewer_input('TEST', db.version_id, body['core_evidence_pack'], base, rows)
                    proof = body['review_provenance']
                    proof['input_hash'] = canonical_hash(packet)
                    for reviewer in proof['reviewers']:
                        reviewer['input_hash'] = proof['input_hash']
                    review['context'] = review_context(body, review['context']['aggregate'], [1, 2, 3, 4, 5])
                    body['economic_review'] = rebind(review)
                body['dry_run'] = True
                response = web_server.submit_agent_scenarios(fixture.fixture.conn, 'TEST', body)
            assert response['dry_run']
            receipt = response['economic_review_receipt']
            expected = 'grandfathered_original_pins' if case == 'legacy' else 'identities_validated_review_recorded'
            assert receipt['status'] == expected
            version = {'legacy': None, 'v2': 'economic_review_v2'}.get(case, 'economic_review_v1')
            assert receipt.get('version') == version and response['run_count'] == 5
            result[case] = {k: response[k] for k in (
                'run_count', 'retained_run_count', 'outlier_pass_indices', 'scenarios',
                'scenario_set_expected_price', 'scenario_set_expected_cagr', 'probability_meta',
                'score_methodology', 'support_preview', 'rating_status', 'scenario_set_rating_preview')}
            result[case]['receipt'] = [receipt.get('version'), receipt['status']]
        finally:
            fixture.doCleanups()
    return result


if __name__ == "__main__":
    print(json.dumps(compare(), sort_keys=True, allow_nan=False))
