"""Read-only owner dashboard drafts. Telegram alone approves; Overview controls master state."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import json
from pathlib import Path
from fastapi import Depends,HTTPException
from fastapi.responses import Response
from content_drafts import Drafts
from content_media import validate_jpeg
from content_publish_runtime import Engine,Runtime


def mount_content(app,store,authenticated,publisher=None):
    drafts=Drafts(store)
    runtime=Runtime(Engine(store,publisher),Path(store.db_path).parent)
    app.state.content_worker=runtime

    @app.get('/approved-media/{item}/{version}/{expiry}/{sig}.jpg')
    def approved_media(item:str,version:int,expiry:int,sig:str):
        from content_staging import read
        try:image=read(store,item,version,expiry,sig)
        except (ValueError,TypeError,KeyError):raise HTTPException(404,'Media unavailable') from None
        return Response(image,media_type='image/jpeg',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff'})

    @app.get('/drafts')
    def content_list(token=Depends(authenticated)):
        with store._db() as db:
            versions=[(r[0],r[1]) for r in db.execute('SELECT item_id,version FROM content_versions ORDER BY created_at DESC,version DESC LIMIT 100')]
            paused=bool(db.execute('SELECT posts_paused FROM controls WHERE id=1').fetchone()[0])
            latest={r[0]:r[1] for r in db.execute('SELECT item_id,max(version) FROM content_versions GROUP BY item_id')}
        entries=[]
        for item,version in versions:
            row=drafts.get(item,version);receipt=json.loads(row['preview_receipt'] or '{}')
            expired=row['expires_at'] is not None and row['expires_at']<=store.clock()
            error=None
            try:media=validate_jpeg(row['image']);image_path=f'/drafts/{item}/{version}/image'
            except ValueError:media=None;image_path=None;error='Not a publishable JPEG; review a new JPEG version.'
            status=row['status']
            if status=='approved':
                status='approved_waiting_for_resume' if paused else 'approval_saved_queued'
                if expired:status='expired';error='Approval expired; owner must review fresh controls.'
            elif status=='previewed' and expired:status='expired';error='Approval code expired; no publication authorized.'
            elif status=='draft':error='Private Telegram photo review has not been dispatched/verified yet.'
            elif status=='preview_sending':error='Private delivery incomplete or uncertain; do not resend blindly.'
            elif status in ('preparing','sending'):status='publishing'
            elif status=='uncertain':status='failed';error='Publication not confirmed. Exact read-only reconciliation required; no automatic retry.'
            with store._db() as db:
                job=db.execute('SELECT status,error FROM content_publish_jobs WHERE item_id=? AND version=?',(item,version)).fetchone()
            if job and job['error']:error=job['error']
            result=json.loads(row['result'] or '{}')
            entries.append(dict(item_id=item,version=version,latest=version==latest[item],status=status,raw_status=row['status'],
                caption=row['caption'],account_id=row['account_id'],image_digest=row['image_digest'],binding=row['binding'],
                image_path=image_path,media=media,expires_at=row['expires_at'],approved_at=row['approved_at'],
                approval='approval_saved' if row['approved_binding'] else 'not_approved',can_act=False,
                posting_paused=paused,error=error,published_url=result.get('permalink'),
                photo_message_id=receipt.get('photo_message_id'),notice_message_id=receipt.get('approval_message_id'),
                dispatch_status=job['status'] if job else None))
        return dict(drafts=entries,posting_paused=paused,read_only=True,
                    blocker='Master posting paused. Valid Telegram approvals are saved and wait for Overview Resume.' if paused else 'Master active. Only valid exact Telegram approvals dispatch automatically; legacy queue stays held.',
                    worker=runtime.status())

    @app.get('/drafts/{item}/{version}/image')
    def content_image(item:str,version:int,token=Depends(authenticated)):
        try:row=drafts.get(item,version);validate_jpeg(row['image'])
        except ValueError:raise HTTPException(404,'Reviewed JPEG unavailable') from None
        return Response(row['image'],media_type='image/jpeg',headers={'Content-Disposition':f'inline; filename="draft-v{version}.jpg"','Cache-Control':'no-store'})

    @app.post('/drafts/{item}/{version}/action')
    def content_action(item:str,version:int,token=Depends(authenticated)):
        raise HTTPException(405,'Dashboard draft controls are read-only. Approve or deny the exact preview in owner Telegram; master Pause/Resume is in Overview.')
    return runtime
