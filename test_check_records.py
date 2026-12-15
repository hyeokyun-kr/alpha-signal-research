"""Small offline tests for the coverage report."""
from hashlib import sha256
import json

from check_records import MODELS, check, review_status


def test_coverage_and_integrity(tmp_path):
    for name in ('records', 'stamps'):
        (tmp_path / name).mkdir()
    record = tmp_path / 'records/2026-12-14.json'
    stamp = tmp_path / 'stamps' / record.name
    record.write_text(json.dumps(dict(
        run_day=record.stem, llm_targets={'symbols': ['A']},
        llm_reviews={MODELS[0]: {'error': 'ValueError: HTTP 401'},
                     MODELS[1]: {'candidates': [{'symbol': 'A'}]}},
        counts={'watchlist': 0, 'entries_after_market_rule': 0},
        watchlist=[], entries_after_market_rule=[])))
    assert check(tmp_path)[0]['stamp_ok'] == 0
    stamp.write_text(json.dumps(dict(record=record.name, sha256=sha256(record.read_bytes()).hexdigest(),
                                     stamped={'digicert': dict(granted=True, imprint_matches=True),
                                              'freetsa': dict(error='HTTP 500')})))
    totals, _ = check(tmp_path)
    assert totals['stamp_ok'] == totals['digicert'] == 1
    assert totals['freetsa'] == 0
    assert totals[MODELS[0] + ' HTTP 401'] == totals[MODELS[1] + ' ok'] == 1
    record.write_text(record.read_text() + '\n')
    assert check(tmp_path)[0]['stamp_ok'] == 0


def test_complete_review_needs_matching_symbols():
    assert review_status({'candidates': [{'symbol': 'B'}]}, ['A']) == 'incomplete'
    assert review_status({'error': 'ValueError: invalid output'}, ['A']) == 'validation'
    assert review_status(None, ['A']) == 'missing'
