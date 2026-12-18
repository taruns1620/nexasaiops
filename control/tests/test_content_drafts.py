"""Offline approval/publisher tests: no real Instagram publishing."""
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_support import Store


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'private/control.sqlite3', clock=lambda: 1000)

    def drafts(self):
        from content_drafts import Drafts
        return Drafts(self.store)

    def previewed(self, drafts, row):
        nonce = drafts.begin_preview(row['item_id'], row['version'])
        drafts.finish_preview(row['item_id'], row['version'], {'chat_id': 123456789, 'image_message_id': 10, 'approval_message_id': 11, 'image_digest': row['image_digest'], 'verified': True})
        return nonce

    def decide(self, drafts, row, nonce, action='approve', **kwargs):
        identity = dict(owner_id='123456789', chat_id='123456789', chat_type='private', profile='standalone', bot_username='ExampleNexasBot', is_bot=False)
        identity.update(kwargs)
        return drafts.decide(row['item_id'], row['version'], nonce, action, **identity)

    def test_approve_requires_verified_preview_owner_and_single_use(self):
        drafts = self.drafts()
        row = drafts.create(b'image', 'caption')
        with self.assertRaises(ValueError):
            self.decide(drafts, row, 'not-issued')
        nonce = self.previewed(drafts, row)
        for identity in ({'owner_id': '42'}, {'chat_id': '-100'}, {'chat_type': 'group'}, {'is_bot': True}, {'profile': 'default'}, {'bot_username': 'OtherBot'}):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                self.decide(drafts, row, nonce, **identity)
        with self.assertRaises(ValueError):
            self.decide(drafts, row, 'wrong')
        approved = self.decide(drafts, row, nonce)
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(approved['approved_binding'], row['binding'])
        with self.assertRaises(ValueError):
            self.decide(drafts, row, nonce)

    def test_revision_rejection_expiry_and_ambiguous_preview_fail_closed(self):
        drafts = self.drafts()
        row = drafts.create(b'one', 'caption')
        nonce = self.previewed(drafts, row)
        drafts.create(b'two', 'caption', item_id=row['item_id'])
        with self.assertRaises(ValueError):
            self.decide(drafts, row, nonce)
        row = drafts.create(b'one', 'caption')
        nonce = self.previewed(drafts, row)
        self.assertEqual(self.decide(drafts, row, nonce, 'reject')['status'], 'rejected')
        with self.assertRaises(ValueError):
            self.decide(drafts, row, nonce)
        row = drafts.create(b'one', 'caption')
        nonce = self.previewed(drafts, row)
        self.store.clock = lambda: 1000 + 86401
        with self.assertRaises(ValueError):
            self.decide(drafts, row, nonce)
        row = drafts.create(b'one', 'caption')
        nonce = drafts.begin_preview(row['item_id'], 1)
        with self.assertRaises(ValueError):
            drafts.begin_preview(row['item_id'], 1)
        with self.assertRaises(ValueError):
            self.decide(drafts, row, nonce)

    def approved(self):
        drafts = self.drafts()
        row = drafts.create(b'image', 'caption')
        self.decide(drafts, row, self.previewed(drafts, row))
        return drafts, row

    def test_publish_checks_pause_and_approval_then_claims_once(self):
        from unittest.mock import Mock
        drafts = self.drafts()
        row = drafts.create(b'image', 'caption')
        adapter = Mock()
        with self.assertRaises(ValueError):
            drafts.publish(row['item_id'], 1, adapter)
        adapter.prepare.assert_not_called()
        self.decide(drafts, row, self.previewed(drafts, row))
        self.store.control('pause_posts')
        self.assertEqual(drafts.publish(row['item_id'], 1, adapter)['status'], 'paused')
        adapter.prepare.assert_not_called()
        self.store.control('resume_posts')
        adapter.prepare.return_value = 'container'
        adapter.publish.return_value = 'real-test-media-id'
        adapter.readback.return_value = {'id': 'real-test-media-id', 'caption': 'caption', 'username': 'example_business', 'permalink': 'https://www.instagram.com/p/offline/'}
        result = drafts.publish(row['item_id'], 1, adapter)
        self.assertEqual(result['status'], 'published')
        self.assertEqual(adapter.prepare.call_args.args[0]['image'], b'image')
        self.assertEqual(adapter.prepare.call_args.args[0]['caption'], 'caption')
        self.assertEqual(drafts.publish(row['item_id'], 1, adapter)['status'], 'published')
        adapter.publish.assert_called_once_with('container')
        duplicate = drafts.create(b'image', 'caption')
        self.decide(drafts, duplicate, self.previewed(drafts, duplicate))
        with self.assertRaises(ValueError):
            drafts.publish(duplicate['item_id'], 1, adapter)
        adapter.publish.assert_called_once()

    def test_uncertain_send_never_retried_and_readback_reconciles(self):
        from unittest.mock import Mock
        drafts, row = self.approved()
        adapter = Mock()
        adapter.prepare.return_value = 'container'
        adapter.publish.side_effect = TimeoutError('unknown network outcome')
        self.assertEqual(drafts.publish(row['item_id'], 1, adapter)['status'], 'uncertain')
        self.assertEqual(drafts.publish(row['item_id'], 1, adapter)['status'], 'uncertain')
        adapter.publish.assert_called_once()
        self.assertEqual(drafts.reconcile(row['item_id'], 1, adapter)['status'], 'uncertain')
        adapter.readback.assert_not_called()
        # An accepted response saved before a failed GET can be reconciled read-only.
        other = drafts.create(b'other-image', 'other caption')
        self.decide(drafts, other, self.previewed(drafts, other))
        adapter.publish.side_effect = None
        adapter.publish.return_value = 'stored-media-id'
        adapter.readback.side_effect = TimeoutError()
        self.assertEqual(drafts.publish(other['item_id'], 1, adapter)['status'], 'uncertain')
        adapter.readback.side_effect = None
        adapter.readback.return_value = {'id': 'stored-media-id', 'caption': 'other caption', 'username': 'example_business', 'permalink': 'https://www.instagram.com/p/offline2/'}
        self.assertEqual(drafts.reconcile(other['item_id'], 1, adapter)['status'], 'published')
        self.assertEqual(adapter.publish.call_count, 2)

    def test_pause_or_revision_after_container_prevents_publish(self):
        from unittest.mock import Mock
        for change in ('pause', 'revision'):
            with self.subTest(change=change):
                drafts = self.drafts()
                row = drafts.create(change.encode(), 'caption')
                self.decide(drafts, row, self.previewed(drafts, row))
                adapter = Mock()
                def prepare(approved):
                    if change == 'pause':
                        self.store.control('pause_posts')
                    else:
                        drafts.create(b'new', 'changed', item_id=row['item_id'])
                    return 'container'
                adapter.prepare.side_effect = prepare
                self.assertEqual(drafts.publish(row['item_id'], 1, adapter)['status'], 'uncertain')
                adapter.publish.assert_not_called()
                self.store.control('resume_posts')

    def test_sqlite_immutable_versions_reject_in_place_changes(self):
        import sqlite3
        drafts = self.drafts()
        row = drafts.create(b'image', 'caption')
        with self.assertRaises(sqlite3.IntegrityError):
            with self.store._db() as db:
                db.execute("UPDATE content_versions SET caption='changed' WHERE item_id=?", (row['item_id'],))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.store._db() as db:
                db.execute('DELETE FROM content_versions WHERE item_id=?', (row['item_id'],))
        self.assertEqual(drafts.get(row['item_id'], 1)['caption'], 'caption')

    def test_durable_version_binds_exact_image_caption_account(self):
        drafts = self.drafts()
        first = drafts.create(b'image-one', 'Exact caption', account='11111111111111111')
        restored = self.drafts().get(first['item_id'], 1)
        self.assertEqual(restored['image'], b'image-one')
        self.assertEqual(restored['caption'], 'Exact caption')
        self.assertEqual(restored['account_id'], '11111111111111111')
        self.assertEqual(restored['status'], 'draft')
        second = drafts.create(b'image-two', 'Changed caption', account='11111111111111111', item_id=first['item_id'])
        self.assertEqual(second['version'], 2)
        self.assertNotEqual(second['binding'], first['binding'])
        self.assertEqual(drafts.get(first['item_id'], 1)['image'], b'image-one')
        self.assertEqual(drafts.get(first['item_id'], 1)['status'], 'superseded')
        self.assertEqual(self.store.status()['queue'], [])


if __name__ == '__main__':
    unittest.main()
