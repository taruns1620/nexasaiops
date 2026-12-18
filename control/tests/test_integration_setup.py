"""Synthetic credentials only. No network and no production writes."""
import hashlib
import hmac
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api import create_app
from test_support import Store
from integration_setup import read_config, PARENT, INSTAGRAM, ACCOUNT

class SetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'control.sqlite3')
        (self.root / 'meta.env').write_text("META_APP_SECRET='old-secret'\nINSTAGRAM_ACCESS_TOKEN='old-access'\nINSTAGRAM_WEBHOOK_VERIFY_TOKEN='old-verify'\nEXTRA='keep'\n")
        self.client = TestClient(create_app(self.store, dict(app_secret='old-secret', validated=True, account_ids=[ACCOUNT]), allowed_origins=['https://test.here.now']))
        self.auth = {'Authorization': 'Bearer ' + self.store.exchange_code(self.store.issue_code('123456789'))}

    def test_readiness_summary_reflects_current_check_evidence(self):
        (self.root / 'setup-readiness.json').write_text(json.dumps({'authorization': {'status':'verified','last_checked_at':'2026-11-13T13:27:39Z','detail':'New token identity verified'}}))
        data = self.client.get('/integrations/setup', headers=self.auth).json()
        self.assertEqual(data['readiness']['authorization'], 'verified')
        self.assertEqual(data['readiness']['delivery'], 'not_verified')

    def test_separate_checks_are_nonsecret_and_not_assumed_verified(self):
        data = self.client.get('/integrations/setup', headers=self.auth).json()
        self.assertEqual({r['key'] for r in data['checks']}, {'authorization', 'challenge', 'signature', 'messages_subscription', 'delivery', 'reply_eligibility'})
        self.assertTrue(all('last_checked_at' in r and r['status'] != 'verified' for r in data['checks']))
        self.assertFalse(data['connect_supported'])
        self.assertIn(PARENT, data['credentials_url'])

    def test_verify_token_is_never_returned_to_browser(self):
        response = self.client.post('/integrations/verify-token', headers=self.auth)
        self.assertNotIn('old-verify', response.text)
        self.assertEqual(response.json()['retrieval_command'], 'docker compose exec app python control/webhook_operator.py --show-verification-token')

    def test_auth_cors_no_store_and_explicit_reveal(self):
        for method, path in [('get','/integrations/setup'),('post','/integrations/setup'),('post','/integrations/verify-token')]:
            response = getattr(self.client, method)(path)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers['cache-control'], 'no-store')
        response = self.client.get('/integrations/setup', headers=self.auth)
        data = response.json()
        self.assertEqual((data['parent_app_id'], data['instagram_app_id']), (PARENT, INSTAGRAM))
        self.assertNotIn('old-secret', response.text)
        self.assertNotIn('old-access', response.text)
        self.assertNotIn('old-verify', response.text)
        self.assertIn('retrieval_command', self.client.post('/integrations/verify-token', headers=self.auth).json())
        self.assertEqual(self.client.post('/integrations/verify-token', headers=dict(self.auth, Origin='https://evil.example')).status_code, 403)

    def test_save_preserves_blanks_invalidates_proof_pauses_and_live_receiver(self):
        (self.root / 'meta-verified.json').write_text('{"validated":true}')
        body = dict(parent_app_id=PARENT, instagram_app_id=INSTAGRAM, login_flow='instagram', account_id=ACCOUNT, app_secret='', access_token='', verify_token='')
        response = self.client.post('/integrations/setup', headers=self.auth, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        cfg = read_config(self.root)
        self.assertEqual(cfg['META_APP_SECRET'], 'old-secret')
        self.assertEqual(cfg['INSTAGRAM_ACCESS_TOKEN'], 'old-access')
        self.assertEqual(cfg['EXTRA'], 'keep')
        self.assertEqual((self.root / 'meta.env').stat().st_mode & 0o777, 0o600)
        self.assertFalse(json.loads((self.root / 'meta-verified.json').read_text())['validated'])
        self.assertEqual(self.store.status()['controls'], dict(dm_paused=True, posts_paused=True))
        raw = b'{"object":"instagram","entry":[]}'
        sig = 'sha256=' + hmac.new(b'old-secret', raw, hashlib.sha256).hexdigest()
        self.assertEqual(self.client.post('/webhook', content=raw, headers={'X-Hub-Signature-256':sig}).status_code, 503)

    def test_replacement_roundtrip_and_challenge(self):
        value = "synthetic'quote\\slash$VALUE"
        response = self.client.post('/integrations/setup', headers=self.auth, json=dict(app_secret=value, verify_token='new-verify'))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(read_config(self.root)['META_APP_SECRET'], value)
        challenge = self.client.get('/webhook', params={'hub.mode':'subscribe','hub.verify_token':'new-verify','hub.challenge':'123'})
        self.assertEqual(challenge.text, '123')

    def test_rejects_bad_input_without_echo_or_mutation(self):
        before = (self.root / 'meta.env').read_bytes()
        for body in [dict(parent_app_id=INSTAGRAM), dict(login_flow='facebook'), dict(account_id='44444444444444444'), dict(app_secret={'nested':'do-not-echo'}), dict(app_secret='do-not-echo\n'), dict(unknown='do-not-echo')]:
            response = self.client.post('/integrations/setup', headers=self.auth, json=body)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn('do-not-echo', response.text)
        self.assertEqual(before, (self.root / 'meta.env').read_bytes())
        response = self.client.post('/integrations/setup', headers=self.auth, content=b'x'*32769)
        self.assertEqual(response.status_code, 413)

    def test_missing_verify_token_is_not_generated_or_exposed(self):
        (self.root / 'meta.env').write_text('')
        self.assertEqual(self.client.post('/integrations/verify-token', headers=self.auth).status_code, 409)

    def test_save_with_quarantine_empty_signed_payload_is_receipt_only(self):
        (self.root / 'webhook-staging.json').write_text(json.dumps(dict(enabled=True, receipt_only=True, owner_attested_app_id=INSTAGRAM, account_ids=[ACCOUNT])))
        self.assertEqual(self.client.post('/integrations/setup', headers=self.auth, json={}).status_code, 200)
        raw = b'{"object":"instagram","entry":[]}'
        sig = 'sha256=' + hmac.new(b'old-secret', raw, hashlib.sha256).hexdigest()
        with patch.object(self.store, 'ingest', side_effect=AssertionError('must not ingest')):
            self.assertEqual(self.client.post('/webhook', content=raw, headers={'X-Hub-Signature-256':sig}).status_code, 200)
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.store.status()['usage']['ai_calls'], 0)

if __name__ == '__main__': unittest.main()
