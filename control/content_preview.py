"""Private owner preview via installer's dedicated bot; no public media hosting or automatic resend."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import io
import json
import secrets
from content_drafts import digest

OWNER = int(OWNER_ID or 0)


class PreviewRejected(ValueError):
    def __init__(self, method, code, description=''):
        self.method, self.code, self.description = method, code, description
        super().__init__('Telegram ' + method + ' not confirmed')


def _call(client, token, method, **kwargs):
    payload = client.post('https://api.telegram.org/bot' + token + '/' + method, **kwargs).json()
    if not payload.get('ok'):
        raise PreviewRejected(method, payload.get('error_code'), str(payload.get('description','')).replace(token, '[redacted]')[:300])
    return payload['result']


def _bot(client, token):
    me = _call(client, token, 'getMe')
    if me.get('username', '').lower() != BOT_USERNAME.lower():
        raise ValueError('Wrong preview bot')
    return me


def _checkpoint(drafts, row, receipt):
    with drafts.store._db() as db:
        db.execute('UPDATE content_actions SET preview_receipt=? WHERE item_id=? AND version=?',
                   (json.dumps(receipt), row['item_id'], row['version']))


def _read_original(client, token, row, receipt):
    remote = _call(client, token, 'getFile', json={'file_id': receipt['file_id']})
    path = remote.get('file_path', '')
    if not path or '..' in path or '://' in path or path.startswith('/'):
        raise ValueError('Invalid Telegram file path')
    response = client.get('https://api.telegram.org/file/bot' + token + '/' + path)
    response.raise_for_status()
    if digest(response.content) != row['image_digest']:
        raise ValueError('Original image readback mismatch')
    from PIL import Image
    with Image.open(io.BytesIO(response.content)) as image:
        image.verify()


def _notice(drafts, row, nonce, receipt, me, token, client):
    item, version = row['item_id'], row['version']
    link = "https://t.me/" + BOT_USERNAME
    text = (f'PRIVATE PREVIEW — NOT PUBLISHED\nItem {item} / version {version}\n'
            'The inline photo and original JPEG are directly above in this private chat.\n'
            f"SHA-256 of exact publish JPEG: {row['image_digest']}\n"
            f"Account: @{USERNAME} ({row['account_id']})\n\nEXACT CAPTION:\n{row['caption']}\n\n"
            'Use the photo buttons: Allow & post / Deny. Each post requires its own approval.\n'
            f'Fallback A (allow & post):\n/nexas A {item} {version} {nonce}\n'
            f'Fallback B (deny):\n/nexas B {item} {version} {nonce}\n\n'
            'Approval expires in 24 hours. If master posting is paused, your approval is saved. '
            'Resume once in dashboard Overview to publish valid approved items automatically. No second approval or per-post Resume is needed. Denied and legacy posts remain held.')
    if len(text.encode('utf-16-le')) // 2 > 4096:
        raise ValueError('Approval notice exceeds Telegram limit')
    receipt.update(image_readback_verified=True, notice_attempting=True, verified=False)
    _checkpoint(drafts, row, receipt)
    try:
        notice = _call(client, token, 'sendMessage', json={'chat_id': OWNER, 'text': text,
                       'protect_content': True, 'link_preview_options': {'is_disabled': True}})
    except PreviewRejected as exc:
        receipt.update(last_rejected_method=exc.method, telegram_error_code=exc.code, private_rejection_reason=exc.description)
        _checkpoint(drafts, row, receipt)
        raise
    if notice.get('chat', {}).get('id') != OWNER or ('text' in notice and notice['text'] != text):
        raise ValueError('Approval notice destination/content mismatch')
    receipt.update(approval_message_id=notice['message_id'], verified=True, private_link=link)
    _checkpoint(drafts, row, receipt)
    drafts.finish_preview(item, version, receipt)
    return receipt


def deliver(drafts, item_id, version, token, client):
    row = drafts.get(item_id, version)
    if row['status'] != 'draft':
        raise ValueError('Preview already attempted; no automatic resend')
    from content_media import validate_jpeg
    validate_jpeg(row['image'])
    me = _bot(client, token)
    nonce = drafts.begin_preview(item_id, version)
    receipt = dict(chat_id=OWNER, bot_username=me['username'], image_digest=row['image_digest'],
                   binding=row['binding'], document_attempting=True, verified=False)
    _checkpoint(drafts,row,receipt)
    sent = _call(client, token, 'sendDocument', data={'chat_id': str(OWNER), 'protect_content': 'true',
                 'caption': f'PRIVATE ORIGINAL JPEG — {item_id} v{version}. These exact bytes are retained for publishing only after your approval.'},
                 files={'document': (f'{item_id}-v{version}.jpg', row['image'], 'image/jpeg')})
    if sent.get('chat', {}).get('id') != OWNER or not sent.get('document', {}).get('file_id'):
        raise ValueError('Preview destination/file mismatch')
    receipt = dict(chat_id=OWNER, bot_username=me['username'], image_message_id=sent['message_id'],
                   file_id=sent['document']['file_id'], image_digest=row['image_digest'], verified=False)
    _checkpoint(drafts, row, receipt)
    _read_original(client, token, row, receipt)
    _inline_photo(drafts,row,nonce,receipt,token,client)
    return _notice(drafts, row, nonce, receipt, me, token, client)


def _inline_photo(drafts,row,nonce,receipt,token,client):
    from content_buttons import keyboard
    item, version = row['item_id'],row['version']
    caption = f"PRIVATE DRAFT {item} v{version} — not published.\n\n{row['caption']}"
    if len(caption.encode('utf-16-le'))//2 > 1024:
        caption = f'PRIVATE DRAFT {item} v{version} — not published. Full exact caption in the next message; review it before allowing.'
    receipt['photo_attempting'] = True
    _checkpoint(drafts,row,receipt)
    markup={'inline_keyboard':keyboard(item,version,nonce)}
    photo = _call(client,token,'sendPhoto',data={'chat_id':str(OWNER),'protect_content':'true',
                 'caption':caption,'reply_markup':json.dumps(markup)},
                 files={'photo':(f'{item}-v{version}.jpg',row['image'],'image/jpeg')})
    if photo.get('chat',{}).get('id') != OWNER or not photo.get('photo'):
        raise ValueError('Inline photo not confirmed')
    largest = photo['photo'][-1]
    receipt.update(photo_message_id=photo['message_id'],photo_file_id=largest['file_id'],
                   buttons_api_verified=photo.get('reply_markup')==markup,
                   photo_caption_verified=photo.get('caption')==caption)
    if 'reply_markup' in photo and photo['reply_markup']!=markup:
        _checkpoint(drafts,row,receipt)
        raise ValueError('Returned photo buttons mismatch')
    _checkpoint(drafts,row,receipt)
    remote = _call(client,token,'getFile',json={'file_id':largest['file_id']})
    path = remote.get('file_path','')
    if not path or '..' in path or '://' in path or path.startswith('/'):
        raise ValueError('Invalid photo readback path')
    response = client.get('https://api.telegram.org/file/bot'+token+'/'+path)
    response.raise_for_status()
    from PIL import Image, ImageChops, ImageStat
    import math
    with Image.open(io.BytesIO(response.content)) as displayed, Image.open(io.BytesIO(row['image'])) as original:
        if displayed.size != (largest['width'],largest['height']):
            raise ValueError('Photo dimensions differ from Telegram receipt')
        if abs(displayed.width/displayed.height-original.width/original.height) > 0.01:
            raise ValueError('Displayed photo aspect mismatch')
        intended=original.convert('RGB').resize(displayed.size,Image.Resampling.LANCZOS)
        rms=ImageStat.Stat(ImageChops.difference(displayed.convert('RGB'),intended)).rms
        error=math.sqrt(sum(value*value for value in rms)/3)
        if error > 15:
            raise ValueError('Displayed photo does not match intended JPEG')
    receipt.update(photo_readback_verified=True,photo_readback_digest=digest(response.content),photo_pixel_rms=error)
    _checkpoint(drafts,row,receipt)


def recover(drafts, item_id, version, token, client, *, request_id):
    """EXPLICIT new owner action only. Same original, no sendDocument or generation."""
    row = drafts.get(item_id, version)
    receipt = json.loads(row['preview_receipt'] or '{}')
    if row['status'] not in ('preview_sending', 'previewed') or receipt.get('chat_id') != OWNER or not receipt.get('file_id') or not receipt.get('image_message_id'):
        raise ValueError('No recoverable private original')
    with drafts.store._db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS content_preview_recoveries (request_id TEXT PRIMARY KEY,item_id TEXT NOT NULL,version INTEGER NOT NULL)')
        if db.execute('SELECT 1 FROM content_preview_recoveries WHERE request_id=?', (request_id,)).fetchone():
            raise ValueError('Recovery already attempted')
        drafts._latest(db, row)
        db.execute('INSERT INTO content_preview_recoveries VALUES(?,?,?)', (request_id, item_id, version))
        # Revoke any old, possibly delivered approval code before sending a new notice.
        nonce = secrets.token_urlsafe(16)
        db.execute("UPDATE content_actions SET status='preview_sending',nonce_digest=?,expires_at=?,approved_binding=NULL WHERE item_id=? AND version=?",
                   (digest(nonce.encode()), drafts.store.clock()+86400, item_id, version))
    me = _bot(client, token)
    _read_original(client, token, row, receipt)
    receipt.pop('approval_message_id', None)
    receipt.update(recovery_request_id=request_id, verified=False)
    return _notice(drafts, row, nonce, receipt, me, token, client)
