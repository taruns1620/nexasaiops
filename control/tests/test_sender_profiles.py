import importlib.util,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_support import Store
ACCOUNT='11111111111111111'
class ProfileTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.store=Store(Path(self.tmp.name)/'test.sqlite3');self.now=1700000000
  self.store.control('pause_dms');self.store.control('pause_posts')
  self.store.record_history('thread','1234',None,[])
 def test_profile_success_persists_names_and_ttl_suppresses_repeat_requests(self):
  self.assertIsNotNone(importlib.util.find_spec('sender_profiles'),'Sender profile cache is not implemented')
  from sender_profiles import ProfileCache
  calls=[]
  def fetch(sender):calls.append(sender);return 200,{'username':'real_name','name':'Real Person','id':sender}
  p=ProfileCache(self.store,ACCOUNT,fetch,clock=lambda:self.now)
  p.bind('thread','1234','verified_signed_webhook')
  p.refresh_due(limit=3);p.refresh_due(limit=3)
  value=p.view('thread')
  self.assertEqual((value['username'],value['display_name']),('real_name','Real Person'))
  self.assertEqual(value['profile']['status'],'verified');self.assertEqual(calls,['1234'])
  self.assertEqual(value['profile']['checked_at'],self.now)
  self.assertEqual(self.store.status()['controls'],dict(dm_paused=True,posts_paused=True));self.assertIsNone(self.store.claim())
 def test_denied_profile_preserves_names_and_has_long_retry_ttl(self):
  from sender_profiles import ProfileCache,TTL
  responses=[(200,{'username':'known_user','name':'Known Name'}),(403,{'error':{'code':10}})];calls=[]
  def fetch(sender):calls.append(sender);return responses.pop(0)
  p=ProfileCache(self.store,ACCOUNT,fetch,clock=lambda:self.now);p.bind('thread','1234','verified_signed_webhook')
  p.refresh_due();self.now+=TTL+1;p.refresh_due();p.refresh_due()
  value=p.view('thread');self.assertEqual(value['username'],'known_user');self.assertEqual(value['display_name'],'Known Name')
  self.assertEqual(value['profile']['status'],'denied');self.assertEqual(len(calls),2)
 def test_transient_backoff_is_bounded_and_preserves_last_good_names(self):
  from sender_profiles import ProfileCache,TTL
  p=ProfileCache(self.store,ACCOUNT,lambda sender:(200,{'username':'known','name':'Known'}),clock=lambda:self.now)
  p.bind('thread','1234','verified_signed_webhook');p.refresh_due();self.now+=TTL+1
  calls=[]
  def unavailable(sender):calls.append(sender);raise TimeoutError('synthetic timeout')
  p.fetch=unavailable
  p.refresh_due();p.refresh_due();self.assertEqual(len(calls),1)
  self.now+=61;p.refresh_due();self.now+=301;p.refresh_due();self.now+=TTL*10;p.refresh_due()
  self.assertEqual(len(calls),3);v=p.view('thread');self.assertEqual(v['profile']['status'],'exhausted')
  self.assertEqual((v['username'],v['display_name']),('known','Known'))
 def test_token_auth_failure_stops_entire_pass_and_future_probes(self):
  from sender_profiles import ProfileCache
  self.store.record_history('second','5678',None,[]);calls=[]
  def denied(sender):calls.append(sender);return 401,{'error':{'code':190}}
  p=ProfileCache(self.store,ACCOUNT,denied,clock=lambda:self.now)
  p.bind('thread','1234','verified_signed_webhook');p.bind('second','5678','verified_signed_webhook')
  p.refresh_due(limit=3);p.refresh_due(limit=3)
  self.assertEqual(len(calls),1);self.assertFalse(p.has_due());self.assertEqual(p.view('thread')['profile']['status'],'auth_blocked')
 def test_account_tenant_cache_isolation(self):
  from sender_profiles import ProfileCache
  a=ProfileCache(self.store,ACCOUNT,lambda sid:(200,{'username':'tenant_a','name':'Tenant A'}),clock=lambda:self.now)
  b=ProfileCache(self.store,'999999',lambda sid:(200,{'username':'tenant_b','name':'Tenant B'}),clock=lambda:self.now)
  a.bind('thread','1234','verified_signed_webhook');b.bind('thread','1234','verified_signed_webhook')
  a.refresh_due();b.refresh_due()
  self.assertEqual(a.view('thread')['username'],'tenant_a');self.assertEqual(b.view('thread')['username'],'tenant_b')
 def test_unverified_namespace_is_not_looked_up_until_exact_scope_verified(self):
  from sender_profiles import ProfileCache
  calls=[]
  def fetch(sid):calls.append(sid);return 200,{'username':'scoped','name':'Scoped'}
  p=ProfileCache(self.store,ACCOUNT,fetch,clock=lambda:self.now);p.bind('thread','1234','unverified_composio_namespace',eligible=False)
  p.refresh_due();self.assertEqual(calls,[])
  p.bind('thread','1234','current_login_exact_thread_participant');p.refresh_due()
  self.assertEqual(calls,['1234'])
 def test_blank_or_mismatched_profile_does_not_erase_verified_names(self):
  from sender_profiles import ProfileCache,TTL
  replies=[(200,{'username':'known','name':'Known'}),(200,{'username':None,'name':None}),(200,{'id':'different','username':'wrong','name':'Wrong'})]
  p=ProfileCache(self.store,ACCOUNT,lambda sid:replies.pop(0),clock=lambda:self.now);p.bind('thread','1234','verified_signed_webhook');p.refresh_due()
  for _ in range(2):
   self.now+=TTL+1;p.refresh_due();v=p.view('thread')
   self.assertEqual((v['username'],v['display_name']),('known','Known'));self.assertEqual(v['profile']['status'],'unavailable')
 def test_official_request_uses_scoped_id_correct_account_token_and_no_query_secret(self):
  import hashlib,json,httpx
  import sender_profiles as module
  self.assertTrue(hasattr(module,'official_fetch'),'Official Instagram Login profile fetch is missing')
  root=Path(self.tmp.name);token='synthetic-profile-token'
  (root/'meta.env').write_text('INSTAGRAM_ACCOUNT_ID='+ACCOUNT+'\nINSTAGRAM_LOGIN_FLOW=instagram\nINSTAGRAM_ACCESS_TOKEN='+token+'\n')
  (root/'profile-authorization.json').write_text(json.dumps(dict(account_id=ACCOUNT,token_sha256=hashlib.sha256(token.encode()).hexdigest())))
  seen=[]
  def handle(req):
   seen.append(req);self.assertEqual(str(req.url.path),'/v27.0/1234');self.assertEqual(req.headers['Authorization'],'Bearer '+token)
   self.assertNotIn(token,str(req.url));self.assertEqual(req.url.params['fields'],'name,username')
   return httpx.Response(200,json={'username':'real','name':'Real'})
  with httpx.Client(transport=httpx.MockTransport(handle)) as client:
   self.assertEqual(module.official_fetch(root,ACCOUNT,'1234',client)[0],200)
   with self.assertRaises(module.ProfileAccessBlocked):module.official_fetch(root,'999999','1234',client)
  self.assertEqual(len(seen),1)
 def test_shared_state_enriches_names_without_rewriting_conversation_identity(self):
  from sender_profiles import ProfileCache
  p=ProfileCache(self.store,ACCOUNT,lambda sid:(200,{'username':'real','name':'Real Name'}),clock=lambda:self.now)
  p.bind('thread','1234','verified_signed_webhook');p.refresh_due()
  c=self.store.status()['conversations'][0]
  self.assertEqual(c.get('display_name'),'Real Name');self.assertEqual(c['username'],'real');self.assertEqual(c['participant_id'],'1234')
  with self.store._db() as db:self.assertIsNone(db.execute("SELECT username FROM conversations WHERE id='thread'").fetchone()[0])
 def test_new_signed_sender_lookup_runs_after_webhook_ack_with_outbound_paused(self):
  import asyncio,hashlib,hmac,inspect,json
  from api import create_app
  self.assertIn('profile_fetch',inspect.signature(create_app).parameters,'Post-ACK profile recovery is not wired')
  root=Path(self.tmp.name)
  (root/'sender-profiles.json').write_text(json.dumps(dict(enabled=True,business_account=ACCOUNT)))
  (root/'webhook-staging.json').write_text(json.dumps(dict(enabled=True,receipt_only=True,owner_attested_app_id='2222222222222222',account_ids=[ACCOUNT],inbox_history_enabled=True,owner_confirmation=True,inbox_history_since=0)))
  sent=[];calls=[]
  def fetch(sid):
   self.assertTrue(any(x['type']=='http.response.body' and not x.get('more_body',False) for x in sent),'Network lookup blocked webhook ACK')
   calls.append(sid);return 200,{'username':'incoming_user','name':'Incoming User'}
  app=create_app(self.store,dict(app_secret='test-profile-secret',validated=False),allowed_origins=[],private_dir=root,profile_fetch=fetch)
  raw=json.dumps({'object':'instagram','entry':[{'id':ACCOUNT,'messaging':[{'sender':{'id':'1234'},'recipient':{'id':ACCOUNT},'timestamp':1700000000123,'message':{'mid':'new-profile-mid','text':'synthetic'}}]}]}).encode()
  signature='sha256='+hmac.new(b'test-profile-secret',raw,hashlib.sha256).hexdigest()
  async def run():
   received=False
   async def receive():
    nonlocal received
    if not received:received=True;return dict(type='http.request',body=raw,more_body=False)
    await asyncio.sleep(60);return dict(type='http.disconnect')
   async def send(value):sent.append(value)
   await app(dict(type='http',asgi=dict(version='3.0',spec_version='2.4'),http_version='1.1',method='POST',scheme='http',path='/webhook',raw_path=b'/webhook',query_string=b'',root_path='',server=('test',80),client=('test',123),headers=[(b'x-hub-signature-256',signature.encode()),(b'content-type',b'application/json')]),receive,send)
  asyncio.run(run())
  self.assertEqual(calls,['1234']);self.assertEqual(self.store.status()['conversations'][0]['display_name'],'Incoming User')
  self.assertEqual(self.store.status()['controls'],dict(dm_paused=True,posts_paused=True))
  with self.store._db() as db:self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0],0)
if __name__=='__main__':unittest.main()
