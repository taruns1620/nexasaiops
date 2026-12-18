"""Telegram alone saves per-post approval. Overview alone controls global posting."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import hashlib
import hmac
import json


def keyboard(item,version,code,*,paused=False):
    return [[{'text':'Allow & post','callback_data':f'nxa:A:{item}:{version}:{code}'},
             {'text':'Deny','callback_data':f'nxa:B:{item}:{version}:{code}'}]]


def act(drafts,item,version,code,choice,identity,*,photo_message_id=None,publish=None,channel='telegram'):
    if (channel!='telegram' or str(identity.get('owner_id'))!=OWNER_ID
            or str(identity.get('chat_id'))!=OWNER_ID or identity.get('chat_type')!='private'
            or identity.get('profile')!=PROFILE or identity.get('is_bot') is not False
            or str(identity.get('bot_username','')).lower()!=BOT_USERNAME.lower()
            or choice not in ('A','B') or not isinstance(code,str)):
        raise ValueError('Per-post approval requires the owner private Telegram chat; master controls are Overview only')
    with drafts.store._db() as db:
        row=db.execute('SELECT v.*,a.* FROM content_versions v JOIN content_actions a USING(item_id,version) WHERE item_id=? AND version=?',(item,version)).fetchone()
        if row is None:raise ValueError('Draft missing')
        drafts._latest(db,row)
        receipt=json.loads(row['preview_receipt'] or '{}')
        if (row['status']!='previewed' or row['expires_at']<=drafts.store.clock()
                or not hmac.compare_digest(row['nonce_digest'] or '',hashlib.sha256(code.encode()).hexdigest())
                or receipt.get('verified') is not True or receipt.get('photo_readback_verified') is not True
                or (photo_message_id is not None and receipt.get('photo_message_id')!=photo_message_id)):
            raise ValueError('Stale, used, unverified or expired approval')
    drafts.decide(item,version,code,'approve' if choice=='A' else 'reject',**identity)
    if choice=='B':return dict(status='rejected',text='Denied. This exact version will not publish.',buttons=[])
    with drafts.store._db() as db:paused=bool(db.execute('SELECT posts_paused FROM controls WHERE id=1').fetchone()[0])
    gate=drafts.not_before(item,version)
    if gate is not None and drafts.store.clock()<gate:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        when=datetime.fromtimestamp(gate,ZoneInfo('America/New_York')).strftime('%Y-%m-%d %H:%M %Z')
        return dict(status='approved_scheduled',text=f'Approval saved for this exact image + caption. It will not publish before {when}. At that time it posts once if master posting is active; if paused it waits for Overview Resume.',buttons=[])
    if paused:return dict(status='approved_waiting_for_resume',text='Approval saved for this exact image + caption. Master posting is paused. Resume once in dashboard Overview; this approval will dispatch automatically while valid. No reapproval needed.',buttons=[])
    return dict(status='approved_queued',text='Approval saved. Master posting is active; the approved-publish worker will dispatch this exact version once. Follow its live status and published URL in Posting queue.',buttons=[])
