"""Direct, event-driven Instagram replies. No polling transport or paid fallback."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import json,math,time
ACCOUNT=ACCOUNT_ID
KEY='direct_reply_settings'

def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS direct_reply_results (
        event_id TEXT PRIMARY KEY,http_status INTEGER,error_code INTEGER,error_subcode INTEGER,
        reply_id TEXT,readback TEXT,send_count INTEGER NOT NULL DEFAULT 0,updated_at REAL NOT NULL)''')

def settings(db):
    row=db.execute('SELECT value FROM metadata WHERE key=?',(KEY,)).fetchone()
    return json.loads(row[0]) if row else {}

def configure(store,value):
    assert value.get('account_id')==ACCOUNT and type(value.get('enabled')) is bool
    assert value.get('mode') in ('live','test','blocked') and type(value.get('cutoff')) in (int,float) and math.isfinite(value['cutoff'])
    with store._db() as db:
        initialize(db)
        db.execute('INSERT INTO metadata VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(KEY,store._safe_json(value)))

def queue_verified(db,mid,now):
    cfg=settings(db)
    if not cfg.get('enabled') or cfg.get('blocked_reason') or cfg.get('mode') not in ('test','live'):return False
    row=db.execute('''SELECT m.*,c.participant_id,s.account_id,s.sender_id,s.recipient_id,r.received_at
        FROM messages m JOIN conversations c ON c.id=m.conversation_id
        JOIN webhook_inbox_sources s ON s.message_id=m.id
        JOIN webhook_quarantine_receipts r ON r.digest=s.receipt_digest
        WHERE m.id=? AND m.direction='inbound' AND s.provenance='meta_webhook_history_only'
        AND r.provenance='signed_unverified_quarantine' ''',(mid,)).fetchone()
    if not row or row['account_id']!=ACCOUNT or row['recipient_id']!=ACCOUNT or row['sender_id']!=row['participant_id'] or row['sender_id']==ACCOUNT or not row['text'].strip():return False
    test=cfg.get('controlled_test') or {}
    exception=(mid==test.get('event_id') and row['sender_id']==test.get('sender_id') and row['created_at']==test.get('created_at'))
    if cfg['mode']=='test' and not exception:return False
    if not exception and (row['created_at']<cfg['cutoff'] or row['received_at']<cfg['cutoff']):return False
    if row['created_at']>now+1 or row['created_at']<=now-86400:return False
    inserted=db.execute('''INSERT OR IGNORE INTO events
        (id,conversation_id,participant_id,username,text,created_at,source,status)
        VALUES(?,?,?,NULL,?,?,'meta_direct','pending')''',(mid,row['conversation_id'],row['participant_id'],row['text'],row['created_at'])).rowcount
    if inserted:db.execute("UPDATE messages SET status='pending' WHERE id=?",(mid,))
    return bool(inserted)

class AccessBlocked(RuntimeError):
    pass

class MetaReadError(RuntimeError):
    def __init__(self,http,code=None,subcode=None):self.http,self.code,self.subcode=http,code,subcode

class ModelBlocked(RuntimeError):
    pass

class Engine:
    def __init__(self,store,ai,transport):
        self.store,self.ai,self.transport=store,ai,transport
        with store._db() as db:initialize(db)
    def finish(self,event,status):
        with self.store._db() as db:
            if status.startswith('held_'):
                self.store._event_status(db,event['id'],'expired' if 'outside_24h' in status else 'pending')
                db.execute('UPDATE messages SET status=? WHERE id=?',(status,event['id']))
            else:self.store._event_status(db,event['id'],status)
        return dict(status=status,event_id=event['id'])
    def block(self,reason):
        with self.store._db() as db:cfg=settings(db)
        cfg.update(enabled=False,mode='blocked',blocked_reason=reason)
        configure(self.store,cfg)
        self.store.control('pause_dms',actor='direct_worker_fail_closed')
        self.store.add_alert('direct_replies_blocked',reason)

    def gate(self,event):
        with self.store._db() as db:
            cfg=settings(db)
            if not cfg.get('enabled') or cfg.get('blocked_reason'):return 'worker_blocked'
            if cfg.get('mode')=='test' and event['id']!=(cfg.get('controlled_test') or {}).get('event_id'):return 'controlled_test_only'
            if db.execute('SELECT dm_paused FROM controls WHERE id=1').fetchone()[0]:return 'owner_paused'
            if db.execute('SELECT takeover FROM conversations WHERE id=?',(event['conversation_id'],)).fetchone()[0]:return 'human_takeover'
            if not -1<=self.store.clock()-event['created_at']<86400:return 'outside_24h'
        return None
    def process_once(self):
        with self.store._db() as db:
            cfg=settings(db)
        if not cfg.get('enabled') or cfg.get('blocked_reason'):return dict(status='blocked')
        event=self.store.claim(source='meta_direct')
        if event is None:return dict(status='idle')
        try:return self._process_event(event)
        except (AccessBlocked,ModelBlocked):
            self.block('direct_account_or_subscription_access_blocked')
            return self.finish(event,'failed_access')
        except MetaReadError as exc:
            with self.store._db() as db:sending=db.execute('SELECT status FROM events WHERE id=?',(event['id'],)).fetchone()[0]=='sending'
            if sending:
                self.store.fail(event['id'],'DIRECT_READBACK_UNCERTAIN',uncertain=True)
                return dict(status='uncertain',event_id=event['id'])
            if exc.http<500 and exc.http!=429:
                self.block('direct_meta_read_rejected_'+str(exc.code))
                return self.finish(event,'failed_meta_read')
            self.store.fail(event['id'],'DIRECT_READ_RETRY')
            return dict(status='retry',event_id=event['id'])
        except Exception:
            with self.store._db() as db:current=db.execute('SELECT status FROM events WHERE id=?',(event['id'],)).fetchone()[0]
            uncertain=current=='sending'
            self.store.fail(event['id'],'DIRECT_SEND_UNCERTAIN' if uncertain else 'DIRECT_READ_RETRY',uncertain=uncertain)
            if uncertain:
                with self.store._db() as db:db.execute("UPDATE direct_reply_results SET readback='uncertain' WHERE event_id=?",(event['id'],))
            return dict(status='uncertain' if uncertain else 'retry',event_id=event['id'])
    def _process_event(self,event):
        messages=self.transport.snapshot(event['participant_id'])
        latest=max(messages,key=lambda m:m['created_at']) if messages else None
        if not latest or latest['id']!=event['id'] or latest['direction']!='inbound':return self.finish(event,'skipped_superseded')
        reason=self.gate(event)
        if reason:return self.finish(event,'held_'+reason)
        text=event.get('reply_text')
        if not text:
            answer=self.ai([dict(role='assistant' if m['direction']=='outbound' else 'user',content=m['text']) for m in sorted(messages,key=lambda m:m['created_at'])[-20:]])
            text=answer.get('text','')
            import re
            unsafe=(not isinstance(text,str) or not text.strip() or len(text.encode())>1000 or bool(re.search(r'guarantee|\bdiscount\b|\brefund\b|\bbinding\b|\bpromise\b|password|credit card|social security|\bSSN\b',text,re.I)))
            if answer.get('action')!='reply' or unsafe:
                self.store.escalate(event['id'],'Business reply requires owner review')
                return dict(status='escalated',event_id=event['id'])
            if not any(m['direction']=='outbound' for m in messages) and not re.search(r'AI assistant|automated assistant|automated chatbot',text,re.I):
                text="I'm the automated AI assistant. "+text
            if len(text.encode())>1000:return self.finish(event,'failed_reply_length')
            with self.store._db() as db:db.execute('UPDATE events SET reply_text=? WHERE id=?',(text,event['id']))
        messages=self.transport.snapshot(event['participant_id'])
        if not messages or max(messages,key=lambda m:m['created_at'])['id']!=event['id']:return self.finish(event,'skipped_superseded')
        reason=self.gate(event)
        if reason:return self.finish(event,'held_'+reason)
        if not self.store.prepare_send(event['id'],text):return self.finish(event,'held_presend_gate')
        with self.store._db() as db:
            db.execute('INSERT INTO direct_reply_results(event_id,send_count,updated_at) VALUES(?,1,?) ON CONFLICT(event_id) DO UPDATE SET send_count=send_count+1,updated_at=excluded.updated_at',(event['id'],self.store.clock()))
        http,data=self.transport.send(event['participant_id'],text)
        mid=data.get('message_id')
        error=data.get('error') or {}
        with self.store._db() as db:
            db.execute('UPDATE direct_reply_results SET http_status=?,error_code=?,error_subcode=?,updated_at=? WHERE event_id=?',(http,error.get('code'),error.get('error_subcode'),self.store.clock(),event['id']))
        if http==429:
            with self.store._db() as db:
                status='failed' if event['attempts']>=3 else 'retry'
                self.store._event_status(db,event['id'],status)
                db.execute('UPDATE events SET send_claimed_at=NULL,next_attempt=? WHERE id=?',(self.store.clock()+30*event['attempts'],event['id']))
            return dict(status=status,event_id=event['id'],http_status=http)
        if http!=200:
            if http>=500:return self.finish(event,'uncertain')
            if http in (401,403) or error.get('code') in (10,190,200):self.block('direct_meta_send_rejected_'+str(error.get('code')))
            return self.finish(event,'failed_meta_send')
        if not mid or str(data.get('recipient_id'))!=event['participant_id']:
            return self.finish(event,'uncertain')
        with self.store._db() as db:
            db.execute("UPDATE direct_reply_results SET http_status=?,reply_id=?,readback='accepted',updated_at=? WHERE event_id=?",(http,mid,self.store.clock(),event['id']))
            db.execute('UPDATE events SET reply_id=? WHERE id=?',(mid,event['id']))
            db.execute("INSERT OR IGNORE INTO messages VALUES(?,?,'outbound',?,?,'accepted_readback_pending')",(mid,event['conversation_id'],text,self.store.clock()))
        read=self.transport.read_message(mid)
        if read['id']!=mid or read['sender_id']!=ACCOUNT or read['recipient_id']!=event['participant_id'] or read['text']!=text:
            return self.finish(event,'uncertain')
        self.store.complete(event['id'],reply_id=mid,text=text)
        with self.store._db() as db:
            db.execute("UPDATE messages SET status='sent_verified',created_at=? WHERE id=?",(read['created_at'],mid))
            db.execute("UPDATE direct_reply_results SET readback='verified',updated_at=? WHERE event_id=?",(self.store.clock(),event['id']))
        return dict(status='verified',event_id=event['id'],reply_id=mid,http_status=http)

def notify(db_path):
    from direct_runtime import notify as send
    send(db_path)

def __getattr__(name):
    if name in ('Runtime','MetaTransport'):
        import direct_runtime
        return getattr(direct_runtime,name)
    raise AttributeError(name)
