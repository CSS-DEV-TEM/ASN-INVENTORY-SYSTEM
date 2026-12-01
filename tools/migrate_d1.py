"""Explicit backup/import/verification. Never selects the app's live backend."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pandas as pd
import schema


def digest(tables):
    return hashlib.sha256(json.dumps(tables, ensure_ascii=False, sort_keys=True,
                                      separators=(',', ':')).encode('utf-8')).hexdigest()


def export_snapshot(path):
    import d1_backend as db
    tables = {}
    for key, cfg in schema.SHEETS.items():
        # D1 failures raise instead of becoming empty tables.
        frame = db.get_df(key)
        missing = set(cfg['headers']) - set(frame.columns)
        if missing:
            raise RuntimeError(f'{key}: missing columns; repair the source schema before export')
        tables[key] = frame.reindex(columns=cfg['headers']).fillna('').astype(str).to_dict('records')
    payload = {'schema_version': 1, 'created_at': datetime.now(timezone.utc).isoformat(),
               'tables': tables, 'sha256': digest(tables)}
    path.parent.mkdir(parents=True, exist_ok=True)
    # Never overwrite an existing backup by accident.
    with path.open('x', encoding='utf-8') as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
    print('Backup saved. Keep this file private; it includes operator/settings records.')
    for key, rows in tables.items():
        print(f'{key}: {len(rows)} rows')


def load_snapshot(path):
    payload = json.loads(path.read_text(encoding='utf-8'))
    if payload.get('schema_version') != 1 or set(payload.get('tables', {})) != set(schema.SHEETS):
        raise ValueError('Backup schema does not match this app')
    if digest(payload['tables']) != payload.get('sha256'):
        raise ValueError('Backup checksum mismatch')
    frames = {}
    import d1_backend as db
    for key, rows in payload['tables'].items():
        if any(set(row) != set(schema.SHEETS[key]['headers']) for row in rows):
            raise ValueError(f'{key}: unexpected backup columns')
        frame = pd.DataFrame(rows, columns=schema.SHEETS[key]['headers']).fillna('').astype(str)
        db._records(key, frame)  # Reject duplicate/blank IDs before any cloud write.
        frames[key] = frame
    return frames


def target_status(label):
    import d1_backend as db
    status = db._request({'op': 'status'})
    if status.get('environment') != 'test' or status.get('database_label') != label:
        raise RuntimeError('Target does not match the named TEST environment. No data was imported.')
    return status


def import_snapshot(path, label):
    import d1_backend as db
    frames = load_snapshot(path)
    status = target_status(label)
    if any(table['count'] for table in status['tables'].values()):
        raise RuntimeError('Import requires an empty test database. Existing records were not changed.')
    with db.transaction():
        for key, frame in frames.items():
            db.overwrite(key, frame)
    verify_snapshot(path, label)


def verify_snapshot(path, label):
    import d1_backend as db
    target_status(label)
    frames = load_snapshot(path)
    for key, expected in frames.items():
        actual = db.get_df(key)
        if db._records(key, expected) != db._records(key, actual):
            raise RuntimeError(f'{key}: data differs from backup; do not switch the app')
        print(f'{key}: verified {len(actual)} rows')
    print('All tables match the backup exactly (including identifiers, quantities and history).')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['export', 'import-test', 'verify-test'])
    parser.add_argument('file', type=Path)
    parser.add_argument('--expected-target', help='Exact DATABASE_LABEL of the TEST Worker')
    args = parser.parse_args()
    if args.action == 'export':
        export_snapshot(args.file)
    elif not args.expected_target:
        parser.error('--expected-target is required for D1 operations')
    elif args.action == 'import-test':
        import_snapshot(args.file, args.expected_target)
    else:
        verify_snapshot(args.file, args.expected_target)
