"""Offline singleton approved worker, mocked Meta only; never authorizes production."""
import asyncio
import unittest
from unittest.mock import Mock
from test_content_drafts import DraftTests
from test_content_media import image_bytes
from test_content_buttons import OWNER


class ApprovedWorkerTests(unittest.TestCase):
    setUp=DraftTests.setUp

    def approval(self):
        from content_drafts import Drafts
        from content_buttons import act
        drafts=Drafts(self.store)
        row=drafts.create_normalized(image_bytes(),'caption')
        code=drafts.begin_preview(row['item_id'],1)
        drafts.finish_preview(row['item_id'],1,dict(chat_id=123456789,image_message_id=1,photo_message_id=2,approval_message_id=3,photo_readback_verified=True,image_digest=row['image_digest'],verified=True))
        return drafts,row,code

    def adapter(self):
        adapter=Mock();adapter.prepare.return_value='container';adapter.publish.return_value='offline-media'
        adapter.readback.return_value=dict(id='offline-media',caption='caption',username='example_business',permalink='https://www.instagram.com/p/offline/')
        return adapter

    def test_paused_approval_saved_then_master_resume_publishes_once_across_restart(self):
        from content_buttons import act
        from content_publish_runtime import Engine
        self.store.control('pause_posts')
        drafts,row,code=self.approval();adapter=self.adapter()
        result=act(drafts,row['item_id'],1,code,'A',OWNER,photo_message_id=2,publish=Mock())
        self.assertEqual(result['status'],'approved_waiting_for_resume')
        self.assertEqual(drafts.get(row['item_id'],1)['approved_binding'],row['binding'])
        self.assertFalse(Engine(self.store,adapter).process_once());adapter.publish.assert_not_called()
        self.store.control('resume_posts')
        self.assertTrue(Engine(self.store,adapter).process_once())
        adapter.publish.assert_called_once_with('container')
        self.assertFalse(Engine(self.store,adapter).process_once())
        self.assertEqual(drafts.get(row['item_id'],1)['status'],'published')
        with self.assertRaises(ValueError):act(drafts,row['item_id'],1,code,'A',OWNER,publish=Mock())

    def test_expired_changed_denied_legacy_and_uncertain_never_dispatch(self):
        from content_buttons import act
        from content_publish_runtime import Engine
        adapter=self.adapter()
        for kind in ('expired','changed','denied','uncertain'):
            drafts,row,code=self.approval()
            act(drafts,row['item_id'],1,code,'B' if kind=='denied' else 'A',OWNER,publish=Mock())
            with self.store._db() as db:
                if kind=='expired':db.execute('UPDATE content_actions SET expires_at=1 WHERE item_id=?',(row['item_id'],))
                if kind=='uncertain':db.execute("UPDATE content_actions SET status='uncertain' WHERE item_id=?",(row['item_id'],))
            if kind=='changed':drafts.create_normalized(row['image'],'new caption',item_id=row['item_id'])
        self.store.set_queue([dict(sample_id='02',status='held_for_readiness')])
        self.assertFalse(Engine(self.store,adapter).process_once());adapter.publish.assert_not_called()
        self.assertEqual(self.store.status()['queue'][0]['status'],'held_for_readiness')

    def test_reconcile_proven_pre_send_failure_preserves_approval_but_never_replays_send(self):
        from content_publish_runtime import requeue_pre_send_failure
        from content_buttons import act
        drafts,row,code=self.approval();act(drafts,row['item_id'],1,code,'A',OWNER,publish=Mock())
        with self.store._db() as db:
            db.execute("UPDATE content_actions SET status='uncertain' WHERE item_id=?",(row['item_id'],))
            db.execute('INSERT INTO content_publish_claims VALUES(?,?,?)',(row['binding'],row['item_id'],1))
        evidence=dict(item_id=row['item_id'],version=1,exact_caption_matches=[],durable_container_id=None,durable_media_id=None,network_methods=['GET','GET'],public_write_performed=False)
        self.store.control('pause_posts')
        requeue_pre_send_failure(self.store,row['item_id'],1,evidence)
        self.assertEqual(drafts.get(row['item_id'],1)['approved_binding'],row['binding'])
        self.assertEqual(drafts.get(row['item_id'],1)['status'],'approved')
        adapter=self.adapter();self.assertFalse(__import__('content_publish_runtime').Engine(self.store,adapter).process_once())
        adapter.publish.assert_not_called()
        with self.assertRaises(ValueError):requeue_pre_send_failure(self.store,row['item_id'],1,evidence)

    def test_singleton_runtime_wakes_on_datagram_and_restart_without_polling(self):
        from content_publish_runtime import Engine,Runtime,notify
        from pathlib import Path
        adapter=self.adapter()
        async def scenario():
            runtime=Runtime(Engine(self.store,adapter),Path(self.store.db_path).parent)
            await runtime.start()
            other=Runtime(Engine(self.store,adapter),Path(self.store.db_path).parent)
            self.assertFalse(await other.start())
            self.assertFalse(other.running)
            await other.stop()
            self.assertTrue(runtime.running)
            self.assertTrue(runtime.path.exists())
            notify(self.store.db_path)
            await asyncio.wait_for(runtime.cycled.wait(),2)
            self.assertTrue(runtime.running)
            await runtime.stop()
            self.assertFalse(runtime.running)
        asyncio.run(scenario());adapter.publish.assert_not_called()


if __name__=='__main__':unittest.main()
