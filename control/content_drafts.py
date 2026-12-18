"""Immutable private content drafts; entirely separate from the held legacy queue."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import hashlib
import json
import secrets
import hmac

ACCOUNT = ACCOUNT_ID


def digest(image):
    return hashlib.sha256(image).hexdigest()


def binding(image_digest, caption, account):
    return digest(json.dumps([image_digest, caption, account], ensure_ascii=False, separators=(',', ':')).encode())


class Drafts:
    def __init__(self, store):
        self.store = store
        with store._db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS content_versions (
                item_id TEXT NOT NULL, version INTEGER NOT NULL, image BLOB NOT NULL,
                image_digest TEXT NOT NULL, caption TEXT NOT NULL, account_id TEXT NOT NULL,
                binding TEXT NOT NULL, created_at REAL NOT NULL,
                PRIMARY KEY(item_id,version))''')
            db.execute("CREATE TRIGGER IF NOT EXISTS content_versions_no_update BEFORE UPDATE ON content_versions BEGIN SELECT RAISE(ABORT,'Immutable draft: create a new version'); END")
            db.execute("CREATE TRIGGER IF NOT EXISTS content_versions_no_delete BEFORE DELETE ON content_versions BEGIN SELECT RAISE(ABORT,'Immutable draft evidence'); END")
            db.execute('''CREATE TABLE IF NOT EXISTS content_source_artifacts (
                digest TEXT PRIMARY KEY, image BLOB NOT NULL, created_at REAL NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS content_derivations (
                item_id TEXT NOT NULL, version INTEGER NOT NULL, source_digest TEXT NOT NULL,
                image_digest TEXT NOT NULL, normalization TEXT NOT NULL, PRIMARY KEY(item_id,version))''')
            for table in ('content_source_artifacts','content_derivations'):
                for operation in ('UPDATE','DELETE'):
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{operation.lower()} BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable source evidence'); END")
            db.execute('''CREATE TABLE IF NOT EXISTS content_publish_jobs (
                item_id TEXT,version INTEGER,binding TEXT NOT NULL,status TEXT NOT NULL,
                created_at REAL NOT NULL,started_at REAL,error TEXT,PRIMARY KEY(item_id,version))''')
            db.execute('CREATE TABLE IF NOT EXISTS content_publish_claims (binding TEXT PRIMARY KEY, item_id TEXT NOT NULL, version INTEGER NOT NULL)')
            db.execute('''CREATE TABLE IF NOT EXISTS content_daily_runs (
                run_id TEXT PRIMARY KEY, not_before REAL NOT NULL, created_at REAL NOT NULL, item_id TEXT, version INTEGER)''')
            db.execute('''CREATE TABLE IF NOT EXISTS content_schedule (
                item_id TEXT NOT NULL, version INTEGER NOT NULL, run_id TEXT NOT NULL UNIQUE,
                not_before REAL NOT NULL, created_at REAL NOT NULL, PRIMARY KEY(item_id,version))''')
            for operation in ('UPDATE','DELETE'):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS content_schedule_no_{operation.lower()} BEFORE {operation} ON content_schedule BEGIN SELECT RAISE(ABORT,'Immutable schedule evidence'); END")
            db.execute('''CREATE TABLE IF NOT EXISTS content_actions (
                item_id TEXT NOT NULL, version INTEGER NOT NULL, status TEXT NOT NULL,
                nonce_digest TEXT, expires_at REAL, preview_receipt TEXT,
                approved_binding TEXT, approved_at REAL, container_id TEXT, media_id TEXT,
                result TEXT, PRIMARY KEY(item_id,version))''')

    def claim_run(self, run_id, not_before):
        """Durable duplicate-run guard: a run id can be claimed exactly once, before any generation."""
        import sqlite3
        if not isinstance(run_id, str) or not run_id or not isinstance(not_before, (int, float)):
            raise ValueError('Invalid run claim')
        try:
            with self.store._db() as db:
                db.execute('INSERT INTO content_daily_runs(run_id,not_before,created_at) VALUES(?,?,?)',
                           (run_id, float(not_before), self.store.clock()))
        except sqlite3.IntegrityError:
            raise ValueError('Run already claimed; never repeat generation or delivery') from None

    def attach_schedule(self, item_id, version, run_id):
        with self.store._db() as db:
            run = db.execute('SELECT * FROM content_daily_runs WHERE run_id=?', (run_id,)).fetchone()
            if run is None or run['item_id'] is not None:
                raise ValueError('Run not claimed or already attached')
            db.execute('INSERT INTO content_schedule VALUES(?,?,?,?,?)',
                       (item_id, version, run_id, run['not_before'], self.store.clock()))
            db.execute('UPDATE content_daily_runs SET item_id=?,version=? WHERE run_id=?', (item_id, version, run_id))

    def not_before(self, item_id, version, db=None):
        """Earliest publish time for scheduled drafts; None for ordinary manual drafts (immediate)."""
        def look(conn):
            row = conn.execute('SELECT not_before FROM content_schedule WHERE item_id=? AND version=?', (item_id, version)).fetchone()
            return row[0] if row else None
        if db is not None:
            return look(db)
        with self.store._db() as conn:
            return look(conn)

    def create_normalized(self, source, caption, *, account=ACCOUNT, item_id=None):
        from content_media import normalize_for_instagram, validate_jpeg
        if not isinstance(source,bytes) or not source or len(source)>20*1024*1024:
            raise ValueError('Invalid source artifact')
        with self.store._db() as db:
            db.execute('INSERT OR IGNORE INTO content_source_artifacts VALUES(?,?,?)',(digest(source),source,self.store.clock()))
        image = normalize_for_instagram(source)
        metadata = validate_jpeg(image)
        return self.create(image, caption, account=account, item_id=item_id,
                           source_image=source, normalization=metadata)

    def create(self, image, caption, *, account=ACCOUNT, item_id=None, source_image=None, normalization=None):
        if not isinstance(image, bytes) or not image or len(image) > 20*1024*1024:
            raise ValueError('Invalid image bytes')
        if not isinstance(caption, str) or not caption.strip() or len(caption) > 2200 or account != ACCOUNT:
            raise ValueError('Invalid caption/account')
        item_id = item_id or secrets.token_hex(6)
        with self.store._db() as db:
            previous = db.execute('SELECT max(version) FROM content_versions WHERE item_id=?', (item_id,)).fetchone()[0]
            version = (previous or 0) + 1
            db.execute("UPDATE content_actions SET status='superseded',nonce_digest=NULL,approved_binding=NULL WHERE item_id=? AND status IN ('draft','preview_sending','previewed','approved','rejected')", (item_id,))
            sha = digest(image)
            db.execute('INSERT INTO content_versions VALUES(?,?,?,?,?,?,?,?)',
                       (item_id, version, image, sha, caption, account, binding(sha, caption, account), self.store.clock()))
            db.execute("INSERT INTO content_actions(item_id,version,status) VALUES(?,?,'draft')", (item_id, version))
            if source_image is not None:
                source_digest = digest(source_image)
                db.execute('INSERT OR IGNORE INTO content_source_artifacts VALUES(?,?,?)',
                           (source_digest,source_image,self.store.clock()))
                db.execute('INSERT INTO content_derivations VALUES(?,?,?,?,?)',
                           (item_id,version,source_digest,sha,json.dumps(normalization or {})))
        return self.get(item_id, version)

    def begin_preview(self, item_id, version):
        nonce = secrets.token_urlsafe(16)
        with self.store._db() as db:
            changed = db.execute("UPDATE content_actions SET status='preview_sending',nonce_digest=?,expires_at=? WHERE item_id=? AND version=? AND status='draft'",
                                 (digest(nonce.encode()), self.store.clock() + 86400, item_id, version)).rowcount
            if changed != 1:
                raise ValueError('Preview already attempted; reconcile before retry')
        return nonce

    def finish_preview(self, item_id, version, receipt):
        row = self.get(item_id, version)
        if (receipt.get('chat_id') != int(OWNER_ID or 0) or receipt.get('verified') is not True
                or receipt.get('image_digest') != row['image_digest']
                or not receipt.get('image_message_id') or not receipt.get('approval_message_id')):
            raise ValueError('Preview not verified')
        with self.store._db() as db:
            if db.execute("UPDATE content_actions SET status='previewed',preview_receipt=? WHERE item_id=? AND version=? AND status='preview_sending'",
                          (json.dumps(receipt), item_id, version)).rowcount != 1:
                raise ValueError('Preview not pending')

    def _latest(self, db, row):
        latest = db.execute('SELECT max(version) FROM content_versions WHERE item_id=?', (row['item_id'],)).fetchone()[0]
        if latest != row['version'] or digest(row['image']) != row['image_digest'] or binding(row['image_digest'], row['caption'], row['account_id']) != row['binding']:
            raise ValueError('Version changed or superseded')

    def decide(self, item_id, version, nonce, action, *, owner_id, chat_id=None, chat_type=None, profile=None, bot_username='', is_bot=None, channel='telegram', session_verified=False):
        owner = str(owner_id)==OWNER_ID
        trusted_dashboard = False # Per-post approval is exclusively native owner Telegram.
        trusted_telegram = (channel=='telegram' and owner and str(chat_id)==OWNER_ID and chat_type=='private'
                            and profile==PROFILE and is_bot is False and bot_username.lower()==BOT_USERNAME.lower())
        if not (trusted_dashboard or trusted_telegram) or action not in ('approve','reject'):
            raise ValueError('Verified owner action required')
        with self.store._db() as db:
            row = db.execute('SELECT v.*,a.* FROM content_versions v JOIN content_actions a USING(item_id,version) WHERE item_id=? AND version=?', (item_id, version)).fetchone()
            if row is None:
                raise ValueError('Draft missing')
            self._latest(db, row)
            expected = row['binding'] if trusted_dashboard else (row['nonce_digest'] or '')
            supplied = nonce if trusted_dashboard else (digest(nonce.encode()) if isinstance(nonce,str) else '')
            if row['status'] != 'previewed' or row['expires_at'] <= self.store.clock() or not isinstance(nonce, str) or not hmac.compare_digest(expected,supplied):
                raise ValueError('Approval expired, invalid or already used')
            db.execute('UPDATE content_actions SET status=?,nonce_digest=NULL,approved_binding=?,approved_at=? WHERE item_id=? AND version=?',
                       ('approved' if action == 'approve' else 'rejected', row['binding'] if action == 'approve' else None, self.store.clock(), item_id, version))
            if action=='approve':
                db.execute("INSERT INTO content_publish_jobs VALUES(?,?,?,'waiting',?,NULL,NULL)",(item_id,version,row['binding'],self.store.clock()))
        if action=='approve':
            from content_publish_runtime import notify
            notify(self.store.db_path)
        return self.get(item_id, version)

    def publish(self, item_id, version, adapter):
        with self.store._db() as db:
            row = db.execute('SELECT v.*,a.* FROM content_versions v JOIN content_actions a USING(item_id,version) WHERE item_id=? AND version=?', (item_id, version)).fetchone()
            if row is None:
                raise ValueError('Draft missing')
            if row['status'] in ('published', 'uncertain', 'preparing', 'sending'):
                return {'status': row['status']}
            self._latest(db, row)
            if row['status'] != 'approved' or row['approved_binding'] != row['binding'] or row['expires_at'] <= self.store.clock():
                raise ValueError('Exact current approval required')
            gate = self.not_before(item_id, version, db)
            if gate is not None and self.store.clock() < gate:
                return {'status': 'waiting_not_before', 'not_before': gate}
            if db.execute('SELECT posts_paused FROM controls WHERE id=1').fetchone()[0]:
                return {'status': 'paused'}
            if db.execute('SELECT 1 FROM content_publish_claims WHERE binding=?', (row['binding'],)).fetchone():
                raise ValueError('Content already claimed; reconcile instead')
            db.execute('INSERT INTO content_publish_claims VALUES(?,?,?)', (row['binding'], item_id, version))
            db.execute("UPDATE content_actions SET status='preparing' WHERE item_id=? AND version=?", (item_id, version))
            approved = dict(row)
        phase='preparation'
        try:
            container_id = adapter.prepare(approved)
            if not isinstance(container_id, str) or not container_id:
                raise ValueError('No container')
            with self.store._db() as db:
                db.execute('UPDATE content_actions SET container_id=? WHERE item_id=? AND version=?', (container_id, item_id, version))
            # Recheck after staging/container I/O, before the one send grant.
            with self.store._db() as db:
                self._latest(db, approved)
                if self.store.clock() >= approved['expires_at'] or db.execute('SELECT posts_paused FROM controls WHERE id=1').fetchone()[0]:
                    raise ValueError('Paused/expired before publish')
                if db.execute("UPDATE content_actions SET status='sending' WHERE item_id=? AND version=? AND status='preparing'", (item_id, version)).rowcount != 1:
                    raise ValueError('Publish claim lost')
            phase='publish_send'
            media_id = adapter.publish(container_id)
            if not isinstance(media_id, str) or not media_id:
                raise ValueError('No media response')
            with self.store._db() as db:
                db.execute('UPDATE content_actions SET media_id=? WHERE item_id=? AND version=?', (media_id, item_id, version))
            return self.reconcile(item_id, version, adapter)
        except Exception as exc:
            safe={'publishing_account_namespace_mapping_required','publishing_account_namespace_mapping_changed','publishing_account_username_mismatch'}
            code=str(exc) if str(exc) in safe else type(exc).__name__
            with self.store._db() as db:
                db.execute("UPDATE content_actions SET status='uncertain',result=? WHERE item_id=? AND version=? AND status!='published'", (json.dumps({'error':code,'phase':phase,'action':'Keep paused and reconcile exact item; no blind retry.'}),item_id, version))
            # Recover a lost response by read-only reconciliation, never by a second send.
            return self.reconcile(item_id,version,adapter)

    def reconcile(self, item_id, version, adapter):
        row = self.get(item_id, version)
        if row['status'] == 'published':
            return {'status': 'published', 'media_id': row['media_id']}
        if row['status'] not in ('uncertain', 'sending', 'preparing'):
            return {'status': row['status']}
        try:
            if not row['media_id']:
                lookup=getattr(adapter,'lookup',None)
                recovered=lookup(row) if callable(lookup) and row.get('container_id') else None
                if not isinstance(recovered,str) or not recovered:return {'status':row['status']}
                with self.store._db() as db:
                    db.execute('UPDATE content_actions SET media_id=? WHERE item_id=? AND version=? AND media_id IS NULL',(recovered,item_id,version))
                row=self.get(item_id,version)
            media = adapter.readback(row['media_id'])
            if (media.get('id') != row['media_id'] or media.get('caption') != row['caption']
                    or media.get('username') != USERNAME
                    or not str(media.get('permalink', '')).startswith('https://www.instagram.com/')):
                raise ValueError('Readback mismatch')
            with self.store._db() as db:
                db.execute("UPDATE content_actions SET status='published',result=? WHERE item_id=? AND version=?", (json.dumps(media), item_id, version))
            return {'status': 'published', 'media_id': row['media_id'], 'permalink': media['permalink']}
        except Exception:
            with self.store._db() as db:
                db.execute("UPDATE content_actions SET status='uncertain' WHERE item_id=? AND version=?", (item_id, version))
            return {'status': 'uncertain'}

    def get(self, item_id, version):
        with self.store._db() as db:
            row = db.execute('''SELECT v.*,a.status,a.nonce_digest,a.expires_at,a.preview_receipt,
                a.approved_binding,a.approved_at,a.container_id,a.media_id,a.result
                FROM content_versions v JOIN content_actions a USING(item_id,version)
                WHERE item_id=? AND version=?''', (item_id, version)).fetchone()
            if row is None:
                raise ValueError('Draft not found')
            return dict(row)
