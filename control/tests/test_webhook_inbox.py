"""History-only signed intake: no AI/send queue work, even with paused controls."""
import hashlib,hmac,json,sqlite3,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_support import Store
from api import create_app
ACCOUNT='11111111111111111';APP='2222222222222222'
class InboxHistoryTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name);self.store=Store(self.root/'control.sqlite3')
  self.store.control('pause_dms');self.store.control('pause_posts')
  self.config=dict(enabled=True,receipt_only=True,owner_attested_app_id=APP,account_ids=[ACCOUNT],inbox_history_enabled=True,inbox_history_since=0,owner_confirmation=True)
  (self.root/'webhook-staging.json').write_text(json.dumps(self.config))
  self.client=TestClient(create_app(self.store,dict(app_secret='synthetic-history-secret',validated=False),allowed_origins=[]))
 def body(self,mid='history-mid',sender='person1',echo=False,text='synthetic history test'):
  return {'object':'instagram','entry':[{'id':ACCOUNT,'messaging':[{'sender':{'id':ACCOUNT if echo else sender},'recipient':{'id':sender if echo else ACCOUNT},'timestamp':1700000000123,'message':{'mid':mid,'text':text,'is_echo':echo}}]}]}
 def post(self,body,client=None,signature=True):
  raw=json.dumps(body).encode();sig='sha256='+hmac.new(b'synthetic-history-secret',raw,hashlib.sha256).hexdigest()
  return (client or self.client).post('/webhook',content=raw,headers={'X-Hub-Signature-256':sig if signature else 'sha256=invalid'})
 def count(self,table):
  with self.store._db() as db:return db.execute('SELECT count(*) FROM '+table).fetchone()[0]
 def test_live_signed_intake_visible_while_paused_without_ai_queue(self):
  body=self.body()
  with patch.object(self.store,'ingest',side_effect=AssertionError('no AI work')),patch.object(self.store,'prepare_send',side_effect=AssertionError('no send')):
   self.assertEqual(self.post(body).status_code,200)
   self.assertEqual(self.post(body).status_code,200)
  token=self.store.exchange_code(self.store.issue_code('123456789'))
  state=self.client.get('/state',headers={'Authorization':'Bearer '+token}).json()
  self.assertEqual(len(state['conversations']),1)
  c=state['conversations'][0]
  self.assertEqual(c['id'],'instagram:'+ACCOUNT+':person1');self.assertEqual(c['participant_id'],'person1');self.assertIsNone(c['username'])
  self.assertEqual(len(c['messages']),1);self.assertEqual(c['messages'][0]['text'],'synthetic history test');self.assertEqual(c['messages'][0]['created_at'],1700000000.123)
  self.assertEqual(self.count('events'),0);self.assertEqual(state['usage']['ai_calls'],0)
  self.assertEqual(state['controls'],dict(dm_paused=True,posts_paused=True));self.assertIsNone(self.store.claim())
 def test_transient_projection_failure_retains_receipt_and_recovers_on_restart(self):
  with patch('webhook_inbox.project_history',side_effect=sqlite3.OperationalError('synthetic lock')):
   self.assertEqual(self.post(self.body()).status_code,200)
  self.assertEqual(self.count('webhook_quarantine_receipts'),1);self.assertEqual(self.count('messages'),0)
  with patch('webhook_quarantine.time.time',return_value=time.time()+31):
   TestClient(create_app(self.store,dict(app_secret='synthetic-history-secret',validated=False),allowed_origins=[]))
  self.assertEqual(self.count('messages'),1);self.assertEqual(self.count('events'),0)
  with self.store._db() as db:
   self.assertEqual(tuple(db.execute('SELECT status,attempts FROM webhook_inbox_receipts').fetchone()),('applied',2))
 def test_history_mode_overrides_validated_reply_path(self):
  client=TestClient(create_app(self.store,dict(app_secret='synthetic-history-secret',validated=True,account_ids=[ACCOUNT],conversation_ids={'person1':'would-have-queued'}),allowed_origins=[]))
  with patch.object(self.store,'ingest',side_effect=AssertionError('must not queue')):
   self.assertEqual(self.post(self.body(),client=client).status_code,200)
  self.assertEqual(self.count('messages'),1);self.assertEqual(self.count('events'),0)
 def test_authenticated_refresh_recovers_due_projection(self):
  with patch('webhook_inbox.project_history',side_effect=sqlite3.OperationalError('synthetic lock')):
   self.assertEqual(self.post(self.body()).status_code,200)
  token=self.store.exchange_code(self.store.issue_code('123456789'))
  with patch('webhook_quarantine.time.time',return_value=time.time()+31):
   response=self.client.get('/state',headers={'Authorization':'Bearer '+token})
  self.assertEqual(len(response.json()['conversations']),1)
  self.assertEqual(self.count('events'),0)
 def test_rejects_unsigned_invalid_and_unrelated_before_any_persistence(self):
  self.assertEqual(self.post(self.body(),signature=False).status_code,403)
  self.assertEqual(self.client.post('/webhook',json=self.body()).status_code,403)
  body=self.body();body['entry'][0]['id']='unrelated'
  self.assertEqual(self.post(body).status_code,403)
  body=self.body();body['entry'][0]['messaging'][0]['recipient']['id']='unrelated'
  self.assertEqual(self.post(body).status_code,403)
  self.assertEqual(self.count('webhook_quarantine_receipts'),0);self.assertEqual(self.count('messages'),0);self.assertEqual(self.count('events'),0)
 def test_echo_retained_only_in_receipts(self):
  self.assertEqual(self.post(self.body(echo=True)).status_code,200)
  self.assertEqual(self.count('messages'),0);self.assertEqual(self.count('events'),0)
 def test_approved_backfill_once_and_duplicate_delivery_share_message_id(self):
  self.config['inbox_history_enabled']=False
  (self.root/'webhook-staging.json').write_text(json.dumps(self.config))
  client=TestClient(create_app(self.store,dict(app_secret='synthetic-history-secret',validated=False),allowed_origins=[]))
  body=self.body(text='NEXA-DM-TEST-7319')
  self.assertEqual(self.post(body,client=client).status_code,200)
  self.assertEqual(self.post(self.body(mid='not-approved'),client=client).status_code,200)
  self.assertEqual(self.count('messages'),0)
  digest=hashlib.sha256(json.dumps(body).encode()).hexdigest()
  self.config.update(inbox_history_enabled=True,inbox_history_since=time.time(),inbox_backfill_digests=[digest])
  (self.root/'webhook-staging.json').write_text(json.dumps(self.config))
  for _ in range(2):client=TestClient(create_app(self.store,dict(app_secret='synthetic-history-secret',validated=False),allowed_origins=[]))
  self.assertEqual(self.count('messages'),1)
  duplicate=self.body(text='NEXA-DM-TEST-7319');duplicate['entry'][0]['messaging'][0]['delivery_metadata']='synthetic duplicate envelope'
  self.assertEqual(self.post(duplicate,client=client).status_code,200)
  self.assertEqual(self.count('messages'),1);self.assertEqual(self.count('webhook_inbox_sources'),1);self.assertEqual(self.count('events'),0)
 def test_existing_composio_message_and_participant_merge_preserve_takeover(self):
  self.store.record_history('existing-composio-thread','person1','actual_existing_name',[dict(id='history-mid',direction='inbound',text='synthetic history test',created_at=1700000000)])
  self.store.control('takeover','existing-composio-thread')
  self.assertEqual(self.post(self.body()).status_code,200)
  self.assertEqual(self.post(self.body(mid='next-mid')).status_code,200)
  state=self.store.status();self.assertEqual(len(state['conversations']),1)
  c=state['conversations'][0];self.assertEqual(c['id'],'existing-composio-thread');self.assertTrue(c['takeover']);self.assertEqual(c['username'],'actual_existing_name')
  self.assertEqual(len(c['messages']),2);self.assertEqual(c['messages'][0]['created_at'],1700000000.123);self.assertEqual(self.count('events'),0)
 def test_bounded_recovery_stops_after_three_attempts_with_alert(self):
  from webhook_quarantine import Quarantine
  now=time.time()
  with patch('webhook_inbox.project_history',side_effect=sqlite3.OperationalError('synthetic lock')) as projected:
   self.assertEqual(self.post(self.body()).status_code,200)
   for elapsed in (31,100,1000):
    with patch('webhook_quarantine.time.time',return_value=now+elapsed):Quarantine(self.store.db_path,self.config).recover_history()
   self.assertEqual(projected.call_count,3)
  with self.store._db() as db:self.assertEqual(tuple(db.execute('SELECT status,attempts FROM webhook_inbox_receipts').fetchone()),('failed',3))
  self.assertEqual(len(self.store.status()['alerts']),1);self.assertEqual(self.count('webhook_quarantine_receipts'),1);self.assertEqual(self.count('messages'),0);self.assertEqual(self.count('events'),0)
 def test_non_text_dm_retains_real_identity_and_empty_text_without_invented_content(self):
  body=self.body();del body['entry'][0]['messaging'][0]['message']['text']
  body['entry'][0]['messaging'][0]['message']['attachments']=[{'type':'image','payload':{'url':'https://example.invalid/synthetic'}}]
  self.assertEqual(self.post(body).status_code,200)
  self.assertEqual(self.count('messages'),1)
  c=self.store.status()['conversations'][0];self.assertEqual(c['messages'][0]['text'],'');self.assertEqual(c['messages'][0]['status'],'received_non_text_webhook_history');self.assertEqual(self.count('events'),0)
 def test_stored_unsigned_unrelated_and_tampered_receipts_cannot_backfill(self):
  from webhook_quarantine import PROVENANCE,Quarantine
  records=[]
  for kind in ('unsigned','unrelated','tampered'):
   body=self.body(mid=kind)
   if kind=='unrelated':body['entry'][0]['id']='other-account'
   raw=json.dumps(body).encode();digest='0'*64 if kind=='tampered' else hashlib.sha256(raw).hexdigest()
   records.append((digest,raw,'unsigned' if kind=='unsigned' else PROVENANCE,APP,time.time()))
  with self.store._db() as db:db.executemany('INSERT INTO webhook_quarantine_receipts VALUES(?,?,?,?,?)',records)
  config={**self.config,'inbox_history_since':time.time()+100,'inbox_backfill_digests':[r[0] for r in records]}
  Quarantine(self.store.db_path,config)
  self.assertEqual(self.count('messages'),0);self.assertEqual(self.count('webhook_inbox_sources'),0);self.assertEqual(self.count('events'),0)
 def test_duplicate_message_id_cannot_move_to_another_participant(self):
  self.assertEqual(self.post(self.body()).status_code,200)
  self.assertEqual(self.post(self.body(sender='other-person')).status_code,200)
  self.assertEqual(self.count('messages'),1);self.assertEqual(self.count('conversations'),1)
  self.assertEqual(self.store.status()['conversations'][0]['participant_id'],'person1');self.assertEqual(self.count('events'),0)
 def test_empty_authenticated_checks_do_not_call_model_or_create_any_work(self):
  token=self.store.exchange_code(self.store.issue_code('123456789'))
  with patch('subprocess.Popen',side_effect=AssertionError('no model process')),patch('socket.socket.connect',side_effect=AssertionError('no model or send network')):
   for _ in range(3):self.assertEqual(self.client.get('/state',headers={'Authorization':'Bearer '+token}).status_code,200)
  self.assertEqual(self.count('events'),0);self.assertEqual(self.count('webhook_inbox_receipts'),0);self.assertEqual(self.store.status()['usage']['ai_calls'],0)
if __name__=='__main__':unittest.main()
