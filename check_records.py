"""Read-only coverage check. Run python3 check_records.py [--through YYYY-MM-DD].

Checks local SHA-256 and the recorder's timestamp summaries. Does not authenticate
the certificate chains, fetch prices, resubmit calls, or score returns.
"""
import argparse
from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODELS = ('claude-opus-5-5', 'gpt-6.1-sol')
AUTHORITIES = ('freetsa', 'digicert')


def review_status(review, targets):
    if not review:
        return 'missing'
    error = review.get('error') or ''
    if 'HTTP 401' in error:
        return 'HTTP 401'
    if error:
        return 'validation' if error.startswith('ValueError:') and 'HTTP' not in error else 'other error'
    symbols = [c.get('symbol') for c in review.get('candidates') or []]
    if not targets or len(symbols) != len(targets) or set(symbols) != set(targets):
        return 'incomplete'
    return 'ok'


def check(root=ROOT, through=None):
    totals = Counter()
    issues = []
    for path in sorted((root / 'records').glob('20*.json')):
        day = date.fromisoformat(path.stem)
        if through and day > through:
            continue
        data = path.read_bytes()
        rec = json.loads(data)
        if rec['run_day'] != path.stem:
            raise ValueError(f'Date mismatch in {path.name}')
        manifest = root / 'stamps' / path.name
        stamp = json.loads(manifest.read_bytes()) if manifest.is_file() else {}
        matches = (stamp.get('record') == path.name and
                   stamp.get('sha256') == hashlib.sha256(data).hexdigest())
        totals['records'] += 1
        notes = []
        valid = 0
        for name in AUTHORITIES:
            reply = (stamp.get('stamped') or {}).get(name) or {}
            if matches and reply.get('granted') and reply.get('imprint_matches'):
                valid += 1
                totals[name] += 1
            else:
                notes.append(name + ' unavailable')
        if valid:
            totals['stamp_ok'] += 1
        else:
            notes.append('no matching stamp' if matches else 'missing manifest or hash mismatch')
        for model in MODELS:
            status = review_status((rec.get('llm_reviews') or {}).get(model), rec['llm_targets']['symbols'])
            totals[model + ' ' + status] += 1
            if status != 'ok':
                notes.append(model + ' ' + status)
        for field in ('watchlist', 'entries_after_market_rule'):
            size = len(rec[field])
            if size != rec['counts'][field]:
                raise ValueError(f'{day} inconsistent {field}')
            totals[field + ' days'] += int(size > 0)
        if rec['entries_after_market_rule']:
            notes.append(f"buy list {len(rec['entries_after_market_rule'])} (as of {rec['as_of']})")
        if notes:
            issues.append(f"{day}  " + ', '.join(notes))
    return totals, issues


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--through', type=date.fromisoformat)
    totals, notes = check(through=parser.parse_args().through)
    for name, count in sorted(totals.items()):
        print(f'{name}  {count}')
    for line in notes:
        print(line)
    if not totals['records'] or totals['stamp_ok'] != totals['records']:
        raise SystemExit('No records or one or more records failed the timestamp check.')
