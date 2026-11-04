"""Explicit, process-local startup for the already authorized single-store pilot.

This task-specific helper has no ability to change the approved backup or
choose another store. It never prints account or ledger identifiers.
"""
from __future__ import annotations
import json
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
BACKUP = ROOT / 'temp' / 'douyin-pilot-live-backup-20261029-062537' / 'reception_auto_reply.sqlite3'
BACKUP_SHA256 = '47ac3a16e5f2a033bfa92f382e69891acb81f58b30c2be52b65d743358a120cd'
AUTHORIZED_NAME = '馨之蔓服装店'
BINDING_BACKUP = BACKUP.with_name('embedded_sessions.json')
BINDING_SHA256 = '63d533a94cb694521a6ba8c26b0e681a74727be824f82f6dd0fa3f884e99f50b'


def load_approved_keys():
    """Only accept the exact preserved pre-approval snapshot; never modify it."""
    from core.reception_auto_reply import _Ledger
    path = BACKUP.resolve(strict=True)
    digest = lambda: hashlib.sha256(path.read_bytes()).hexdigest()
    if digest() != BACKUP_SHA256:
        raise ValueError('approved_backup_unavailable')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.execute('BEGIN')
        if db.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise ValueError('approved_backup_invalid')
        rows = db.execute('''SELECT m.message_key FROM reception_messages m
            LEFT JOIN reception_store_unverified_v1 g ON g.message_key=m.message_key
            LEFT JOIN reception_message_owners_v1 o ON o.message_key=m.message_key
            WHERE m.status='SENT_UNVERIFIED' AND g.message_key IS NULL AND o.message_key IS NULL
            LIMIT 4097''').fetchall()
        keys = frozenset(row[0] for row in rows)
        if (len(rows) != 18 or len(keys) != 18
                or _Ledger._legacy_unverified_present(db, allow_valid_legacy_orphans=True,
                                                      allowed_orphans=keys)):
            raise ValueError('approved_backup_invalid')
    if digest() != BACKUP_SHA256:
        raise ValueError('approved_backup_changed')
    return keys


def load_approved_binding():
    """Bind the launch to the verified identity in the original snapshot."""
    from ui.reception_pilot_once import binding_digest
    data = BINDING_BACKUP.resolve(strict=True).read_bytes()
    if hashlib.sha256(data).hexdigest() != BINDING_SHA256:
        raise ValueError('approved_binding_unavailable')
    parsed = json.loads(data.decode('utf-8-sig'))
    sessions = parsed.get('sessions') if type(parsed) is dict else None
    if type(sessions) is not dict:
        raise ValueError('approved_binding_invalid')
    matches = [r for r in sessions.values() if type(r) is dict
        and r.get('display_name') == AUTHORIZED_NAME and r.get('platform') == 'douyin'
        and r.get('identity_verified') is True]
    if len(matches) != 1:
        raise ValueError('approved_binding_invalid')
    return binding_digest(matches[0])


def main():
    if len(sys.argv) != 1:
        raise ValueError('pilot_arguments_forbidden')
    os.environ['VUTIDE_DOUYIN_PILOT_ONLY'] = '1'
    from ui.reception_pilot_once import PilotLaunchIntent
    intent = PilotLaunchIntent(AUTHORIZED_NAME, load_approved_binding(), load_approved_keys())
    from scripts.run_integrated_reception import main as run
    return run(pilot_once_intent=intent)

if __name__ == '__main__':
    raise SystemExit(main())
