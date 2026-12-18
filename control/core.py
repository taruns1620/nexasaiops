"""Durable shared control state. Importing this module never opens a database."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import hashlib
import hmac
import secrets
import json
import os
import math
from datetime import datetime
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

DEFAULT_DB = str(DATA_DIR / "control.sqlite3")
OWNER_ID = OWNER_ID


class AuthError(ValueError):
    pass


class RateLimitError(AuthError):
    pass


class Store:
    CODE_TTL = 300
    TOKEN_TTL = 3600
    CLAIM_TTL = 600
    MAX_AGE = 86400
    def __init__(self, db_path=DEFAULT_DB, clock=None):
        self.db_path = str(db_path)
        self.clock = clock or time.time
        parent = Path(self.db_path).parent
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(parent, 0o700)
        fd = os.open(self.db_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        os.close(fd)
        os.chmod(self.db_path, 0o600)
        with self._db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS conversations (id TEXT PRIMARY KEY, participant_id TEXT NOT NULL, username TEXT, takeover INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, participant_id TEXT NOT NULL, username TEXT, text TEXT NOT NULL, created_at REAL NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0, claimed_at REAL, reply_id TEXT, reply_text TEXT, send_claimed_at REAL);
                CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, direction TEXT NOT NULL, text TEXT NOT NULL, created_at REAL NOT NULL, status TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS events_pending ON events(status, created_at);
                CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation_id,created_at);
                CREATE TABLE IF NOT EXISTS usage (id INTEGER PRIMARY KEY CHECK(id=1), ai_calls INTEGER NOT NULL, input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL);
                INSERT OR IGNORE INTO usage VALUES(1,0,0,0);
                CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY, code TEXT NOT NULL, detail TEXT NOT NULL, conversation_id TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL, count INTEGER NOT NULL DEFAULT 1, UNIQUE(code,conversation_id));
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS integrations (name TEXT PRIMARY KEY, data TEXT NOT NULL, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS codes (digest TEXT PRIMARY KEY, expires_at REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS sessions (digest TEXT PRIMARY KEY, expires_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS login_attempts (created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS controls (id INTEGER PRIMARY KEY CHECK(id=1), dm_paused INTEGER NOT NULL, posts_paused INTEGER NOT NULL);
                INSERT OR IGNORE INTO controls VALUES(1,1,1);
                CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, action TEXT NOT NULL, conversation_id TEXT, actor TEXT NOT NULL, created_at REAL NOT NULL);
            ''')

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _digest(value):
        return hashlib.sha256(value.encode('utf-8')).hexdigest()

    def issue_code(self, owner_id):
        if not hmac.compare_digest(str(owner_id), OWNER_ID):
            raise AuthError('Owner required')
        code = secrets.token_urlsafe(18)
        with self._db() as db:
            db.execute('DELETE FROM codes')
            db.execute('INSERT INTO codes(digest,expires_at) VALUES(?,?)',
                       (self._digest(code), self.clock() + self.CODE_TTL))
        return code

    def exchange_code(self, code):
        now = self.clock()
        digest = self._digest(code) if isinstance(code, str) else self._digest('')
        token = None
        with self._db() as db:
            db.execute('DELETE FROM login_attempts WHERE created_at<=?', (now - 300,))
            if db.execute('SELECT count(*) FROM login_attempts').fetchone()[0] >= 5:
                raise RateLimitError('Too many login attempts')
            rows = db.execute('SELECT * FROM codes WHERE expires_at>? AND used=0', (now,)).fetchall()
            valid = next((r for r in rows if hmac.compare_digest(r['digest'], digest)), None)
            if valid is None:
                db.execute('INSERT INTO login_attempts VALUES(?)', (now,))
            else:
                db.execute('UPDATE codes SET used=1 WHERE digest=?', (digest,))
                token = secrets.token_urlsafe(32)
                db.execute('INSERT INTO sessions VALUES(?,?)', (self._digest(token), now + self.TOKEN_TTL))
        if token is None:
            raise AuthError('Invalid or expired code')
        return token

    def verify_token(self, token):
        if not isinstance(token, str) or not token or len(token) > 512:
            return False
        digest = self._digest(token)
        with self._db() as db:
            row = db.execute('SELECT digest FROM sessions WHERE digest=? AND expires_at>?',
                             (digest, self.clock())).fetchone()
            return hmac.compare_digest(row['digest'] if row else '0' * 64, digest) and row is not None

    def revoke_token(self, token):
        with self._db() as db:
            db.execute('DELETE FROM sessions WHERE digest=?', (self._digest(token),))

    @staticmethod
    def _timestamp(value):
        try:
            result = float(value) if not isinstance(value, str) else datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError('Invalid timestamp') from exc
        if not math.isfinite(result) or result < 0:
            raise ValueError('Invalid timestamp')
        return result

    def ingest(self, event):
        for key in ('id', 'conversation_id', 'participant_id', 'source'):
            if not isinstance(event.get(key), str) or not event[key] or len(event[key]) > 512:
                raise ValueError('Missing or invalid event identifier/source')
        if not isinstance(event.get('text'), str) or len(event['text']) > 20000:
            raise ValueError('Invalid event text')
        created = self._timestamp(event.get('created_at'))
        if created > self.clock() + 300:
            raise ValueError('Future event timestamp')
        echo = event.get('is_echo') is True
        status = 'echo' if echo else ('awaiting_resolution' if event.get('awaiting_resolution') is True else 'pending')
        username = event.get('username')
        if username is not None and (not isinstance(username, str) or len(username) > 512):
            raise ValueError('Invalid username')
        with self._db() as db:
            self._check_identity(db, event['conversation_id'], event['participant_id'])
            previous = db.execute('SELECT * FROM events WHERE id=?', (event['id'],)).fetchone()
            if previous and previous['participant_id'] != event['participant_id']:
                raise ValueError('Event participant mismatch')
            rebind = bool(previous and not echo and status == 'pending' and event['source'] != 'meta_webhook'
                          and previous['source'] == 'meta_webhook' and previous['status'] in ('awaiting_resolution', 'pending', 'retry')
                          and previous['conversation_id'] != event['conversation_id'])
            inherited_takeover = 0
            if rebind:
                old = db.execute('SELECT takeover FROM conversations WHERE id=?', (previous['conversation_id'],)).fetchone()
                inherited_takeover = old['takeover'] if old else 0
                old_conversation = previous['conversation_id']
                db.execute('UPDATE events SET conversation_id=?,username=?,source=?,status=?,next_attempt=0 WHERE id=?',
                           (event['conversation_id'], username, event['source'], 'pending', event['id']))
                db.execute('UPDATE messages SET conversation_id=?,status=? WHERE id=?', (event['conversation_id'], 'pending', event['id']))
                db.execute('DELETE FROM conversations WHERE id=? AND NOT EXISTS(SELECT 1 FROM messages WHERE conversation_id=?)', (old_conversation, old_conversation))
            inserted = db.execute('INSERT OR IGNORE INTO events(id,conversation_id,participant_id,username,text,created_at,source,status) VALUES(?,?,?,?,?,?,?,?)',
                                 (event['id'], event['conversation_id'], event['participant_id'], username, event['text'], created, event['source'], status)).rowcount
            if (not inserted and not rebind) or echo:
                return False
            db.execute('INSERT INTO conversations(id,participant_id,username,updated_at) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET username=COALESCE(excluded.username,conversations.username), updated_at=MAX(conversations.updated_at,excluded.updated_at)',
                       (event['conversation_id'], event['participant_id'], username, created))
            if inherited_takeover:
                db.execute('UPDATE conversations SET takeover=1 WHERE id=?', (event['conversation_id'],))
            existing = db.execute('SELECT conversation_id,direction FROM messages WHERE id=?', (event['id'],)).fetchone()
            if existing and (existing['conversation_id'] != event['conversation_id'] or existing['direction'] != 'inbound'):
                raise ValueError('Message identity mismatch')
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status',
                       (event['id'], event['conversation_id'], 'inbound', event['text'], created, status))
        return True

    def resolve_conversation(self, participant_id):
        with self._db() as db:
            rows = db.execute("SELECT id FROM conversations WHERE participant_id=? AND id NOT LIKE 'unresolved:%'", (participant_id,)).fetchall()
            return rows[0]['id'] if len(rows) == 1 else None

    @staticmethod
    def _check_identity(db, conversation_id, participant_id):
        existing = db.execute('SELECT participant_id FROM conversations WHERE id=?', (conversation_id,)).fetchone()
        if existing and existing['participant_id'] != participant_id:
            raise ValueError('Conversation participant mismatch')

    def record_history(self, conversation_id, participant_id, username, messages):
        if not conversation_id or not participant_id or not isinstance(messages, list):
            raise ValueError('Invalid history')
        prepared = []
        for message in messages:
            if not isinstance(message.get('id'), str) or not message['id'] or message.get('direction') not in ('inbound', 'outbound') or not isinstance(message.get('text'), str):
                raise ValueError('Invalid history message')
            created = self._timestamp(message.get('created_at'))
            prepared.append((message['id'], conversation_id, message['direction'], message['text'], created, message.get('status', 'received')))
        updated = max((r[4] for r in prepared), default=self.clock())
        with self._db() as db:
            self._check_identity(db, conversation_id, participant_id)
            db.execute('INSERT INTO conversations(id,participant_id,username,updated_at) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET username=COALESCE(excluded.username,conversations.username),updated_at=MAX(conversations.updated_at,excluded.updated_at)', (conversation_id, participant_id, username, updated))
            db.executemany('INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?,?)', prepared)

    @staticmethod
    def _history(db, conversation_id):
        return [dict(r) for r in db.execute('SELECT id,direction,text,created_at,status FROM messages WHERE conversation_id=? ORDER BY created_at,rowid', (conversation_id,))]

    def history(self, conversation_id):
        with self._db() as db:
            return self._history(db, conversation_id)

    @staticmethod
    def _event_status(db, event_id, status):
        db.execute('UPDATE events SET status=? WHERE id=?', (status, event_id))
        db.execute('UPDATE messages SET status=? WHERE id=?', (status, event_id))

    def claim(self, source=None):
        with self._db() as db:
            for expired in db.execute("SELECT id,conversation_id FROM events WHERE status IN ('claimed','sending') AND claimed_at<=?", (self.clock() - self.CLAIM_TTL,)).fetchall():
                self._event_status(db, expired['id'], 'uncertain')
                self._alert(db, 'abandoned_claim', 'Worker claim expired; reconcile before any further reply', expired['conversation_id'])
            for stale in db.execute("SELECT id FROM events WHERE status IN ('pending','retry') AND created_at<=?", (self.clock() - self.MAX_AGE,)).fetchall():
                self._event_status(db, stale['id'], 'expired')
            if db.execute('SELECT dm_paused FROM controls WHERE id=1').fetchone()[0]:
                return None
            event = db.execute("""SELECT e.* FROM events e JOIN conversations c ON c.id=e.conversation_id
                WHERE e.status IN ('pending','retry') AND e.next_attempt<=? AND c.takeover=0
                AND (? IS NULL OR e.source=?)
                AND NOT EXISTS (SELECT 1 FROM events prior WHERE prior.conversation_id=e.conversation_id
                    AND prior.id<>e.id AND (prior.status IN ('claimed','sending','uncertain')
                    OR (prior.status IN ('pending','retry') AND (prior.created_at<e.created_at OR
                       (prior.created_at=e.created_at AND prior.rowid<e.rowid)))))
                ORDER BY e.created_at,e.rowid LIMIT 1""", (self.clock(), source, source)).fetchone()
            if event is None:
                return None
            self._event_status(db, event['id'], 'claimed')
            db.execute('UPDATE events SET attempts=attempts+1,claimed_at=? WHERE id=?', (self.clock(), event['id']))
            return dict(db.execute('SELECT * FROM events WHERE id=?', (event['id'],)).fetchone())

    def prepare_send(self, event_id, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 20000:
            raise ValueError('Invalid reply text')
        with self._db() as db:
            event = db.execute('SELECT e.*,c.takeover FROM events e JOIN conversations c ON c.id=e.conversation_id WHERE e.id=?', (event_id,)).fetchone()
            if event is None or event['status'] != 'claimed':
                return False
            if event['created_at'] <= self.clock() - self.MAX_AGE:
                self._event_status(db, event_id, 'expired')
                return False
            if event['claimed_at'] <= self.clock() - self.CLAIM_TTL:
                self._event_status(db, event_id, 'uncertain')
                self._alert(db, 'abandoned_claim', 'Expired processing claim; review required', event['conversation_id'])
                return False
            if event['takeover'] or db.execute('SELECT dm_paused FROM controls WHERE id=1').fetchone()[0]:
                return False
            self._event_status(db, event_id, 'sending')
            db.execute('UPDATE events SET reply_text=?,send_claimed_at=?,claimed_at=? WHERE id=?', (text, self.clock(), self.clock(), event_id))
            return True

    def uncertain_events(self):
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM events WHERE status='uncertain' OR (status IN ('claimed','sending') AND claimed_at<=?) ORDER BY created_at,id", (self.clock() - self.CLAIM_TTL,))]

    def complete(self, event_id, reply_id=None, text='', usage=None, status='sent'):
        usage = usage or {}
        counts = [usage.get(k, 0) for k in ('ai_calls', 'input_tokens', 'output_tokens')]
        if any(type(v) is not int or v < 0 for v in counts):
            raise ValueError('Invalid usage counters')
        with self._db() as db:
            event = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if event is None:
                raise ValueError('Unknown event')
            if event['status'] == 'sent':
                return
            if status != 'sent' or event['status'] not in ('claimed', 'sending', 'uncertain'):
                raise ValueError('Event cannot be completed')
            self._event_status(db, event_id, 'sent')
            db.execute('UPDATE events SET reply_id=? WHERE id=?', (reply_id, event_id))
            if reply_id:
                existing = db.execute('SELECT conversation_id,direction FROM messages WHERE id=?', (reply_id,)).fetchone()
                if existing and (existing['conversation_id'] != event['conversation_id'] or existing['direction'] != 'outbound'):
                    raise ValueError('Reply identity mismatch')
                db.execute('INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?,?)', (reply_id, event['conversation_id'], 'outbound', text, self.clock(), 'sent'))
                db.execute('UPDATE conversations SET updated_at=? WHERE id=?', (self.clock(), event['conversation_id']))
            db.execute('UPDATE usage SET ai_calls=ai_calls+?,input_tokens=input_tokens+?,output_tokens=output_tokens+? WHERE id=1', counts)

    def _alert(self, db, code, detail, conversation_id=None):
        now = self.clock()
        db.execute("""INSERT INTO alerts(code,detail,conversation_id,created_at,updated_at) VALUES(?,?,?,?,?)
            ON CONFLICT(code,conversation_id) DO UPDATE SET detail=excluded.detail,updated_at=excluded.updated_at,count=alerts.count+1""",
            (str(code), str(detail), conversation_id or '', now, now))

    def add_alert(self, code, detail, conversation_id=None):
        with self._db() as db:
            self._alert(db, code, detail, conversation_id)

    def fail(self, event_id, code, uncertain=False):
        with self._db() as db:
            event = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if event is None:
                raise ValueError('Unknown event')
            if event['status'] not in ('claimed', 'sending'):
                raise ValueError('Event is not claimed')
            uncertain = uncertain or event['status'] == 'sending'
            status = 'uncertain' if uncertain else ('failed' if event['attempts'] >= 3 else 'retry')
            self._event_status(db, event_id, status)
            db.execute('UPDATE events SET next_attempt=? WHERE id=?', (self.clock() + 15 * 2 ** (event['attempts'] - 1), event_id))
            self._alert(db, code, 'Event processing failed; reconciliation required' if uncertain else 'Event processing failed', event['conversation_id'])

    def record_usage(self, ai_calls=0, input_tokens=0, output_tokens=0):
        counts = [ai_calls, input_tokens, output_tokens]
        if any(type(v) is not int or v < 0 for v in counts):
            raise ValueError('Invalid usage counters')
        with self._db() as db:
            db.execute('UPDATE usage SET ai_calls=ai_calls+?,input_tokens=input_tokens+?,output_tokens=output_tokens+? WHERE id=1', counts)

    def escalate(self, event_id, summary):
        with self._db() as db:
            event = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if event is None or event['status'] not in ('claimed', 'escalated'):
                raise ValueError('Event cannot be escalated')
            self._event_status(db, event_id, 'escalated')
            db.execute('UPDATE conversations SET takeover=1 WHERE id=?', (event['conversation_id'],))
            self._alert(db, 'human_escalation', summary, event['conversation_id'])

    @staticmethod
    def _safe_json(data):
        def check(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if any(word in str(key).lower() for word in ('token', 'secret', 'password', 'authorization')):
                        raise ValueError('Secret-bearing metadata is forbidden')
                    check(item)
            elif isinstance(value, list):
                for item in value:
                    check(item)
            elif isinstance(value, str) and any(word in value.lower() for word in ('access_token=', 'bearer ')):
                raise ValueError('Secret-bearing metadata is forbidden')
        check(data)
        return json.dumps(data, allow_nan=False)

    def set_queue(self, rows):
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError('Queue must be a list of objects')
        value = self._safe_json(rows)
        with self._db() as db:
            db.execute("INSERT INTO metadata VALUES('queue',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (value,))

    def update_integration(self, name, data):
        if not isinstance(name, str) or not name or not isinstance(data, dict):
            raise ValueError('Invalid integration')
        value = self._safe_json(data)
        with self._db() as db:
            db.execute('INSERT INTO integrations VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET data=excluded.data,updated_at=excluded.updated_at', (name, value, self.clock()))

    def status(self):
        with self._db() as db:
            row = db.execute('SELECT * FROM controls WHERE id=1').fetchone()
            conversations = []
            for c in db.execute('SELECT * FROM conversations ORDER BY updated_at DESC,id'):
                item = dict(c)
                item['takeover'] = bool(item['takeover'])
                item['messages'] = self._history(db, item['id'])
                from sender_profiles import enrich
                enrich(db,item)
                conversations.append(item)
            last = db.execute("SELECT id,conversation_id,direction,text,created_at,status FROM messages WHERE direction='inbound' ORDER BY created_at DESC,rowid DESC LIMIT 1").fetchone()
            reply = db.execute("SELECT id,conversation_id,direction,text,created_at,status FROM messages WHERE direction='outbound' ORDER BY created_at DESC,rowid DESC LIMIT 1").fetchone()
            alerts = [dict(r) for r in db.execute('SELECT * FROM alerts ORDER BY updated_at DESC,id DESC')]
            for alert in alerts:
                alert['conversation_id'] = alert['conversation_id'] or None
            queue = db.execute("SELECT value FROM metadata WHERE key='queue'").fetchone()
            integrations = [dict(json.loads(r['data']), name=r['name'], updated_at=r['updated_at']) for r in db.execute('SELECT * FROM integrations ORDER BY name')]
            usage = dict(db.execute('SELECT ai_calls,input_tokens,output_tokens FROM usage WHERE id=1').fetchone())
            usage['cost'] = None
            return dict(controls=dict(dm_paused=bool(row['dm_paused']), posts_paused=bool(row['posts_paused'])),
                        conversations=conversations, leads=[], queue=json.loads(queue['value']) if queue else [], alerts=alerts, integrations=integrations,
                        usage=usage,
                        last_dm=dict(last) if last else None, last_reply=dict(reply) if reply else None, last_error=alerts[0] if alerts else None)

    def control(self, action, conversation_id=None, actor='owner'):
        actions = {'pause_dms': ('dm_paused', 1), 'resume_dms': ('dm_paused', 0),
                   'pause_posts': ('posts_paused', 1), 'resume_posts': ('posts_paused', 0)}
        if action not in actions and action not in ('takeover', 'release'):
            raise ValueError('Unsupported control action')
        if action in ('takeover', 'release') and not conversation_id:
            raise ValueError('Conversation required')
        with self._db() as db:
            if action=='resume_dms':
                direct=db.execute("SELECT value FROM metadata WHERE key='direct_reply_settings'").fetchone()
                if direct:
                    cfg=json.loads(direct[0])
                    if not cfg.get('enabled') or cfg.get('blocked_reason'):raise ValueError('Direct reply worker is blocked; resolve its reported blocker first')
            if action in actions:
                field, value = actions[action]
                db.execute(f'UPDATE controls SET {field}=? WHERE id=1', (value,))
            elif not db.execute('UPDATE conversations SET takeover=? WHERE id=?', (int(action == 'takeover'), conversation_id)).rowcount:
                raise ValueError('Unknown conversation')
            if action == 'takeover':
                self._alert(db, 'human_takeover', 'Conversation taken over by operator', conversation_id)
            db.execute('INSERT INTO audit(action,conversation_id,actor,created_at) VALUES(?,?,?,?)',
                       (action, conversation_id, str(actor), self.clock()))
        from direct_replies import notify
        notify(self.db_path)
        return self.status()
