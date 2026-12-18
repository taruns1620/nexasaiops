"""Nexas HTTP app factory. Mounted at /api by the standalone service."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import hashlib
import hmac
import json

from pathlib import Path
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool

from fastapi.middleware.cors import CORSMiddleware
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from core import AuthError, RateLimitError, Store
from webhook_quarantine import Quarantine, load_config as load_staging_config


PRIVATE_DIR = DATA_DIR


class SessionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: str = Field(min_length=1, max_length=256)


class ControlInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: str = Field(min_length=1, max_length=32)
    conversation_id: str | None = Field(default=None, max_length=512)


def _load_meta_config():
    from dotenv import dotenv_values
    values = dotenv_values(PRIVATE_DIR / 'meta.env', interpolate=False) if (PRIVATE_DIR / 'meta.env').is_file() else {}
    try:
        proof = json.loads((PRIVATE_DIR / 'meta-verified.json').read_text())
        if not isinstance(proof, dict):
            proof = {}
    except (OSError, ValueError):
        proof = {}
    validated = all(proof.get(key) is True for key in ('validated', 'intended_account_verified', 'app_secret_verified'))
    accounts = proof.get('account_ids', [])
    validated = validated and isinstance(accounts, list) and bool(accounts) and all(isinstance(i, str) and i for i in accounts)
    return dict(app_secret=values.get('META_APP_SECRET') or '',
                verify_token=values.get('META_VERIFY_TOKEN') or values.get('WEBHOOK_VERIFY_TOKEN') or values.get('INSTAGRAM_WEBHOOK_VERIFY_TOKEN') or '',
                validated=bool(validated), account_ids=accounts if validated else [],
                conversation_ids=proof.get('conversation_ids', {}) if validated else {})


def _origins(allowed):
    if allowed is None:
        path = PRIVATE_DIR / 'frontend-origin.txt'
        allowed = [path.read_text().strip()] if path.exists() else []
        production = True
    else:
        production = False
    if not isinstance(allowed, (list, tuple)):
        raise ValueError('Origins must be an explicit list')
    for origin in allowed:
        parsed = urlsplit(origin)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment or '*' in origin or origin != f'https://{parsed.netloc}':
            raise ValueError('Origin must be an exact HTTPS origin')
    return list(allowed)


def _webhook_events(payload, meta, store):
    if meta.get('validated') is not True or not meta.get('account_ids'):
        raise HTTPException(503, 'Webhook account mapping is not validated')
    accounts = set(meta['account_ids'])
    entries = payload.get('entry')
    if not isinstance(entries, list):
        raise HTTPException(400, 'Invalid entries')
    events = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get('id') not in accounts:
            raise HTTPException(403, 'Account not allowed')
        account = entry['id']
        messages = entry.get('messaging', [])
        if not isinstance(messages, list):
            raise HTTPException(400, 'Invalid messaging events')
        for item in messages:
            if not isinstance(item, dict):
                raise HTTPException(400, 'Invalid messaging event')
            message = item.get('message')
            if message is None:
                continue
            try:
                echo = message.get('is_echo') is True
                sender, recipient = item['sender']['id'], item['recipient']['id']
                if (echo and sender != account) or (not echo and recipient != account):
                    raise HTTPException(403, 'Account recipient mismatch')
                participant = recipient if echo else sender
                if not isinstance(participant, str) or not participant or participant in accounts:
                    raise HTTPException(400, 'Invalid participant')
                if 'text' not in message:
                    continue
                conversation = meta.get('conversation_ids', {}).get(participant) or store.resolve_conversation(participant)
                event = dict(id=message['mid'], conversation_id=conversation or f'unresolved:instagram:{account}:{participant}',
                             participant_id=participant, username=None, text=message['text'], created_at=float(item['timestamp']) / 1000,
                             is_echo=echo, source='meta_webhook', awaiting_resolution=conversation is None)
                if not isinstance(event['id'], str) or not isinstance(event['text'], str):
                    raise ValueError('Invalid message')
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                raise HTTPException(400, 'Invalid message event') from None
            events.append(event)
    return events


def create_app(store=None, meta_config=None, allowed_origins=None, private_dir=None, profile_fetch=None, content_publisher=None):
    if meta_config is None:
        meta = _load_meta_config()
    else:
        meta = dict(meta_config)
        meta['app_secret'] = meta.get('app_secret') or meta.get('META_APP_SECRET') or ''
        meta['verify_token'] = meta.get('verify_token') or meta.get('META_VERIFY_TOKEN') or meta.get('WEBHOOK_VERIFY_TOKEN') or meta.get('INSTAGRAM_WEBHOOK_VERIFY_TOKEN') or ''
        if 'validated' not in meta:
            proof = _load_meta_config()
            meta.update({key: proof[key] for key in ('validated', 'account_ids', 'conversation_ids')})
    origins = _origins(allowed_origins)
    store = store if store is not None else Store()
    from webhook_inbox import enabled as inbox_history_enabled
    staging = load_staging_config(Path(store.db_path).parent)
    if meta.get('validated') is True and not (staging and inbox_history_enabled(staging)):
        staging = None
    quarantine = Quarantine(store.db_path, staging) if staging else None
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    from sender_profiles import ProfileCache, official_fetch, ACCOUNT
    profile_directory=Path(private_dir) if private_dir is not None else Path(store.db_path).parent
    try:profile_config=json.loads((profile_directory/'sender-profiles.json').read_text())
    except (OSError,ValueError):profile_config={}
    profiles=ProfileCache(store,ACCOUNT,profile_fetch or (lambda sid:official_fetch(profile_directory,ACCOUNT,sid))) if profile_config.get('enabled') is True and profile_config.get('business_account')==ACCOUNT else None
    def schedule_profiles(background_tasks):
        if profiles is not None and profiles.has_due():
            background_tasks.add_task(profiles.refresh_due,limit=1)
    from direct_replies import Engine, settings as direct_settings
    from direct_runtime import Runtime, MetaTransport, model_reply
    with store._db() as db:direct_config=direct_settings(db)
    direct=Runtime(Engine(store,lambda history:model_reply(store,history),MetaTransport(profile_directory)),profile_directory) if direct_config else None
    app.state.direct_worker=direct
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=False,
                       allow_methods=['GET', 'POST', 'OPTIONS'], allow_headers=['Authorization', 'Content-Type'], max_age=600)

    @app.middleware('http')
    async def security_headers(request, call_next):
        if request.headers.get('origin') is not None and request.headers['origin'] not in origins and request.url.path != '/webhook':
            response = JSONResponse({'detail': 'Origin not allowed'}, status_code=403)
        else:
            try:
                response = await call_next(request)
            except Exception:
                response = JSONResponse({'detail': 'Backend unavailable'}, status_code=503)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Pragma'] = 'no-cache'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    def authenticated(request: Request):
        scheme, _, token = request.headers.get('Authorization', '').partition(' ')
        if scheme.lower() != 'bearer' or not store.verify_token(token):
            raise HTTPException(401, 'Authentication required', headers={'WWW-Authenticate': 'Bearer'})
        return token

    from content_http import mount_content
    mount_content(app,store,authenticated,content_publisher)

    @app.get('/health')
    def health():
        return {'ok': True}

    @app.post('/session')
    def session(body: SessionInput):
        try:
            token = store.exchange_code(body.code)
        except RateLimitError:
            raise HTTPException(429, 'Too many login attempts', headers={'Retry-After': '300'}) from None
        except AuthError:
            raise HTTPException(401, 'Invalid or expired code') from None
        return {'token': token, 'expires_in': store.TOKEN_TTL}

    def with_quarantine_metadata(status):
        if quarantine is not None:
            status['integrations'] = [row for row in status['integrations'] if row['name'] != 'webhook_quarantine']
            status['integrations'].append(quarantine.metadata(bool(meta.get('app_secret'))))
        if direct is not None:
            status['integrations']=[row for row in status['integrations'] if row['name']!='direct_dm_replies']+[direct.status()]
        status['integrations']=[row for row in status['integrations'] if row['name']!='approved_publisher']+[app.state.content_worker.status()]
        return status

    @app.get('/state')
    def state(background_tasks: BackgroundTasks, token=Depends(authenticated)):
        if quarantine is not None:
            quarantine.recover_history(limit=10)
        schedule_profiles(background_tasks)
        return with_quarantine_metadata(store.status())

    @app.post('/control')
    def control(body: ControlInput, token=Depends(authenticated)):
        if body.action=='resume_dms' and direct is not None:
            with store._db() as db:cfg=direct_settings(db)
            if not direct.running or not cfg.get('enabled') or cfg.get('blocked_reason'):
                raise HTTPException(409,'Direct reply worker blocked: '+str(direct.status()['blocked_reason']))
        try:
            result=store.control(body.action, body.conversation_id, actor='dashboard')
            if body.action in ('resume_posts','pause_posts'):
                from content_publish_runtime import notify
                notify(store.db_path)
            return with_quarantine_metadata(result)
        except ValueError:
            raise HTTPException(400, 'Invalid action or conversation') from None

    @app.post('/direct-replies/test')
    async def direct_test(request: Request, token=Depends(authenticated)):
        if direct is None or not direct.running:raise HTTPException(409,'Direct reply worker is not running')
        body=await request.json()
        if not isinstance(body,dict) or set(body)!={'event_id'} or not isinstance(body['event_id'],str) or len(body['event_id'])>512:raise HTTPException(400,'Invalid controlled test')
        try:return await direct.controlled_test(body['event_id'])
        except ValueError:raise HTTPException(409,'Controlled test is not authorized') from None

    @app.post('/logout')
    def logout(token=Depends(authenticated)):
        store.revoke_token(token)
        return {'ok': True}

    @app.get('/integrations/setup')
    def integration_metadata(token=Depends(authenticated)):
        from integration_setup import metadata
        return metadata(Path(private_dir) if private_dir is not None else Path(store.db_path).parent)

    @app.post('/integrations/setup')
    async def integration_save(request: Request, token=Depends(authenticated)):
        nonlocal quarantine
        from integration_setup import save, validate, read_config, verification_token
        # Parse manually: framework validation errors must never echo secret input.
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 32768:
                raise HTTPException(413, 'Setup payload too large')
            raw.extend(chunk)
        try:
            body = validate(json.loads(raw))
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, 'Invalid setup fields') from None
        directory = Path(private_dir) if private_dir is not None else Path(store.db_path).parent
        # Invalidate the live receiver before disk changes, including failure paths.
        meta.update(validated=False, account_ids=[], conversation_ids={})
        quarantine = None
        try:
            result = await run_in_threadpool(save, directory, body, store)
            cfg = await run_in_threadpool(read_config, directory)
            meta.update(app_secret=cfg.get('META_APP_SECRET') or '', verify_token=verification_token(cfg))
            staging_config = await run_in_threadpool(load_staging_config, directory)
            quarantine = await run_in_threadpool(Quarantine, store.db_path, staging_config) if staging_config else None
        except ValueError:
            raise HTTPException(400, 'Invalid local configuration') from None
        return result

    @app.post('/integrations/verify-token')
    def integration_verify_token(token=Depends(authenticated)):
        from integration_setup import read_config, verification_token
        directory = Path(private_dir) if private_dir is not None else Path(store.db_path).parent
        value = verification_token(read_config(directory))
        if not value:
            raise HTTPException(409, 'Verification token is not configured')
        return {'retrieval_command': 'docker compose exec app python control/webhook_operator.py --show-verification-token'}

    @app.get('/webhook')
    def webhook_challenge(request: Request):
        expected = meta.get('verify_token', '')
        if not expected:
            raise HTTPException(503, 'Webhook not configured')
        supplied = request.query_params.get('hub.verify_token', '')
        if request.query_params.get('hub.mode') != 'subscribe' or not hmac.compare_digest(supplied.encode(), expected.encode()):
            raise HTTPException(403, 'Verification rejected')
        challenge = request.query_params.get('hub.challenge', '')
        if not challenge or len(challenge) > 256:
            raise HTTPException(400, 'Invalid challenge')
        return PlainTextResponse(challenge)

    @app.post('/webhook')
    async def webhook(request: Request, background_tasks: BackgroundTasks):
        secret = meta.get('app_secret', '')
        if not secret:
            raise HTTPException(503, 'Webhook not configured')
        maximum = 1024 * 1024
        try:
            content_length = int(request.headers.get('content-length', '0'))
        except ValueError:
            raise HTTPException(400, 'Invalid content length') from None
        if content_length < 0 or content_length > maximum:
            raise HTTPException(413, 'Payload too large')
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > maximum:
                raise HTTPException(413, 'Payload too large')
            raw.extend(chunk)
        expected = 'sha256=' + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        supplied = request.headers.get('X-Hub-Signature-256', '')
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            raise HTTPException(403, 'Signature rejected')
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, 'Invalid webhook payload') from None
        if not isinstance(payload, dict) or payload.get('object') != 'instagram':
            raise HTTPException(400, 'Only Instagram events are accepted')
        if quarantine is not None:
            await run_in_threadpool(quarantine.persist, raw, payload)
            if direct is not None:background_tasks.add_task(direct.wake)
            schedule_profiles(background_tasks)
            return {'ok': True}
        events = await run_in_threadpool(_webhook_events, payload, meta, store)
        try:
            for event in events:
                await run_in_threadpool(store.ingest, event)
        except ValueError:
            raise HTTPException(400, 'Invalid event data') from None
        return {'ok': True}

    return app
