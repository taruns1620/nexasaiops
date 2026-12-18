"""Official Meta transport and singleton wake-driven runtime; never polls inboxes."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import asyncio,json,os,time
from pathlib import Path
from direct_replies import ACCOUNT,KEY,settings,queue_verified,AccessBlocked,MetaReadError,ModelBlocked

def attach_lifespan(app,worker):
 from contextlib import asynccontextmanager
 original=app.router.lifespan_context
 @asynccontextmanager
 async def combined(application):
  async with original(application) as state:
   await worker.start()
   try:yield state
   finally:await worker.stop()
 app.router.lifespan_context=combined

def notify(db_path):
 import socket
 if not hasattr(socket,'AF_UNIX'):return
 try:
  with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as sock:
   sock.setblocking(False);sock.sendto(b'wake',str(Path(db_path).parent/'direct-dm.notify.sock'))
 except OSError:pass

class MetaTransport:
 def __init__(self,directory,client=None,credentials=None):
  import httpx
  self.directory=Path(directory);self.client=client or httpx.Client(timeout=15,follow_redirects=False)
  self.credentials=credentials or self._credentials;self.threads={}
 def _credentials(self):
  import hashlib
  from integration_setup import read_config
  cfg=read_config(self.directory)
  try:proof=json.loads((self.directory/'profile-authorization.json').read_text())
  except (OSError,ValueError):raise AccessBlocked('account_proof_missing') from None
  value=cfg.get('INSTAGRAM_ACCESS_TOKEN') or ''
  if cfg.get('INSTAGRAM_ACCOUNT_ID')!=ACCOUNT or cfg.get('INSTAGRAM_LOGIN_FLOW')!='instagram' or proof.get('account_id')!=ACCOUNT or not value or proof.get('token_sha256')!=hashlib.sha256(value.encode()).hexdigest():raise AccessBlocked('account_proof_changed')
  return value
 def request(self,method,node,**kwargs):
  from urllib.parse import quote
  response=self.client.request(method,f'https://graph.instagram.com/{GRAPH_VERSION}/'+quote(node,safe='/'),headers={'Authorization':'Bearer '+self.credentials()},**kwargs)
  data=response.json()
  if method=='GET' and response.status_code!=200:
   error=data.get('error') or {};raise MetaReadError(response.status_code,error.get('code'),error.get('error_subcode'))
  return response.status_code,data
 def normalize(self,message):
  from core import Store
  sender=str(message['from']['id']);to=message['to']['data']
  if len(to)!=1:raise AccessBlocked('message_recipient_ambiguous')
  recipient=str(to[0]['id'])
  if sender!=ACCOUNT and recipient!=ACCOUNT:raise AccessBlocked('message_account_mismatch')
  return dict(id=message['id'],sender_id=sender,recipient_id=recipient,direction='outbound' if sender==ACCOUNT else 'inbound',text=message.get('message',''),created_at=Store._timestamp(message['created_time']))
 def snapshot(self,sender):
  if sender not in self.threads:
   _,data=self.request('GET',ACCOUNT+'/conversations',params={'user_id':sender,'fields':'id,participants','limit':2})
   rows=data.get('data',[])
   if len(rows)!=1:raise AccessBlocked('exact_conversation_missing')
   if {str(p['id']) for p in rows[0].get('participants',{}).get('data',[])}!={ACCOUNT,sender}:raise AccessBlocked('conversation_participants_unverified')
   self.threads[sender]=rows[0]['id']
  _,data=self.request('GET',self.threads[sender],params={'fields':'messages.limit(20){id,created_time,from,to,message}'})
  messages=[self.normalize(m) for m in data.get('messages',{}).get('data',[])]
  if any((m['recipient_id'] if m['direction']=='outbound' else m['sender_id'])!=sender for m in messages):raise AccessBlocked('message_sender_unverified')
  return messages
 def send(self,sender,text):
  if not text or len(text.encode())>1000:raise ValueError('Message exceeds official byte limit')
  return self.request('POST',ACCOUNT+'/messages',json={'recipient':{'id':sender},'message':{'text':text}})
 def read_message(self,mid):
  _,data=self.request('GET',mid,params={'fields':'id,created_time,from,to,message'})
  return self.normalize(data)
 def close(self):self.client.close()

def model_reply(store,history):
 import subprocess,sys
 try:
  result=subprocess.run([sys.executable,str(Path(__file__).with_name('direct_model_call.py')),store.db_path],input=json.dumps(history),text=True,capture_output=True,timeout=80)
  payload=json.loads(result.stdout)
 except Exception as exc:raise ModelBlocked(type(exc).__name__) from None
 if result.returncode or not payload.get('ok'):raise ModelBlocked(payload.get('error_kind','model_call_failed'))
 return payload['answer']

class Runtime:
 def __init__(self,engine,directory):
  self.engine=engine;self.directory=Path(directory);self.running=False;self.stopping=False
  self.event=asyncio.Event();self.cycled=asyncio.Event();self.lock=asyncio.Lock();self.task=None
 def wake(self):
  if self.running:self.loop.call_soon_threadsafe(self.event.set)
  else:notify(self.engine.store.db_path)
 async def start(self):
  import fcntl,socket
  if self.running:return
  self.fd=os.open(self.directory/'direct-dm-worker.lock',os.O_CREAT|os.O_RDWR,0o600)
  try:fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except OSError as exc:
   # Another mounted app owns the singleton; never duplicate its worker.
   os.close(self.fd)
   import errno
   if exc.errno not in (errno.EACCES,errno.EAGAIN):raise
   self.follower=True
   return False
  self.path=self.directory/'direct-dm.notify.sock';self.path.unlink(missing_ok=True)
  self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM);self.sock.bind(str(self.path));os.chmod(self.path,0o600);self.sock.setblocking(False)
  self.loop=asyncio.get_running_loop()
  def receive():
   try:self.sock.recv(1024)
   except BlockingIOError:return
   self.event.set()
  self.loop.add_reader(self.sock.fileno(),receive)
  with self.engine.store._db() as db:
   for row in db.execute("SELECT id,status,attempts,send_claimed_at FROM events WHERE source='meta_direct' AND status IN ('claimed','sending')").fetchall():
    state='uncertain' if row['status']=='sending' or row['send_claimed_at'] else ('failed' if row['attempts']>=3 else 'retry')
    self.engine.store._event_status(db,row['id'],state)
  self.running=True;self.event.set();self.task=asyncio.create_task(self.run(),name='nexas-direct-dm')
 def status(self):
  with self.engine.store._db() as db:
   cfg=settings(db);paused=bool(db.execute('SELECT dm_paused FROM controls WHERE id=1').fetchone()[0])
   counts={r[0]:r[1] for r in db.execute("SELECT status,count(*) FROM events WHERE source='meta_direct' GROUP BY status")}
  reason=cfg.get('blocked_reason') or ('worker_not_running' if not self.running else 'not_configured' if not cfg.get('enabled') else 'owner_paused' if paused else 'controlled_test_only' if cfg.get('mode')=='test' else None)
  return dict(name='direct_dm_replies',healthy=bool(self.running and cfg.get('enabled') and not cfg.get('blocked_reason')),ready=reason is None,code=reason or 'event_driven_active',blocked_reason=reason,worker_running=self.running,worker_pid=os.getpid(),worker='single_vps_event_worker',mode=cfg.get('mode','not_configured'),provider=cfg.get('provider','openai-codex'),model=cfg.get('model'),activation_cutoff=cfg.get('cutoff'),event_counts=counts,no_polling=True,paid_fallback=False,updated_at=self.engine.store.clock())
 def deadline(self):
  with self.engine.store._db() as db:
   cfg=settings(db)
   if not cfg.get('enabled') or cfg.get('blocked_reason') or db.execute('SELECT dm_paused FROM controls WHERE id=1').fetchone()[0]:return None
   row=db.execute("SELECT min(e.next_attempt) FROM events e JOIN conversations c ON c.id=e.conversation_id WHERE e.source='meta_direct' AND e.status IN ('pending','retry') AND c.takeover=0 AND NOT EXISTS(SELECT 1 FROM events prior WHERE prior.conversation_id=e.conversation_id AND prior.id<>e.id AND prior.status IN ('claimed','sending','uncertain'))").fetchone()
   return None if row[0] is None else max(0,row[0]-self.engine.store.clock())
 async def run(self):
  while not self.stopping:
   delay=self.deadline()
   try:
    if delay is None:await self.event.wait()
    else:await asyncio.wait_for(self.event.wait(),timeout=delay)
   except asyncio.TimeoutError:pass
   self.event.clear()
   if self.stopping:break
   try:
    async with self.lock:await asyncio.to_thread(self.engine.process_once)
    health=self.status();self.engine.store.update_integration('direct_dm_replies',{k:v for k,v in health.items() if k not in ('name','updated_at')})
   except Exception:
    self.running=False;self.engine.store.add_alert('direct_runtime_stopped','Direct worker stopped unexpectedly; owner intervention required');break
   finally:self.cycled.set()
 async def controlled_test(self,mid):
  async with self.lock:
   with self.engine.store._db() as db:
    cfg=settings(db)
    if cfg.get('mode')!='test' or mid!=(cfg.get('controlled_test') or {}).get('event_id'):raise ValueError('Controlled test is not authorized')
    queue_verified(db,mid,self.engine.store.clock())
   await asyncio.to_thread(self.engine.process_once)
   with self.engine.store._db() as db:
    row=db.execute('SELECT e.status,e.reply_id,r.http_status,r.error_code,r.error_subcode,r.readback,r.send_count FROM events e LEFT JOIN direct_reply_results r ON r.event_id=e.id WHERE e.id=?',(mid,)).fetchone()
    return dict(row) if row else dict(status='not_eligible')
 async def stop(self):
  if not self.running and self.task is None:return
  self.stopping=True;self.event.set()
  if self.task:await self.task
  self.running=False;self.loop.remove_reader(self.sock.fileno());self.sock.close();self.path.unlink(missing_ok=True);os.close(self.fd)
  if hasattr(self.engine.transport,'close'):self.engine.transport.close()
