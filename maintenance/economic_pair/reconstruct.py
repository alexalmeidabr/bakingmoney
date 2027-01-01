"""Candidate B. Accept only the three independently pinned, synthetic parent records."""
from json import JSONEncoder

from agentic_review_provenance import canonical_hash
from economic_review import challenge_input_hash, validate_model_inputs
from subscription_evidence import checked_json


# This order is part of the fixture contract. Child objects and arrays retain their
# original wire order, including every field of every source in the manifest.
PARENTS = ('assignment.json', 'request.json', 'response.json')
FRESH_FIELDS = ('fresh_review', 'scenario_runs', 'core_evidence_pack', 'key_variables',
                'key_variable_review_packet', 'final_base_reconciliation')


def _serialize(value):
    encoder = JSONEncoder(ensure_ascii=False, allow_nan=False, sort_keys=False,
                          indent=2, separators=(',', ': '))
    return (''.join(encoder.iterencode(value)) + '\n').encode('utf-8')


def reconstruct(files):
    if set(files) != set(PARENTS):
        raise ValueError('Expected only the three original dependencies')
    scope = checked_json(files['assignment.json'])
    request = checked_json(files['request.json'])
    response = checked_json(files['response.json'])
    if not all(isinstance(obj, dict) for obj in (scope, request, response)):
        raise ValueError('Expected JSON objects for all three dependencies')
    if (scope['role'] != 'economic_challenger' or scope['read_only'] is not True
            or request['work_review_run_id'] != scope['run_id']
            or type(request['base_version_id']) is not int or type(scope['selected']) is not int
            or request['base_version_id'] != scope['selected']
            or request['dry_run'] is not True or response['dry_run'] is not True
            or response['status'] != 'economic_context_only' or response['save_permitted'] is not False):
        raise ValueError('Wrong assignment or non-preview context')
    review = request['economic_review']
    if not isinstance(review, dict) or {'context', 'challenge', 'fresh_material'} & review.keys():
        raise ValueError('Expected the original pre-context request')
    context = response['economic_review_context']
    review['context'] = context
    validate_model_inputs(request, context['aggregate'], scope['retained'])

    sources = request['evidence_provenance']['source_manifest']
    if 'fresh_review' in request:
        material = {field: request[field] for field in FRESH_FIELDS}
        material['source_manifest'] = sources
        work = {**review, 'fresh_material': material}
        challenge_input = work
    else:
        work = dict(economic_review=review, source_manifest=sources)
        challenge_input = review
    if (challenge_input_hash(challenge_input) != scope['challenge_hash']
            or canonical_hash(work) != scope['input_hash']):
        raise ValueError('Changed challenge or private input binding')
    return {'economic-before.json': _serialize(review), 'challenge-work.json': _serialize(work)}
