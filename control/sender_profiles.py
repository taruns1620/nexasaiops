"""Non-AI Instagram Login sender profiles. Cache is isolated by receiving account."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import time

ACCOUNT=ACCOUNT_ID
PROVENANCE='meta_instagram_login_user_profile_v27'
TTL=86400

def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS instagram_sender_profiles (
        business_account TEXT NOT NULL,sender_id TEXT NOT NULL,username TEXT,display_name TEXT,
        status TEXT NOT NULL,provenance TEXT,checked_at REAL,expires_at REAL NOT NULL DEFAULT 0,
        next_attempt REAL NOT NULL DEFAULT 0,attempts INTEGER NOT NULL DEFAULT 0,
        lease_until REAL NOT NULL DEFAULT 0,http_status INTEGER,error_code INTEGER,
        PRIMARY KEY(business_account,sender_id))''')
    db.execute('''CREATE TABLE IF NOT EXISTS instagram_profile_bindings (
        business_account TEXT NOT NULL,conversation_id TEXT NOT NULL,sender_id TEXT NOT NULL,
        scope_provenance TEXT NOT NULL,eligible INTEGER NOT NULL,
        PRIMARY KEY(business_account,conversation_id))''')
    db.execute('''CREATE TABLE IF NOT EXISTS instagram_profile_gates (
        business_account TEXT PRIMARY KEY,blocked_reason TEXT NOT NULL,updated_at REAL NOT NULL)''')

def bind_profile(db,account,cid,sender,scope_provenance,eligible=True):
    initialize(db)
    conversation=db.execute('SELECT participant_id,username FROM conversations WHERE id=?',(cid,)).fetchone()
    if not conversation or conversation['participant_id']!=sender:raise ValueError('Profile scope/participant mismatch')
    db.execute('''INSERT INTO instagram_profile_bindings VALUES(?,?,?,?,?)
        ON CONFLICT(business_account,conversation_id) DO UPDATE SET
        eligible=MAX(eligible,excluded.eligible),scope_provenance=CASE WHEN excluded.eligible=1 THEN excluded.scope_provenance ELSE scope_provenance END
        WHERE sender_id=excluded.sender_id''',(account,cid,sender,scope_provenance,int(eligible)))
    db.execute('''INSERT OR IGNORE INTO instagram_sender_profiles
        (business_account,sender_id,username,status,provenance) VALUES(?,?,?,?,?)''',
        (account,sender,conversation['username'],'pending' if eligible else 'namespace_unverified','existing_history' if conversation['username'] else None))
    if eligible:
        db.execute("UPDATE instagram_sender_profiles SET status='pending',next_attempt=0 WHERE business_account=? AND sender_id=? AND status='namespace_unverified'",(account,sender))

def enrich(db,item,account=ACCOUNT):
    item['display_name']=None
    item['profile']=dict(status='existing_history' if item.get('username') else 'not_requested',provenance='existing_history' if item.get('username') else None,checked_at=None)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='instagram_profile_bindings'").fetchone():return item
    row=db.execute('''SELECT p.* FROM instagram_profile_bindings b JOIN instagram_sender_profiles p
        ON p.business_account=b.business_account AND p.sender_id=b.sender_id
        WHERE b.business_account=? AND b.conversation_id=? AND b.sender_id=?''',
        (account,item['id'],item['participant_id'])).fetchone()
    if row:
        item['username']=row['username'] or item.get('username')
        item['display_name']=row['display_name']
        item['profile']={key:row[key] for key in ('status','provenance','checked_at','expires_at','http_status','error_code','attempts')}
    gate=db.execute('SELECT blocked_reason FROM instagram_profile_gates WHERE business_account=?',(account,)).fetchone()
    if gate:item['profile'].update(status='auth_blocked',blocked_reason=gate['blocked_reason'])
    return item

class ProfileAccessBlocked(Exception):
    pass

class ProfileCache:
    def __init__(self,store,account,fetch,clock=time.time):
        self.store,self.account,self.fetch,self.clock=store,account,fetch,clock
        with store._db() as db:initialize(db)
    def bind(self,cid,sender,scope_provenance,eligible=True):
        with self.store._db() as db:bind_profile(db,self.account,cid,sender,scope_provenance,eligible)
    def view(self,cid):
        with self.store._db() as db:
            row=db.execute('SELECT * FROM conversations WHERE id=?',(cid,)).fetchone()
            return enrich(db,dict(row),self.account)
    DUE="""business_account=? AND status IN ('pending','verified','denied','unavailable','transient','fetching')
        AND next_attempt<=? AND lease_until<=?
        AND EXISTS(SELECT 1 FROM instagram_profile_bindings b WHERE b.business_account=p.business_account AND b.sender_id=p.sender_id AND b.eligible=1)"""
    def has_due(self):
        with self.store._db() as db:
            if db.execute('SELECT 1 FROM instagram_profile_gates WHERE business_account=?',(self.account,)).fetchone():return False
            return db.execute('SELECT 1 FROM instagram_sender_profiles p WHERE '+self.DUE+' LIMIT 1',
                (self.account,self.clock(),self.clock())).fetchone() is not None
    def refresh_due(self,limit=1):
        results=[]
        for _ in range(min(max(int(limit),0),3)):
            now=self.clock()
            with self.store._db() as db:
                if db.execute('SELECT 1 FROM instagram_profile_gates WHERE business_account=?',(self.account,)).fetchone():break
                db.execute("UPDATE instagram_sender_profiles SET status='exhausted',lease_until=0 WHERE business_account=? AND status='fetching' AND lease_until<=? AND attempts>=3",(self.account,now))
                row=db.execute('SELECT * FROM instagram_sender_profiles p WHERE '+self.DUE+' ORDER BY checked_at IS NOT NULL,checked_at,sender_id LIMIT 1',(self.account,now,now)).fetchone()
                if not row:break
                sender=row['sender_id']
                attempts=1 if row['status'] in ('verified','denied','unavailable') else row['attempts']+1
                db.execute("UPDATE instagram_sender_profiles SET status='fetching',lease_until=?,attempts=? WHERE business_account=? AND sender_id=?",(now+45,attempts,self.account,sender))
            local_block=False
            try:
                http,data=self.fetch(sender)
            except ProfileAccessBlocked:
                http,data=None,{};local_block=True
            except Exception:
                http,data=None,{}
            code=(data.get('error') or {}).get('code') if isinstance(data,dict) else None
            username=name=None
            auth_blocked=local_block or http==401 or code==190
            if auth_blocked:
                status='auth_blocked';expires=0
            elif http==200:
                username=data.get('username') if isinstance(data,dict) else None
                name=data.get('name') if isinstance(data,dict) else None
                valid=(isinstance(data,dict) and str(data.get('id',sender))==sender
                    and (username is None or (isinstance(username,str) and len(username)<=150))
                    and (name is None or (isinstance(name,str) and len(name)<=250)))
                if not valid or not (username or name):
                    username=name=None;status='unavailable'
                else:
                    username=username or None;name=name or None;status='verified'
                expires=now+TTL
            elif http is None or http==429 or http>=500 or code in (1,2,4,17,32,613):
                status='exhausted' if attempts>=3 else 'transient';expires=0
            else:
                status='denied';expires=now+7*TTL
            next_attempt=now+(60 if attempts==1 else 300) if status=='transient' else expires
            with self.store._db() as db:
                db.execute("""UPDATE instagram_sender_profiles SET username=COALESCE(?,username),display_name=COALESCE(?,display_name),
                    status=?,provenance=CASE WHEN ?='verified' THEN ? ELSE provenance END,
                    checked_at=?,expires_at=?,next_attempt=?,lease_until=0,http_status=?,error_code=?
                    WHERE business_account=? AND sender_id=?""",
                    (username,name,status,status,PROVENANCE,now,expires,next_attempt,http,code,self.account,sender))
                if auth_blocked:
                    db.execute('INSERT INTO instagram_profile_gates VALUES(?,?,?) ON CONFLICT(business_account) DO UPDATE SET blocked_reason=excluded.blocked_reason,updated_at=excluded.updated_at',
                        (self.account,'credential_changed_or_unverified' if local_block else 'meta_token_authorization_failed',now))
            results.append(dict(sender_id=sender,status=status))
        return results

def official_fetch(directory,account,sender,client=None):
    """Only the account-verified Instagram Login token; fixed host, no URL token."""
    import hashlib,json,re
    from pathlib import Path
    import httpx
    from integration_setup import read_config
    cfg=read_config(directory)
    try:proof=json.loads((Path(directory)/'profile-authorization.json').read_text())
    except (OSError,ValueError):raise ProfileAccessBlocked() from None
    token=cfg.get('INSTAGRAM_ACCESS_TOKEN') or ''
    if (cfg.get('INSTAGRAM_ACCOUNT_ID')!=account or cfg.get('INSTAGRAM_LOGIN_FLOW')!='instagram'
        or proof.get('account_id')!=account or not token
        or proof.get('token_sha256')!=hashlib.sha256(token.encode()).hexdigest()):
        raise ProfileAccessBlocked()
    if not isinstance(sender,str) or not re.fullmatch(r'[0-9]{1,32}',sender):raise ValueError('Invalid scoped sender ID')
    request=client.get if client is not None else httpx.get
    response=request(f'https://graph.instagram.com/{GRAPH_VERSION}/'+sender,
        params={'fields':'name,username'},headers={'Authorization':'Bearer '+token},timeout=8,follow_redirects=False)
    return response.status_code,response.json()
