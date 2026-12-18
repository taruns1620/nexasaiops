"""Signature-gated receipts and owner-approved HISTORY projection; no reply work."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from fastapi import HTTPException

PROVENANCE = 'signed_unverified_quarantine'


def load_config(directory):
    try:
        config = json.loads((Path(directory) / 'webhook-staging.json').read_text())
        if (isinstance(config, dict) and config.get('enabled') is True
                and config.get('receipt_only') is True
                and config.get('owner_attested_app_id') == APP_ID
                and config.get('account_ids') == [ACCOUNT_ID]):
            return config
    except (OSError, ValueError):
        pass
    return None


class Quarantine:
    def __init__(self, db_path, config):
        self.db_path = str(db_path)
        self.config = config
        with self._db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS webhook_quarantine_receipts (
                digest TEXT PRIMARY KEY, payload BLOB NOT NULL, provenance TEXT NOT NULL,
                owner_attested_app_id TEXT NOT NULL, received_at REAL NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS webhook_quarantine_messages (
                message_id TEXT PRIMARY KEY, receipt_digest TEXT NOT NULL,
                account_id TEXT NOT NULL, is_echo INTEGER NOT NULL,
                provenance TEXT NOT NULL, received_at REAL NOT NULL)''')
            from webhook_inbox import initialize
            initialize(db)
        self.recover_history(limit=10)

    def history_enabled(self):
        from webhook_inbox import enabled
        return enabled(self.config)

    def recover_history(self, limit=10):
        """Bounded local projection recovery. No workers, models, or outbound work."""
        if not self.history_enabled():
            return 0
        from webhook_inbox import eligible, project_history
        now = time.time()
        # Only this explicitly approved historical receipt and new signed receipts.
        since = self.config.get('inbox_history_since')
        since = since if type(since) in (int,float) else float('inf')
        digests = self.config.get('inbox_backfill_digests',[])[:20]
        slots = ','.join('?' for _ in digests) or 'NULL'
        with self._db() as db:
            rows = db.execute(f'''SELECT r.* FROM webhook_quarantine_receipts r
                LEFT JOIN webhook_inbox_receipts j ON j.digest=r.digest
                WHERE r.provenance=? AND r.owner_attested_app_id=?
                  AND (r.received_at>=? OR r.digest IN ({slots}))
                  AND (j.digest IS NULL OR (j.status='pending' AND j.next_attempt<=?))
                ORDER BY r.received_at LIMIT ?''',
                (PROVENANCE,self.config['owner_attested_app_id'],since,*digests,now,min(max(int(limit),1),50))).fetchall()
        applied = 0
        for row in rows:
            if not eligible(self.config,row['digest'],row['received_at']):
                continue
            try:
                with self._db() as db:
                    journal = db.execute('SELECT * FROM webhook_inbox_receipts WHERE digest=?',(row['digest'],)).fetchone()
                    if journal and (journal['status']!='pending' or journal['next_attempt']>now):
                        continue
                    raw = bytes(row['payload'])
                    if hashlib.sha256(raw).hexdigest()!=row['digest']:
                        raise ValueError('Receipt digest mismatch')
                    payload = json.loads(raw)
                    self.validate(payload)
                    project_history(db,payload,row['digest'],self.config)
                    db.execute('''INSERT INTO webhook_inbox_receipts VALUES(?,'applied',1,0,NULL,?)
                        ON CONFLICT(digest) DO UPDATE SET status='applied',attempts=attempts+1,
                        next_attempt=0,last_error=NULL,updated_at=excluded.updated_at''',(row['digest'],now))
                    applied += 1
            except (ValueError, TypeError, KeyError, HTTPException, sqlite3.Error):
                # Original signed receipt is already durable. Bound local recovery at 3 attempts.
                with self._db() as db:
                    prior = db.execute('SELECT status,attempts FROM webhook_inbox_receipts WHERE digest=?',(row['digest'],)).fetchone()
                    if prior and prior['status']!='pending':
                        continue
                    attempts = (prior['attempts'] if prior else 0)+1
                    failed = attempts>=3
                    db.execute('''INSERT INTO webhook_inbox_receipts VALUES(?,?,?,?,?,?)
                        ON CONFLICT(digest) DO UPDATE SET status=excluded.status,attempts=excluded.attempts,
                        next_attempt=excluded.next_attempt,last_error=excluded.last_error,updated_at=excluded.updated_at''',
                        (row['digest'],'failed' if failed else 'pending',attempts,0 if failed else now+30*attempts,'projection_failed',now))
                    if failed:
                        db.execute('''INSERT INTO alerts(code,detail,conversation_id,created_at,updated_at)
                            VALUES('webhook_inbox_ingestion_failed','Signed receipt retained; inbox projection stopped after 3 attempts. Owner intervention required.','',?,?)
                            ON CONFLICT(code,conversation_id) DO UPDATE SET updated_at=excluded.updated_at,count=alerts.count+1''',(now,now))
        return applied

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.db_path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def metadata(self, receipt_ready):
        with self._db() as db:
            receipts = db.execute('SELECT count(*), max(received_at) FROM webhook_quarantine_receipts').fetchone()
            messages = db.execute('SELECT count(*), coalesce(sum(is_echo),0) FROM webhook_quarantine_messages').fetchone()
            projection = {r['status']:r['n'] for r in db.execute('SELECT status,count(*) AS n FROM webhook_inbox_receipts GROUP BY status')}
            projected = db.execute('SELECT count(*) FROM webhook_inbox_sources').fetchone()[0]
            from direct_replies import settings
            direct_cfg=settings(db)
            direct=bool(direct_cfg.get('enabled') and not direct_cfg.get('blocked_reason'))
            reply_work=db.execute("SELECT count(*) FROM events WHERE source='meta_direct'").fetchone()[0]
        history = self.history_enabled()
        return dict(name='webhook_quarantine', healthy=bool(history and receipt_ready and not projection.get('pending') and not projection.get('failed')),
                    code=('signed_inbox_history_only' if history else PROVENANCE),
                    inbox_history_enabled=history, ingestion_mode='signed_history_with_direct_replies' if direct else 'signed_history_only' if history else 'receipt_only',
                    inbox_projected_message_count=projected, inbox_pending=projection.get('pending',0), inbox_failed=projection.get('failed',0),
                    owner_confirmed_delivery=history, outbound_work_created=bool(reply_work),
                    receipt_only=not direct, receipt_ready=bool(receipt_ready),
                    receipt_count=receipts[0], message_count=messages[0],
                    incoming_count=messages[0] - messages[1], echo_count=messages[1],
                    updated_at=time.time(), last_receipt_at=receipts[1])

    def validate(self, payload):
        entries = payload.get('entry')
        if not isinstance(entries, list):
            raise HTTPException(400, 'Invalid entries')
        for entry in entries:
            if not isinstance(entry, dict) or entry.get('id') not in self.config['account_ids']:
                raise HTTPException(403, 'Account not allowed')
            items = entry.get('messaging', [])
            if not isinstance(items, list):
                raise HTTPException(400, 'Invalid messaging events')
            for item in items:
                if not isinstance(item, dict):
                    raise HTTPException(400, 'Invalid messaging event')
                message = item.get('message')
                if 'message' in item and (not isinstance(message, dict)
                        or not isinstance(message.get('mid'), str) or not message['mid']
                        or len(message['mid']) > 512
                        or ('is_echo' in message and not isinstance(message['is_echo'], bool))):
                    raise HTTPException(400, 'Invalid message')
                echo = isinstance(message, dict) and message.get('is_echo') is True
                sender, recipient = item.get('sender'), item.get('recipient')
                if not isinstance(sender, dict) or not isinstance(recipient, dict):
                    raise HTTPException(400, 'Invalid participants')
                if (sender.get('id') if echo else recipient.get('id')) != entry['id']:
                    raise HTTPException(403, 'Account recipient mismatch')
                participant = recipient.get('id') if echo else sender.get('id')
                if not isinstance(participant, str) or not participant or participant in self.config['account_ids']:
                    raise HTTPException(400, 'Invalid participant')

    def persist(self, raw, payload):
        self.validate(payload)
        digest = hashlib.sha256(raw).hexdigest()
        now = time.time()
        with self._db() as db:
            db.execute('INSERT OR IGNORE INTO webhook_quarantine_receipts VALUES(?,?,?,?,?)',
                       (digest, bytes(raw), PROVENANCE, self.config['owner_attested_app_id'], now))
            for entry in payload['entry']:
                for item in entry.get('messaging', []):
                    message = item.get('message')
                    if message:
                        db.execute('INSERT OR IGNORE INTO webhook_quarantine_messages VALUES(?,?,?,?,?,?)',
                                   (message['mid'], digest, entry['id'], message.get('is_echo') is True, PROVENANCE, now))
        # Commit receipt evidence first; history recovery must never roll it back.
        self.recover_history(limit=10)
