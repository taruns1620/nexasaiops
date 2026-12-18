import importlib.util,json,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_support import Store
from webhook_quarantine import Quarantine
ACCOUNT='11111111111111111'
class DirectTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.now=time.time()
  self.store=Store(Path(self.tmp.name)/'control.sqlite3',clock=lambda:self.now)
  self.store.control('pause_posts')
  self.config=dict(enabled=True,receipt_only=True,owner_attested_app_id='2222222222222222',account_ids=[ACCOUNT],inbox_history_enabled=True,owner_confirmation=True,inbox_history_since=0)
  self.quarantine=Quarantine(self.store.db_path,self.config)
 def incoming(self,mid='new',age=0,echo=False,account=ACCOUNT):
  body={'object':'instagram','entry':[{'id':account,'messaging':[{'sender':{'id':ACCOUNT if echo else '1234'},'recipient':{'id':'1234' if echo else ACCOUNT},'timestamp':(self.now-age)*1000,'message':{'mid':mid,'text':'Hi','is_echo':echo}}]}]}
  self.quarantine.persist(json.dumps(body).encode(),body)
 def activate(self):
  from direct_replies import configure
  configure(self.store,dict(enabled=True,mode='live',cutoff=self.now-1,account_id=ACCOUNT,blocked_reason=None,model='synthetic-test'))
 def test_only_new_verified_inbound_is_queued_exactly_once(self):
  self.assertIsNotNone(importlib.util.find_spec('direct_replies'),'Direct event-driven replies are not implemented')
  self.activate();self.incoming('old',age=10);self.incoming();self.incoming();self.incoming('echo',echo=True)
  with self.store._db() as db:
   self.assertEqual([tuple(r) for r in db.execute('SELECT id,source,status FROM events')],[('new','meta_direct','pending')])
  self.assertEqual(self.store.status()['controls'],dict(dm_paused=False,posts_paused=True))
 def test_direct_reply_model_once_send_once_and_exact_readback(self):
  import direct_replies as module
  self.assertTrue(hasattr(module,'Engine'),'Direct reply worker is missing')
  self.activate();self.incoming()
  reply="Hi, I'm the NEXAS AI Ops AI assistant. What would you like help with?"
  ai=Mock(return_value=dict(action='reply',text=reply))
  transport=Mock();transport.snapshot.return_value=[dict(id='new',direction='inbound',text='Hi',created_at=self.now)]
  transport.send.return_value=(200,dict(recipient_id='1234',message_id='reply-id'))
  transport.read_message.return_value=dict(id='reply-id',direction='outbound',sender_id=ACCOUNT,recipient_id='1234',text=reply,created_at=self.now)
  worker=module.Engine(self.store,ai,transport)
  result=worker.process_once();self.assertEqual(result['status'],'verified');self.assertEqual(result['reply_id'],'reply-id')
  self.incoming();worker.process_once()
  self.assertEqual(ai.call_count,1);self.assertEqual(transport.send.call_count,1)
  self.assertEqual(self.store.history('instagram:'+ACCOUNT+':1234')[-1]['status'],'sent_verified')
 def worker(self):
  from direct_replies import Engine
  reply="Hi, I'm the NEXAS AI Ops AI assistant. How can I help?"
  ai=Mock(return_value=dict(action='reply',text=reply));transport=Mock()
  transport.snapshot.return_value=[dict(id='new',direction='inbound',text='Hi',created_at=self.now)]
  transport.send.return_value=(200,dict(recipient_id='1234',message_id='reply-id'))
  transport.read_message.return_value=dict(id='reply-id',direction='outbound',sender_id=ACCOUNT,recipient_id='1234',text=reply,created_at=self.now)
  return Engine(self.store,ai,transport),ai,transport
 def test_global_pause_and_expired_window_make_zero_model_or_send_calls(self):
  self.activate();self.incoming();w,ai,t=self.worker();self.store.control('pause_dms');w.process_once();self.assertEqual(ai.call_count,0)
  self.store.control('resume_dms');self.now+=86401;w.process_once();self.assertEqual(ai.call_count,0);self.assertEqual(t.send.call_count,0)
 def test_takeover_after_model_holds_draft_and_release_does_not_repeat_model(self):
  self.activate();self.incoming();w,ai,t=self.worker();answer=ai.return_value
  def decision(history):self.store.control('takeover','instagram:'+ACCOUNT+':1234');return answer
  ai.side_effect=decision
  w.process_once();self.assertEqual(t.send.call_count,0)
  self.store.control('release','instagram:'+ACCOUNT+':1234');w.process_once()
  self.assertEqual(t.send.call_count,1);self.assertEqual(ai.call_count,1)
 def test_ambiguous_send_is_never_retried(self):
  self.activate();self.incoming();w,ai,t=self.worker();t.send.side_effect=TimeoutError('synthetic uncertain send')
  self.assertEqual(w.process_once()['status'],'uncertain');self.now+=1000;w.process_once()
  self.assertEqual(t.send.call_count,1)
 def test_accepted_send_with_failed_readback_is_uncertain_not_resent(self):
  self.activate();self.incoming();w,ai,t=self.worker();t.read_message.side_effect=TimeoutError('synthetic readback')
  self.assertEqual(w.process_once()['status'],'uncertain');self.now+=1000;w.process_once();self.assertEqual(t.send.call_count,1)
  self.assertEqual(self.store.history('instagram:'+ACCOUNT+':1234')[-1]['status'],'accepted_readback_pending')
 def test_explicit_rate_rejection_retries_saved_draft_not_model(self):
  self.activate();self.incoming();w,ai,t=self.worker();t.send.side_effect=[(429,{'error':{'code':4}}),(200,{'recipient_id':'1234','message_id':'reply-id'})]
  self.assertEqual(w.process_once()['status'],'retry');self.now+=31
  self.assertEqual(w.process_once()['status'],'verified');self.assertEqual(ai.call_count,1);self.assertEqual(t.send.call_count,2)
 def test_controlled_exception_is_only_one_exact_historical_message(self):
  from direct_replies import configure,queue_verified
  self.incoming('approved',age=10);self.incoming('unapproved',age=5)
  configure(self.store,dict(enabled=True,mode='test',cutoff=self.now,account_id=ACCOUNT,controlled_test=dict(event_id='approved',sender_id='1234',created_at=self.now-10)))
  with self.store._db() as db:
   self.assertTrue(queue_verified(db,'approved',self.now));self.assertFalse(queue_verified(db,'approved',self.now));self.assertFalse(queue_verified(db,'unapproved',self.now))
 def test_unsafe_business_reply_is_escalated_without_send(self):
  self.activate();self.incoming();w,ai,t=self.worker();ai.return_value=dict(action='reply',text='I promise a refund and discount')
  self.assertEqual(w.process_once()['status'],'escalated');self.assertEqual(t.send.call_count,0)
 def test_direct_meta_transport_uses_only_official_account_paths_and_verifies_readback(self):
  import httpx,direct_replies as module
  self.assertTrue(hasattr(module,'MetaTransport'),'Direct Meta transport missing')
  observed=[]
  def handle(req):
   observed.append((req.method,req.url.path));self.assertNotIn('synthetic-token',str(req.url));self.assertEqual(req.headers['Authorization'],'Bearer synthetic-token')
   if req.method=='POST':
    self.assertEqual(json.loads(req.content),{'recipient':{'id':'1234'},'message':{'text':'Synthetic reply'}})
    return httpx.Response(200,json={'recipient_id':'1234','message_id':'remote-reply'})
   if req.url.path.endswith('/conversations'):return httpx.Response(200,json={'data':[{'id':'remote-thread','participants':{'data':[{'id':ACCOUNT},{'id':'1234'}]}}]})
   msg=dict(id='new' if req.url.path.endswith('remote-thread') else 'remote-reply',message='Hi' if req.url.path.endswith('remote-thread') else 'Synthetic reply',created_time='2026-11-14T04:00:00+00:00',**{'from':{'id':'1234' if req.url.path.endswith('remote-thread') else ACCOUNT},'to':{'data':[{'id':ACCOUNT if req.url.path.endswith('remote-thread') else '1234'}]}})
   return httpx.Response(200,json={'messages':{'data':[msg]}} if req.url.path.endswith('remote-thread') else msg)
  client=httpx.Client(transport=httpx.MockTransport(handle));self.addCleanup(client.close)
  transport=module.MetaTransport(Path(self.tmp.name),client=client,credentials=lambda:'synthetic-token')
  self.assertEqual(transport.snapshot('1234')[0]['direction'],'inbound')
  self.assertEqual(transport.send('1234','Synthetic reply')[0],200)
  self.assertEqual(transport.read_message('remote-reply')['sender_id'],ACCOUNT)
  self.assertEqual(observed[-2],('POST','/v27.0/'+ACCOUNT+'/messages'))
 def test_runtime_singleton_sleeps_on_empty_inbox_and_receives_control_signal(self):
  import asyncio,direct_replies as module
  self.assertTrue(hasattr(module,'Runtime'),'Event-driven runtime missing')
  self.activate();w,ai,t=self.worker()
  async def check():
   runtime=module.Runtime(w,Path(self.tmp.name));await runtime.start()
   try:
    await asyncio.wait_for(runtime.cycled.wait(),2);self.assertTrue(runtime.running)
    runtime.cycled.clear();self.store.control('pause_dms')
    await asyncio.wait_for(runtime.cycled.wait(),2)
    self.assertEqual(runtime.status()['blocked_reason'],'owner_paused');self.assertEqual(ai.call_count,0)
   finally:await runtime.stop()
  asyncio.run(check())
 def test_dashboard_resume_is_blocked_if_direct_worker_not_running(self):
  from api import create_app
  from fastapi.testclient import TestClient
  self.activate();self.store.control('pause_dms')
  client=TestClient(create_app(self.store,dict(app_secret='test-only',validated=False),allowed_origins=[]))
  code=self.store.issue_code('123456789');token=self.store.exchange_code(code);headers={'Authorization':'Bearer '+token}
  response=client.post('/control',json={'action':'resume_dms'},headers=headers)
  self.assertEqual(response.status_code,409);self.assertIn('worker',response.json()['detail'])
  self.assertTrue(self.store.status()['controls']['dm_paused'])
 def test_auth_rejection_pauses_worker_once_without_repeated_send(self):
  self.activate();self.incoming();w,ai,t=self.worker();t.send.return_value=(403,{'error':{'code':200,'error_subcode':123}})
  self.assertEqual(w.process_once()['status'],'failed_meta_send');w.process_once()
  self.assertEqual(t.send.call_count,1);self.assertTrue(self.store.status()['controls']['dm_paused'])
  with self.assertRaises(ValueError):self.store.control('resume_dms')
 def test_meta_readback_http_failure_keeps_uncertain_send_block(self):
  from direct_replies import MetaReadError
  self.activate();self.incoming();w,ai,t=self.worker();t.read_message.side_effect=MetaReadError(400,100)
  self.assertEqual(w.process_once()['status'],'uncertain');self.now+=1000;w.process_once();self.assertEqual(t.send.call_count,1)
 def test_runtime_lifespan_is_composed_with_existing_parent_lifespan(self):
  import direct_runtime as module
  from contextlib import asynccontextmanager
  from fastapi import FastAPI
  from fastapi.testclient import TestClient
  from types import SimpleNamespace
  self.assertTrue(hasattr(module,'attach_lifespan'),'Parent lifespan composition missing')
  calls=[]
  @asynccontextmanager
  async def base(app):
   calls.append('base_start');yield;calls.append('base_stop')
  async def start():calls.append('worker_start')
  async def stop():calls.append('worker_stop')
  app=FastAPI(lifespan=base);module.attach_lifespan(app,SimpleNamespace(start=start,stop=stop))
  with TestClient(app):self.assertEqual(calls,['base_start','worker_start'])
  self.assertEqual(calls,['base_start','worker_start','worker_stop','base_stop'])
 def test_ingestion_metadata_does_not_falsely_claim_no_reply_work(self):
  self.activate();self.incoming()
  metadata=self.quarantine.metadata(True)
  self.assertTrue(metadata['outbound_work_created']);self.assertEqual(metadata['ingestion_mode'],'signed_history_with_direct_replies')
if __name__=='__main__':unittest.main()
