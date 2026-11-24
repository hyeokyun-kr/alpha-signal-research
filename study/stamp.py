"""Timestamp a study step: hash the listed files into one manifest and get RFC 3161 stamps for it.

  python3 study/stamp.py PROTOCOL           # protocol + all study code, before the selection run
  python3 study/stamp.py PICK               # the selection result and pick, before the holdout run

The manifest study/stamps/<NAME>.json lists the SHA-256 of each file; its own SHA-256 is what the two
timestamp authorities sign (same method as the ledger's records, see record.py).
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import record  # noqa: E402

STUDY = ROOT / 'study'
SETS = {
    'PROTOCOL': ['PROTOCOL.md', 'PLAN.md', 'fetch_krx.py', 'build_prices.py', 'rules.py', 'backtest.py',
                 'candidates.py', 'test_rules.py', 'test_backtest.py', 'stamp.py'],
    'PICK': ['results/pick.json', 'results/selection.json', 'results/pick_run1.json', 'results/selection_run1.json',
             'results/data_checks.json', 'results/data_checks_run1.json', 'build_prices.py', 'check_data.py', 'PROTOCOL.md'],
}


def main(name):
    out_dir = STUDY / 'stamps'
    out_dir.mkdir(exist_ok=True)
    manifest_path = out_dir / f'{name}.json'
    if manifest_path.exists():
        raise SystemExit(f'{manifest_path} exists: a stamp is never redone')
    files = {f: hashlib.sha256((STUDY / f).read_bytes()).hexdigest() for f in SETS[name]}
    manifest = dict(name=name, created_at=datetime.now(timezone.utc).isoformat(timespec='seconds'), sha256=files)
    data = (json.dumps(manifest, indent=1) + '\n').encode()
    manifest_path.write_bytes(data)
    digest, stamps = record.timestamp(data, out_dir / name)
    (out_dir / f'{name}.stamps.json').write_text(json.dumps(dict(manifest=manifest_path.name, sha256=digest,
                                                                 stamped=stamps), indent=1) + '\n')
    print(json.dumps(stamps, indent=1))


if __name__ == '__main__':
    main(sys.argv[1])
