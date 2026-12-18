"""Private read-only dashboard; Telegram exclusively approves. No live Meta writes."""
import unittest
from unittest.mock import Mock,patch
from fastapi.testclient import TestClient
from test_content_drafts import DraftTests
from test_content_media import image_bytes

class ContentAPITests(unittest.TestCase):
    setUp=DraftTests.setUp
    drafts=DraftTests.drafts
    def client(self,publish=None):
        from api import create_app
        return TestClient(create_app(self.store,meta_config={},allowed_origins=['https://owner.example'],private_dir=self.tmp.name,content_publisher=publish))
    def staged(self):
        import json
        drafts=self.drafts();row=drafts.create_normalized(image_bytes(),'exact caption')
        drafts.begin_preview(row['item_id'],1)
        drafts.finish_preview(row['item_id'],1,dict(chat_id=123456789,image_message_id=1,photo_message_id=2,approval_message_id=3,photo_readback_verified=True,image_digest=row['image_digest'],verified=True))
        token=self.store.exchange_code(self.store.issue_code(123456789))
        return drafts,row,{'Authorization':'Bearer '+token,'Origin':'https://owner.example'}
    def test_private_images_and_metadata_require_owner_session_no_raw_nonce(self):
        drafts,row,auth=self.staged();client=self.client();url=f"/drafts/{row['item_id']}/1/image"
        self.assertEqual(client.get('/drafts').status_code,401);self.assertEqual(client.get(url).status_code,401)
        response=client.get('/drafts',headers=auth);self.assertEqual(response.status_code,200)
        data=response.json();self.assertTrue(data['read_only']);self.assertTrue(data['drafts'][0]['image_path'])
        self.assertNotIn('nonce_digest',response.text);self.assertNotIn('access_token',response.text)
        image=client.get(url,headers=auth);self.assertEqual(image.content,drafts.get(row['item_id'],1)['image'])
        self.assertEqual(image.headers['content-type'],'image/jpeg');self.assertIn('no-store',image.headers['cache-control'])
    def test_dashboard_cannot_approve_deny_publish_or_resume_per_item(self):
        drafts,row,auth=self.staged();publish=Mock();client=self.client(publish)
        for action in ('A','B','R'):
            response=client.post(f"/drafts/{row['item_id']}/1/action",json={'action':action,'binding':row['binding']},headers=auth)
            self.assertEqual(response.status_code,405)
        self.assertEqual(drafts.get(row['item_id'],1)['status'],'previewed');publish.assert_not_called()
    def test_only_overview_master_resume_notifies_worker_never_releases_legacy(self):
        _,row,auth=self.staged();self.store.set_queue([dict(sample_id='02',status='held_for_readiness')]);self.store.control('pause_posts')
        client=self.client()
        with patch('content_publish_runtime.notify') as wake:
            result=client.post('/control',json={'action':'resume_posts'},headers=auth)
            self.assertEqual(result.status_code,200);wake.assert_called_once_with(self.store.db_path)
        self.assertFalse(self.store.status()['controls']['posts_paused']);self.assertEqual(self.store.status()['queue'][0]['status'],'held_for_readiness')
    def test_wrong_origin_foreign_unauthenticated_cannot_act(self):
        _,row,auth=self.staged();client=self.client();url=f"/drafts/{row['item_id']}/1/action"
        self.assertEqual(client.post(url,json={'action':'A'}).status_code,401)
        self.assertEqual(client.post(url,json={'action':'A'},headers=dict(auth,Origin='https://evil.example')).status_code,403)
    def test_restart_preserves_private_approved_waiting_read_only_projection(self):
        from content_buttons import act
        from test_content_buttons import OWNER
        from test_support import Store
        drafts=self.drafts();row=drafts.create_normalized(image_bytes(),'caption');code=drafts.begin_preview(row['item_id'],1)
        drafts.finish_preview(row['item_id'],1,dict(chat_id=123456789,image_message_id=1,photo_message_id=2,approval_message_id=3,photo_readback_verified=True,image_digest=row['image_digest'],verified=True))
        self.store.control('pause_posts');act(drafts,row['item_id'],1,code,'A',OWNER,publish=Mock())
        _,_,auth=self.staged();data=self.client().get('/drafts',headers=auth).json()
        approved=next(d for d in data['drafts'] if d['item_id']==row['item_id']);self.assertEqual(approved['status'],'approved_waiting_for_resume')
        self.assertEqual(Store(self.store.db_path,clock=self.store.clock).status()['controls']['posts_paused'],True)

if __name__=='__main__':unittest.main()
