import unittest
from urllib.parse import urlsplit
from test_content_drafts import DraftTests
from test_content_media import image_bytes
from test_content_buttons import OWNER
from content_drafts import Drafts
from content_buttons import act
from content_staging import stage,read
class ApprovedStagingTests(unittest.TestCase):
 setUp=DraftTests.setUp
 def make(self):
  d=Drafts(self.store);r=d.create_normalized(image_bytes(),'exact caption');n=d.begin_preview(r['item_id'],1)
  d.finish_preview(r['item_id'],1,dict(chat_id=123456789,image_message_id=1,photo_message_id=2,approval_message_id=3,photo_readback_verified=True,image_digest=r['image_digest'],verified=True))
  return d,r,n
 def test_staging_requires_real_approval_active_master_and_preparing_claim(self):
  d,r,n=self.make()
  with self.assertRaises(ValueError):stage(self.store,r)
  act(d,r['item_id'],1,n,'A',OWNER)
  with self.assertRaises(ValueError):stage(self.store,r)
  self.store.control('resume_posts')
  with self.store._db() as db:db.execute("UPDATE content_actions SET status='preparing' WHERE item_id=?",(r['item_id'],))
  u=stage(self.store,r);parts=urlsplit(u).path.split('/');item,ver,exp,sig=parts[-4:];sig=sig[:-4]
  self.assertEqual(read(self.store,item,int(ver),int(exp),sig),r['image'])
  with self.assertRaises(ValueError):read(self.store,item,int(ver),int(exp),'0'*64)
  with self.assertRaises(ValueError):read(self.store,item,int(ver),int(self.store.clock()-1),sig)
  d.create(r['image'],'different caption',item_id=r['item_id'])
  with self.assertRaises(ValueError):read(self.store,item,int(ver),int(exp),sig)
 def test_unapproved_private_image_never_served_by_public_route(self):
  from fastapi.testclient import TestClient
  from api import create_app
  d,r,n=self.make();app=create_app(self.store,meta_config={},allowed_origins=[],private_dir=self.tmp.name)
  c=TestClient(app);p=f"/approved-media/{r['item_id']}/1/{int(self.store.clock()+600)}/{'0'*64}.jpg"
  self.assertEqual(c.get(p).status_code,404)
