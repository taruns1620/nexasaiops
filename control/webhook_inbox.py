"""Project trusted signed receipts into inbox HISTORY, never reply queue work."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import math
import time

SOURCE='meta_webhook_history_only'

def enabled(config):
    return config.get('inbox_history_enabled') is True and config.get('owner_confirmation') is True

def eligible(config,digest,received_at):
    since=config.get('inbox_history_since')
    return digest in config.get('inbox_backfill_digests',[]) or (type(since) in (int,float) and math.isfinite(since) and received_at>=since)

def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS webhook_inbox_receipts (
        digest TEXT PRIMARY KEY, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt REAL NOT NULL DEFAULT 0, last_error TEXT, updated_at REAL NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS webhook_inbox_sources (
        message_id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, account_id TEXT NOT NULL,
        sender_id TEXT NOT NULL, recipient_id TEXT NOT NULL, receipt_digest TEXT NOT NULL,
        created_at REAL NOT NULL, provenance TEXT NOT NULL)''')

def project_history(db,payload,digest,config):
    if payload.get('object')!='instagram' or not isinstance(payload.get('entry'),list):
        raise ValueError('Invalid history envelope')
    initialize(db)
    inserted=0
    for entry in payload['entry']:
        account=entry.get('id')
        if account not in config['account_ids']:raise ValueError('Unrelated history account')
        for item in entry.get('messaging',[]):
            msg=item.get('message')
            if msg is None:continue
            echo=msg.get('is_echo') is True
            sender=item.get('sender',{}).get('id');recipient=item.get('recipient',{}).get('id')
            if (sender if echo else recipient)!=account:raise ValueError('History recipient mismatch')
            if echo:continue
            if not isinstance(sender,str) or not sender or sender in config['account_ids']:raise ValueError('Invalid history participant')
            text=msg.get('text')
            non_text=text is None
            if non_text:text='' # retain the real message ID; do not invent attachment text
            if not isinstance(text,str) or len(text)>20000:raise ValueError('Invalid history text')
            mid=msg.get('mid');stamp=item.get('timestamp')
            if not isinstance(mid,str) or not mid or len(mid)>512:raise ValueError('Invalid history message ID')
            if type(stamp) not in (int,float):raise ValueError('Missing history timestamp')
            created=stamp/1000
            if not math.isfinite(created) or created<0 or created>time.time()+300:raise ValueError('Invalid history timestamp')
            prior=db.execute('SELECT * FROM webhook_inbox_sources WHERE message_id=?',(mid,)).fetchone()
            existing=db.execute('SELECT m.*,c.participant_id FROM messages m JOIN conversations c ON c.id=m.conversation_id WHERE m.id=?',(mid,)).fetchone()
            if existing:
                if existing['participant_id']!=sender or existing['direction']!='inbound' or existing['text']!=text or (prior and prior['created_at']!=created):
                    raise ValueError('Shared message identity conflict')
                cid=existing['conversation_id']
                # Composio history can have second precision. Preserve Meta's actual event time.
                if prior is None:db.execute('UPDATE messages SET created_at=? WHERE id=?',(created,mid))
                db.execute('UPDATE conversations SET updated_at=MAX(updated_at,?) WHERE id=?',(created,cid))
            else:
                canonical=db.execute("SELECT id FROM conversations WHERE participant_id=? AND id NOT LIKE 'unresolved:%' AND id NOT LIKE 'instagram:%'",(sender,)).fetchall()
                if len(canonical)>1:raise ValueError('Ambiguous conversation identity')
                cid=canonical[0]['id'] if canonical else 'instagram:'+account+':'+sender
                identity=db.execute('SELECT participant_id FROM conversations WHERE id=?',(cid,)).fetchone()
                if identity and identity['participant_id']!=sender:raise ValueError('Conversation identity conflict')
                db.execute('INSERT INTO conversations(id,participant_id,username,updated_at) VALUES(?,?,NULL,?) ON CONFLICT(id) DO UPDATE SET updated_at=MAX(conversations.updated_at,excluded.updated_at)',(cid,sender,created))
                status='received_non_text_webhook_history' if non_text else 'received_webhook_history'
                inserted+=db.execute('INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?,?)',(mid,cid,'inbound',text,created,status)).rowcount
            if prior and (prior['account_id']!=account or prior['sender_id']!=sender or prior['recipient_id']!=recipient or prior['conversation_id']!=cid):
                raise ValueError('History provenance identity conflict')
            db.execute('INSERT OR IGNORE INTO webhook_inbox_sources VALUES(?,?,?,?,?,?,?,?)',(mid,cid,account,sender,recipient,digest,created,SOURCE))
            from sender_profiles import bind_profile
            bind_profile(db,account,cid,sender,'verified_signed_webhook')
            from direct_replies import queue_verified
            queue_verified(db,mid,time.time())
    return inserted
