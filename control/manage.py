"""Operator CLI. Secrets are only entered/read in the operator's private terminal."""
import argparse, hashlib, json, os, secrets, time
from pathlib import Path
from settings import DATA_DIR, ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, GRAPH_VERSION
from core import Store
from integration_setup import atomic_write, read_config

def write_json(name,value):
    atomic_write(DATA_DIR/name,json.dumps(value))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['init','login','verify-account','enable-replies','disable-replies','draft','preview','preview-reply','reconcile'])
    parser.add_argument('--image'); parser.add_argument('--caption-file');parser.add_argument('--not-before')
    parser.add_argument('--item');parser.add_argument('--version',type=int,default=1);parser.add_argument('--text')
    parser.add_argument('--after-review',action='store_true')
    args=parser.parse_args();store=Store(); DATA_DIR.mkdir(parents=True,exist_ok=True)
    if args.action=='init':
        if (DATA_DIR/'meta.env').exists():raise ValueError('Already initialized; use the dashboard to update credentials')
        keys=['INSTAGRAM_ACCOUNT_ID','INSTAGRAM_APP_ID','META_PARENT_APP_ID','META_APP_SECRET','INSTAGRAM_ACCESS_TOKEN','META_VERIFY_TOKEN']
        cfg={key:os.environ.get(key,'') for key in keys};cfg['INSTAGRAM_LOGIN_FLOW']='instagram'
        cfg['META_VERIFY_TOKEN']=cfg['META_VERIFY_TOKEN'] or secrets.token_urlsafe(32)
        lines=[key+'='+json.dumps(value)+'\n' for key,value in cfg.items()]
        atomic_write(DATA_DIR/'meta.env',''.join(lines))
        from direct_replies import configure
        configure(store,dict(account_id=ACCOUNT_ID,enabled=False,mode='blocked',cutoff=time.time(),blocked_reason='setup_required'))
        store.control('pause_dms');store.control('pause_posts')
        print('Initialized a fresh paused installation. No account is verified and no messages or posts were sent.')
    elif args.action=='login':print(store.issue_code(OWNER_ID))
    elif args.action=='verify-account':
        import httpx
        cfg=read_config(DATA_DIR); token=cfg.get('INSTAGRAM_ACCESS_TOKEN','')
        if not all((ACCOUNT_ID,APP_ID,USERNAME,cfg.get('META_APP_SECRET'),token)):raise ValueError('Configure your account, app ID, username, app secret and token first')
        with httpx.Client(timeout=20,follow_redirects=False) as client:
            response=client.get(f'https://graph.instagram.com/{GRAPH_VERSION}/me',params={'fields':'user_id,username'},headers={'Authorization':'Bearer '+token})
            response.raise_for_status(); me=response.json()
        if str(me.get('user_id') or me.get('id'))!=ACCOUNT_ID or me.get('username')!=USERNAME:raise ValueError('Configured account does not match token identity')
        write_json('profile-authorization.json',dict(account_id=ACCOUNT_ID,token_sha256=hashlib.sha256(token.encode()).hexdigest()))
        if me.get('id') and str(me['id'])!=ACCOUNT_ID:
            write_json('publishing-account-map.json',dict(request_account_id=ACCOUNT_ID,graph_account_id=str(me['id']),username=USERNAME,token_sha256=hashlib.sha256(token.encode()).hexdigest()))
        # This verifies token identity. App-secret association is checked by receipt
        # signatures; it is not inferred from credential presence or a local test.
        write_json('webhook-staging.json',dict(enabled=True,receipt_only=True,owner_attested_app_id=APP_ID,account_ids=[ACCOUNT_ID],inbox_history_enabled=True,owner_confirmation=True,inbox_history_since=time.time()))
        write_json('sender-profiles.json',dict(enabled=True,business_account=ACCOUNT_ID))
        from datetime import datetime,timezone
        write_json('setup-readiness.json',{'authorization':dict(status='verified',detail='Read-only token identity matches the configured account.',last_checked_at=datetime.now(timezone.utc).isoformat())})
        store.update_integration('meta',dict(healthy=True,code='token_identity_verified_webhook_test_required'))
        print('Token identity verified. Restart the service, configure Meta webhooks, then verify a real incoming DM. Automation stays paused.')
    elif args.action in ('enable-replies','disable-replies'):
        from direct_replies import configure
        enabled=args.action=='enable-replies'
        if enabled:
            if not args.after_review:raise ValueError('Review your reply policy first, then pass --after-review')
            if not (DATA_DIR/'profile-authorization.json').exists():raise ValueError('Run verify-account first')
            with store._db() as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='webhook_inbox_sources'").fetchone() or not db.execute('SELECT 1 FROM webhook_inbox_sources LIMIT 1').fetchone():raise ValueError('A real signed incoming message must be received first')
        configure(store,dict(account_id=ACCOUNT_ID,enabled=enabled,mode='live' if enabled else 'blocked',cutoff=time.time(),blocked_reason=None if enabled else 'owner_disabled'))
        store.control('pause_dms');print('Reply configuration saved. Restart the service and resume DMs explicitly in the dashboard when ready.')
    elif args.action=='draft':
        from content_drafts import Drafts
        if not args.image or not args.caption_file:raise ValueError('--image and --caption-file are required')
        drafts=Drafts(store);row=drafts.create_normalized(Path(args.image).read_bytes(),Path(args.caption_file).read_text(encoding='utf-8'))
        if args.not_before:
            from datetime import datetime
            date=datetime.fromisoformat(args.not_before.replace('Z','+00:00'))
            if date.utcoffset() is None:raise ValueError('Schedule requires a timezone offset')
            run='scheduled-'+row['item_id'];drafts.claim_run(run,date.timestamp());drafts.attach_schedule(row['item_id'],row['version'],run)
        print(json.dumps({key:row[key] for key in ('item_id','version','status','image_digest')}))
    elif args.action=='preview':
        import httpx
        from content_drafts import Drafts
        from content_preview import deliver
        token=os.environ.get('TELEGRAM_BOT_TOKEN','')
        if not token or not args.item:raise ValueError('Dedicated Telegram bot and --item required')
        with httpx.Client(timeout=45,follow_redirects=False) as client:deliver(Drafts(store),args.item,args.version,token,client)
        print('Private preview delivered. Approve or deny its exact image and caption in Telegram.')
    elif args.action=='preview-reply':
        from model_connection import reply
        print(json.dumps(reply(store,[dict(role='user',content=args.text or 'What does your business do?')]),ensure_ascii=False))
    elif args.action=='reconcile':
        from content_drafts import Drafts
        from content_publish import InstagramPublisher
        if not args.item:raise ValueError('--item required')
        result=Drafts(store).reconcile(args.item,args.version,InstagramPublisher());print(json.dumps(result))
if __name__=='__main__':
    try:main()
    except Exception as exc:
        # Framework/provider exception strings can contain tokens. Do not print them.
        print('Command blocked ('+type(exc).__name__+'). Check configuration and the documented prerequisites. No automatic retry.');raise SystemExit(1)
