"""Durable event-driven approved publisher. No AI, inbox polling, cron or legacy queue."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import asyncio
import os
import socket
from pathlib import Path
from content_drafts import Drafts


def notify(db_path):
    if not hasattr(socket,'AF_UNIX'):return
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as sock:
            sock.setblocking(False);sock.sendto(b'wake',str(Path(db_path).parent/'approved-publish.notify.sock'))
    except OSError:pass


def requeue_pre_send_failure(store,item,version,evidence):
    """Trusted operator reconciliation only; no network I/O, never clear a send grant.

    In the prior publisher, container_id is committed before status=sending and
    before media_publish can be reached. A NULL container proves no publish grant.
    Require a real read-only reconciliation report as well; feed absence alone is insufficient.
    Master stays paused, preserving the existing exact owner approval for a later explicit resume.
    """
    import json
    drafts=Drafts(store)
    if (evidence.get('item_id')!=item or evidence.get('version')!=version
            or evidence.get('exact_caption_matches')!=[] or evidence.get('durable_container_id') is not None
            or evidence.get('durable_media_id') is not None or evidence.get('public_write_performed') is not False
            or evidence.get('network_methods')!=['GET','GET']):raise ValueError('Read-only reconciliation evidence required')
    with store._db() as db:
        row=db.execute('SELECT v.*,a.* FROM content_versions v JOIN content_actions a USING(item_id,version) WHERE item_id=? AND version=?',(item,version)).fetchone()
        drafts._latest(db,row)
        if (row['status']!='uncertain' or row['container_id'] is not None or row['media_id'] is not None
                or row['approved_binding']!=row['binding'] or row['expires_at']<=store.clock()
                or not db.execute('SELECT posts_paused FROM controls WHERE id=1').fetchone()[0]):raise ValueError('Not a paused proven pre-send failure')
        claim=db.execute('SELECT * FROM content_publish_claims WHERE binding=? AND item_id=? AND version=?',(row['binding'],item,version)).fetchone()
        if claim is None:raise ValueError('Prior claim absent')
        db.execute('CREATE TABLE IF NOT EXISTS content_pre_send_reconciliations (item_id TEXT,version INTEGER,binding TEXT,prior_claim TEXT,evidence TEXT,created_at REAL,PRIMARY KEY(item_id,version))')
        db.execute('INSERT INTO content_pre_send_reconciliations VALUES(?,?,?,?,?,?)',(item,version,row['binding'],json.dumps(dict(claim)),json.dumps(evidence),store.clock()))
        db.execute('DELETE FROM content_publish_claims WHERE binding=?',(row['binding'],))
        detail='Prior preparation failed on verified account namespace mismatch before any durable container/publish grant. Reconciled read-only; exact owner approval retained, waiting for Overview Resume.'
        db.execute("UPDATE content_actions SET status='approved',result=? WHERE item_id=? AND version=?",(json.dumps({'reconciliation':detail}),item,version))
        db.execute("INSERT INTO content_publish_jobs VALUES(?,?,?,'waiting',?,NULL,NULL) ON CONFLICT(item_id,version) DO UPDATE SET status='waiting',error=NULL",(item,version,row['binding'],store.clock()))


class Engine:
    def __init__(self,store,adapter=None):
        self.store=store;self.drafts=Drafts(store);self.adapter=adapter

    def process_once(self):
        with self.store._db() as db:
            if db.execute('SELECT posts_paused FROM controls WHERE id=1').fetchone()[0]:return False
            # Only explicit version-bound approval jobs; never inspect the old queue.
            candidates=db.execute("SELECT j.item_id,j.version FROM content_publish_jobs j JOIN content_actions a USING(item_id,version) WHERE j.status='waiting' ORDER BY j.created_at").fetchall()
            selected=None
            for job in candidates:
                row=db.execute('SELECT v.*,a.* FROM content_versions v JOIN content_actions a USING(item_id,version) WHERE item_id=? AND version=?',(job['item_id'],job['version'])).fetchone()
                gate=self.drafts.not_before(job['item_id'],job['version'],db)
                if gate is not None and self.store.clock()<gate:continue  # durable not-before gate; stays waiting
                try:
                    self.drafts._latest(db,row)
                    if row['status']!='approved' or row['approved_binding']!=row['binding'] or row['expires_at']<=self.store.clock():raise ValueError()
                except (ValueError,TypeError):
                    db.execute("UPDATE content_publish_jobs SET status='blocked',error='Approval denied, stale, expired or outcome uncertain' WHERE item_id=? AND version=?",(job['item_id'],job['version']));continue
                db.execute("UPDATE content_publish_jobs SET status='publishing',started_at=? WHERE item_id=? AND version=? AND status='waiting'",(self.store.clock(),job['item_id'],job['version']))
                selected=(job['item_id'],job['version']);break
        if selected is None:return False
        if self.adapter is None:
            from content_publish import InstagramPublisher
            self.adapter=InstagramPublisher()
        try:result=self.drafts.publish(*selected,self.adapter)
        except Exception:result={'status':'uncertain'}
        state=result.get('status','uncertain')
        if state in ('paused','waiting_not_before'):state='waiting'
        elif state!='published':state='uncertain'
        with self.store._db() as db:
            db.execute('UPDATE content_publish_jobs SET status=?,error=? WHERE item_id=? AND version=?',
                       (state,None if state in ('waiting','published') else 'Publication not confirmed; exact read-only reconciliation required, no automatic retry.',*selected))
        return state!='waiting'


def next_due(store):
    """Seconds until the earliest waiting scheduled job is due (None if none): timer wake, not polling."""
    with store._db() as db:
        row=db.execute("SELECT min(s.not_before) FROM content_publish_jobs j JOIN content_schedule s USING(item_id,version) WHERE j.status='waiting' AND s.not_before>?",(store.clock(),)).fetchone()
    delay = None if row[0] is None else max(1.0,row[0]-store.clock()+1)
    return delay


def recover_alerts(store):
    return 0


class Runtime:
    def __init__(self,engine,directory):
        self.engine=engine;self.directory=Path(directory);self.running=False;self.task=None
        self.event=asyncio.Event();self.cycled=asyncio.Event();self.stopping=False

    async def start(self):
        import fcntl
        self.fd=os.open(self.directory/'approved-publish.lock',os.O_CREAT|os.O_RDWR,0o600)
        try:fcntl.flock(self.fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
         # Another mounted app owns the singleton; never duplicate its worker.
         os.close(self.fd)
         import errno
         if exc.errno not in (errno.EACCES,errno.EAGAIN):raise
         self.follower=True
         return False
        self.path=self.directory/'approved-publish.notify.sock';self.path.unlink(missing_ok=True)
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM);self.sock.bind(str(self.path));os.chmod(self.path,0o600);self.sock.setblocking(False)
        self.loop=asyncio.get_running_loop()
        def receive():
            try:self.sock.recv(1024)
            except BlockingIOError:return
            self.event.set()
        self.loop.add_reader(self.sock.fileno(),receive)
        with self.engine.store._db() as db:
            # Crash-abandoned attempts are NEVER automatically reissued.
            db.execute("UPDATE content_publish_jobs SET status='uncertain',error='Worker interrupted during attempt; reconcile without resend' WHERE status='publishing'")
        self.running=True;self.event.set();self.task=asyncio.create_task(self.run(),name='nexas-approved-publish')

    async def run(self):
        while not self.stopping:
            try:await asyncio.wait_for(self.event.wait(),await asyncio.to_thread(next_due,self.engine.store))
            except asyncio.TimeoutError:pass
            self.event.clear()
            if self.stopping:break
            try:
                await asyncio.to_thread(recover_alerts,self.engine.store)
                while await asyncio.to_thread(self.engine.process_once):
                    if self.stopping:break
            except Exception:
                self.engine.store.add_alert('approved_publisher_error','Approved publishing worker blocked; inspect item errors')
            finally:self.cycled.set()

    def status(self):
        with self.engine.store._db() as db:
            paused=bool(db.execute('SELECT posts_paused FROM controls WHERE id=1').fetchone()[0])
            counts={r[0]:r[1] for r in db.execute('SELECT status,count(*) FROM content_publish_jobs GROUP BY status')}
        return dict(name='approved_publisher',healthy=self.running,ready=self.running and not paused,
            code='master_paused' if paused else 'event_driven_active' if self.running else 'worker_not_running',
            worker_running=self.running,worker_pid=os.getpid(),job_counts=counts,no_polling=True,ai_calls=0,updated_at=self.engine.store.clock())

    async def stop(self):
        self.stopping=True;self.event.set()
        if self.task:await self.task
        if self.running:
            self.loop.remove_reader(self.sock.fileno());self.sock.close();self.path.unlink(missing_ok=True);os.close(self.fd)
        self.running=False
        if self.engine.adapter is not None and hasattr(self.engine.adapter,'close'):self.engine.adapter.close()
