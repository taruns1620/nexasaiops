"""Owner-only local configuration. Presence and owner input are not Meta evidence."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from dotenv import dotenv_values

PARENT = PARENT_APP_ID
INSTAGRAM = APP_ID
ACCOUNT = ACCOUNT_ID
CALLBACK = PUBLIC_URL + "/api/webhook"
FIELDS = {'parent_app_id': 'META_PARENT_APP_ID', 'instagram_app_id': 'INSTAGRAM_APP_ID',
          'login_flow': 'INSTAGRAM_LOGIN_FLOW', 'account_id': 'INSTAGRAM_ACCOUNT_ID',
          'app_secret': 'META_APP_SECRET', 'access_token': 'INSTAGRAM_ACCESS_TOKEN',
          'verify_token': 'META_VERIFY_TOKEN'}


def read_config(directory):
    return dict(dotenv_values(Path(directory) / 'meta.env', interpolate=False))


def verification_token(cfg):
    return cfg.get('META_VERIFY_TOKEN') or cfg.get('WEBHOOK_VERIFY_TOKEN') or cfg.get('INSTAGRAM_WEBHOOK_VERIFY_TOKEN') or ''


def metadata(directory):
    cfg = read_config(directory)
    try:
        evidence = json.loads((Path(directory) / 'setup-readiness.json').read_text())
    except (OSError, ValueError):
        evidence = {}
    labels = {'authorization': 'Account authorization', 'challenge': 'Webhook challenge', 'signature': 'Signature verification', 'messages_subscription': 'Messages-field subscription', 'delivery': 'Incoming message delivery', 'reply_eligibility': 'Reply eligibility'}
    details = {
        'authorization': 'Save the matching Instagram Login app secret and token. Direct authorization is not yet verified.',
        'challenge': 'The VPS callback must echo Meta’s verification challenge. A local check is not a saved Meta subscription.',
        'signature': 'Signed events are quarantined only. A local signature test does not prove that Meta uses the matching secret.',
        'messages_subscription': 'In Meta’s Instagram Login webhook setup, enable messages for this account.',
        'delivery': 'After saving the callback, send one real test DM. No automatic reply will be sent.',
        'reply_eligibility': 'Keep replies paused until authorization, real delivery and an eligible approved reply/follow-up check pass.'}
    checks = []
    for key, label in labels.items():
        item = evidence.get(key, {}) if isinstance(evidence, dict) else {}
        state = item.get('status', 'pending') if isinstance(item, dict) else 'pending'
        if state not in ('pending', 'blocked', 'local_check_passed', 'verified'):
            state = 'pending'
        checked = item.get('last_checked_at') if isinstance(item, dict) else None
        detail = item.get('detail', details[key]) if isinstance(item, dict) else details[key]
        checks.append(dict(key=key, label=label, status=state, detail=str(detail)[:600], last_checked_at=checked if isinstance(checked, str) else None))
    return dict(parent_app_id=cfg.get('META_PARENT_APP_ID') or PARENT,
                instagram_app_id=cfg.get('INSTAGRAM_APP_ID') or INSTAGRAM,
                instagram_app_name='Your Instagram app', login_flow=cfg.get('INSTAGRAM_LOGIN_FLOW') or 'instagram',
                account_id=cfg.get('INSTAGRAM_ACCOUNT_ID') or ACCOUNT,
                composio_profile_id='example_profile_id', callback_url=CALLBACK,
                secret_label='Instagram Login app secret (not parent Meta app secret)',
                secret_presence=dict(app_secret=bool(cfg.get('META_APP_SECRET')), access_token=bool(cfg.get('INSTAGRAM_ACCESS_TOKEN')), verify_token=bool(verification_token(cfg))),
                readiness=dict(authorization=next(row['status'] for row in checks if row['key'] == 'authorization'), webhook=next(row['status'] for row in checks if row['key'] == 'challenge'), delivery='verified' if next(row['status'] for row in checks if row['key'] == 'delivery') == 'verified' else 'not_verified'),
                validation_scope='local_only', app_secret_association_verified=False,
                checks=checks, credentials_url=f'https://developers.facebook.com/apps/{PARENT}/',
                connect_supported=False, connect_blocker='This deployment uses manual Instagram Login credentials. No OAuth redirect/exchange handler is deployed; do not use a fabricated Connect link.',
                consumers_paused_required=True)


def validate(body):
    if not isinstance(body, dict) or set(body) - set(FIELDS):
        raise ValueError('Unsupported setup fields')
    for key, value in body.items():
        if not isinstance(value, str) or len(value) > 8192 or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError('Invalid setup field')
        if value != value.strip():
            raise ValueError('Remove surrounding whitespace')
    expected = dict(parent_app_id=PARENT, instagram_app_id=INSTAGRAM, login_flow='instagram', account_id=ACCOUNT)
    for key, value in expected.items():
        if key in body and body[key] != value:
            raise ValueError('Unsupported account, app identifier, or login flow')
    return body


@contextmanager
def locked(directory):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    fd = os.open(directory / 'meta-setup.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def atomic_write(path, text):
    fd, temporary = tempfile.mkstemp(prefix='.meta-setup-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as target:
            os.fchmod(target.fileno(), 0o600)
            target.write(text)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save(directory, body, store):
    body = validate(body)
    directory = Path(directory)
    with locked(directory):
        cfg = read_config(directory)
        # Pause first; a partial failure remains fail-closed. No send/probe occurs.
        store.control('pause_dms', actor='integration_setup')
        store.control('pause_posts', actor='integration_setup')
        atomic_write(directory / 'meta-verified.json', json.dumps(dict(validated=False, intended_account_verified=False, app_secret_verified=False, account_ids=[], conversation_ids={}, reason='owner_setup_saved_requires_independent_evidence')))
        defaults = dict(parent_app_id=PARENT, instagram_app_id=INSTAGRAM, login_flow='instagram', account_id=ACCOUNT)
        for key, value in {**defaults, **body}.items():
            if key not in ('app_secret', 'access_token', 'verify_token') or value:
                cfg[FIELDS[key]] = value
        # dotenv single-quote escaping preserves unknown existing entries too.
        lines = []
        for key, value in cfg.items():
            if not key.replace('_', '').isalnum() or not key.isascii():
                raise ValueError('Invalid stored configuration key')
            if value is not None:
                escaped = value.replace('\\', '\\\\').replace("'", "\\'")
                lines.append(key + "='" + escaped + "'\n")
        atomic_write(directory / 'meta.env', ''.join(lines))
        atomic_write(directory / 'setup-readiness.json', '{}')
        store.update_integration('meta', dict(healthy=False, code='owner_setup_requires_verification', validation_scope='local_only'))
        return metadata(directory)
