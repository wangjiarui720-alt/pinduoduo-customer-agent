import hashlib
import json
from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from core.reception_auto_reply import _Ledger
from scripts import run_douyin_pilot_once as launcher

class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'approved.sqlite3'
        ledger = _Ledger(self.path)
        with ledger._connect() as db:
            for i in range(18):
                db.execute('INSERT INTO reception_messages VALUES (?, ?, ?)',
                           (format(i, '064x'), 'SENT_UNVERIFIED', 1.0))
        self.digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
    def load(self, digest=None):
        with patch.object(launcher, 'BACKUP', self.path), patch.object(launcher, 'BACKUP_SHA256', digest or self.digest):
            return launcher.load_approved_keys()
    def test_read_only_exact_authorization(self):
        before=self.path.read_bytes(); self.assertEqual(len(self.load()),18); self.assertEqual(self.path.read_bytes(),before)
    def test_changed_backup_rejected(self):
        with self.path.open('ab') as f: f.write(b'changed')
        with self.assertRaises(ValueError): self.load()
    def test_wrong_digest_rejected(self):
        with self.assertRaises(ValueError): self.load('0'*64)
    def test_changed_number_rejected_even_with_matching_digest(self):
        with _Ledger(self.path)._connect() as db:
            db.execute("INSERT INTO reception_messages VALUES (?, ?, ?)",('f'*64,'SENT_UNVERIFIED',1.0))
        with self.assertRaises(ValueError): self.load(hashlib.sha256(self.path.read_bytes()).hexdigest())
    def test_malformed_orphan_rejected(self):
        with _Ledger(self.path)._connect() as db:
            db.execute('UPDATE reception_messages SET message_key=? WHERE message_key=?',('invalid',format(0,'064x')))
        with self.assertRaises(ValueError): self.load(hashlib.sha256(self.path.read_bytes()).hexdigest())

class BindingSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name) / 'binding.json'
        self.row={'display_name':launcher.AUTHORIZED_NAME, 'platform':'douyin',
                  'identity_verified':True, 'session_id':'s1', 'shop_id':'shop1', 'user_id':'user1'}
    def load(self, rows, digest=None):
        self.path.write_text(json.dumps({'sessions':{str(i):r for i,r in enumerate(rows)}}), encoding='utf-8')
        actual=hashlib.sha256(self.path.read_bytes()).hexdigest()
        with patch.object(launcher, 'BINDING_BACKUP', self.path), patch.object(launcher, 'BINDING_SHA256', digest or actual):
            return launcher.load_approved_binding()
    def test_verified_binding_loaded(self):
        from ui.reception_pilot_once import binding_digest
        self.assertEqual(self.load([self.row]),binding_digest(self.row))
    def test_wrong_hash_rejected(self):
        with self.assertRaises(ValueError): self.load([self.row], '0'*64)
    def test_duplicate_name_or_unverified_rejected(self):
        for rows in ([self.row,self.row], [{**self.row, 'identity_verified':False}], []):
            with self.subTest(count=len(rows)), self.assertRaises(ValueError): self.load(rows)

if __name__ == '__main__': unittest.main()

