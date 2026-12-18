"""Offline per-draft buttons; publisher is always mocked, never real public posts."""
import json
import unittest
from unittest.mock import Mock
from test_content_drafts import DraftTests
from test_content_media import image_bytes

OWNER = dict(owner_id='123456789',chat_id='123456789',chat_type='private',profile='standalone',bot_username='ExampleNexasBot',is_bot=False)


class ButtonTests(unittest.TestCase):
    setUp = DraftTests.setUp
    drafts = DraftTests.drafts

    def staged(self):
        drafts = self.drafts()
        row = drafts.create_normalized(image_bytes(), 'exact caption')
        code = drafts.begin_preview(row['item_id'],1)
        drafts.finish_preview(row['item_id'],1,dict(chat_id=123456789,image_message_id=1,photo_message_id=2,approval_message_id=3,photo_readback_verified=True,image_digest=row['image_digest'],verified=True))
        return drafts,row,code

    def test_allow_approves_and_invokes_exact_item_publisher_once(self):
        from content_buttons import act
        drafts,row,code = self.staged()
        publish = Mock(return_value={'status':'published'})
        result = act(drafts,row['item_id'],1,code,'A',OWNER,photo_message_id=2,publish=publish)
        self.assertEqual(result['status'],'approved_queued')
        publish.assert_not_called()
        self.assertEqual(drafts.get(row['item_id'],1)['approved_binding'],row['binding'])
        with self.assertRaises(ValueError):
            act(drafts,row['item_id'],1,code,'A',OWNER,photo_message_id=2,publish=publish)
        publish.assert_not_called()

    def test_deny_never_publishes(self):
        from content_buttons import act
        drafts,row,code = self.staged()
        publish = Mock()
        self.assertEqual(act(drafts,row['item_id'],1,code,'B',OWNER,photo_message_id=2,publish=publish)['status'],'rejected')
        publish.assert_not_called()
        with self.assertRaises(ValueError):
            act(drafts,row['item_id'],1,code,'A',OWNER,photo_message_id=2,publish=publish)

    def test_paused_approval_saved_no_telegram_resume_and_no_legacy_release(self):
        from content_buttons import act
        drafts,row,code=self.staged();self.store.control('pause_posts')
        self.store.set_queue([dict(sample_id='02',status='held_for_readiness')]);publish=Mock()
        with self.assertRaises(ValueError):act(drafts,row['item_id'],1,code,'R',OWNER,photo_message_id=2,publish=publish)
        result=act(drafts,row['item_id'],1,code,'A',OWNER,photo_message_id=2,publish=publish)
        self.assertEqual(result['status'],'approved_waiting_for_resume')
        self.assertEqual(result['buttons'],[])
        self.assertEqual(drafts.get(row['item_id'],1)['status'],'approved')
        self.assertTrue(self.store.status()['controls']['posts_paused'])
        self.assertEqual(self.store.status()['queue'][0]['status'],'held_for_readiness')
        publish.assert_not_called()

    def test_foreign_stale_expired_wrong_message_and_superseded_fail_closed(self):
        from content_buttons import act
        drafts,row,code = self.staged()
        publish = Mock()
        for change in ({'owner_id':'42'},{'chat_id':'-123'},{'chat_type':'group'},{'bot_username':'OtherBot'},{'profile':'default'},{'is_bot':True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                act(drafts,row['item_id'],1,code,'A',dict(OWNER,**change),photo_message_id=2,publish=publish)
        with self.assertRaises(ValueError):
            act(drafts,row['item_id'],1,code,'A',OWNER,photo_message_id=999,publish=publish)
        self.store.clock = lambda: 100000
        with self.assertRaises(ValueError):
            act(drafts,row['item_id'],1,code,'A',OWNER,photo_message_id=2,publish=publish)
        self.store.clock = lambda:1000
        newer = drafts.create_normalized(row['image'],'changed caption',item_id=row['item_id'])
        self.assertEqual(newer['version'],2)
        self.assertEqual(drafts.get(row['item_id'],1)['status'],'superseded')
        self.assertIsNone(drafts.get(row['item_id'],1)['nonce_digest'])
        with self.assertRaises(ValueError):
            act(drafts,row['item_id'],1,code,'A',OWNER,photo_message_id=2,publish=publish)
        publish.assert_not_called()


if __name__ == '__main__':
    unittest.main()
