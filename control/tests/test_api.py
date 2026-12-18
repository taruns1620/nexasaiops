import hashlib
import hmac
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_support import Store

ORIGIN = 'https://nexas-test.here.now'


class APITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'control.sqlite3')

    def client(self, **kwargs):
        from api import create_app
        return TestClient(create_app(store=self.store, allowed_origins=[ORIGIN], **kwargs))

    def auth(self, client):
        response = client.post('/session', json={'code': self.store.issue_code(123456789)}, headers={'Origin': ORIGIN})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['expires_in'], 3600)
        return {'Authorization': 'Bearer ' + response.json()['token'], 'Origin': ORIGIN}

    def test_session_private_state_controls_and_logout(self):
        client = self.client()
        public = client.get('/health')
        self.assertEqual(public.json(), {'ok': True})
        self.assertEqual(public.headers['cache-control'], 'no-store')
        self.assertEqual(client.get('/state').status_code, 401)
        self.assertEqual(client.post('/control', json={'action': 'pause_dms'}).status_code, 401)
        self.assertEqual(client.post('/session', json={'code': 'wrong'}).status_code, 401)
        auth = self.auth(client)
        self.assertEqual(client.get('/state', headers=auth).status_code, 200)
        response = client.post('/control', json={'action': 'pause_dms'}, headers=auth)
        self.assertTrue(response.json()['controls']['dm_paused'])
        self.assertEqual(client.post('/control', json={'action': 'not-valid'}, headers=auth).status_code, 400)
        self.assertEqual(client.post('/logout', headers=auth).json(), {'ok': True})
        self.assertEqual(client.get('/state', headers=auth).status_code, 401)
        self.assertEqual(client.get('/docs').status_code, 404)

    def test_exact_origin_cors_preflight_and_cross_origin_mutation_denial(self):
        client = self.client()
        auth = self.auth(client)
        preflight = client.options('/control', headers={'Origin': ORIGIN, 'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'authorization,content-type'})
        self.assertEqual(preflight.status_code, 200)
        self.assertEqual(preflight.headers['access-control-allow-origin'], ORIGIN)
        self.assertEqual(preflight.headers['cache-control'], 'no-store')
        for evil in ('https://evil.example', ORIGIN + '.evil.example', 'null', ORIGIN + '/'):
            response = client.post('/control', json={'action': 'pause_posts'}, headers=dict(auth, Origin=evil))
            self.assertEqual(response.status_code, 403)
            self.assertNotIn('access-control-allow-origin', response.headers)
        self.assertFalse(self.store.status()['controls']['posts_paused'])
        allowed = client.get('/state', headers=auth)
        self.assertEqual(allowed.headers['access-control-allow-origin'], ORIGIN)
        from api import create_app
        for origin in ('*', 'http://insecure.example', 'https://example.com/path', 'null'):
            with self.assertRaises(ValueError):
                create_app(self.store, allowed_origins=[origin])

    def test_webhook_verification_and_strict_raw_signature_rejection(self):
        config = {'app_secret': 'synthetic-secret', 'verify_token': 'synthetic-verify', 'validated': True, 'account_ids': ['account1']}
        client = self.client(meta_config=config)
        params = {'hub.mode': 'subscribe', 'hub.verify_token': 'synthetic-verify', 'hub.challenge': '123456'}
        self.assertEqual(client.get('/webhook', params=params).text, '123456')
        self.assertEqual(client.get('/webhook', params=dict(params, **{'hub.verify_token': 'wrong'})).status_code, 403)
        raw = b'{"object":"instagram","entry":[]}'
        for signature in (None, 'sha256=wrong', 'sha1=123', 'sha256=' + '0'*64):
            headers = {'Content-Type': 'application/json'}
            if signature:
                headers['X-Hub-Signature-256'] = signature
            response = client.post('/webhook', content=raw, headers=headers)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.headers['cache-control'], 'no-store')
        signed = 'sha256=' + hmac.new(b'synthetic-secret', raw, hashlib.sha256).hexdigest()
        self.assertEqual(client.post('/webhook', content=raw, headers={'X-Hub-Signature-256': signed}).status_code, 200)
        self.assertEqual(client.post('/webhook', content=raw + b' ', headers={'X-Hub-Signature-256': signed}).status_code, 403)
        self.assertEqual(self.store.status()['conversations'], [])
        unconfigured = self.client(meta_config={})
        self.assertEqual(unconfigured.get('/webhook', params=params).status_code, 503)

    def test_signed_allowlisted_webhook_ingests_durably_deduplicates_and_skips_echo(self):
        config = {'app_secret': 'synthetic-secret', 'validated': True, 'account_ids': ['account1'], 'conversation_ids': {'person1': 'actual-thread'}}
        client = self.client(meta_config=config)
        message = {'sender': {'id': 'person1'}, 'recipient': {'id': 'account1'}, 'timestamp': int(time.time()*1000), 'message': {'mid': 'meta-message', 'text': 'Help with my website'}}
        payload = {'object': 'instagram', 'entry': [{'id': 'account1', 'messaging': [message]}]}
        def post(body, target=client):
            raw = json.dumps(body).encode()
            signed = 'sha256=' + hmac.new(b'synthetic-secret', raw, hashlib.sha256).hexdigest()
            return target.post('/webhook', content=raw, headers={'X-Hub-Signature-256': signed})
        self.assertEqual(post(payload).status_code, 200)
        self.assertEqual(post(payload).status_code, 200)
        self.assertEqual(len(self.store.history('actual-thread')), 1)
        claim = Store(self.store.db_path).claim()
        self.assertEqual((claim['id'],claim['participant_id'],claim['source']), ('meta-message','person1','meta_webhook'))
        echo = dict(message, sender={'id': 'account1'}, recipient={'id': 'person1'}, message={'mid': 'echo', 'text': 'outbound', 'is_echo': True})
        self.assertEqual(post({'object':'instagram','entry':[{'id':'account1','messaging':[echo]}]}).status_code, 200)
        self.assertEqual(len(self.store.history('actual-thread')), 1)
        for invalid in ({'object':'page','entry':[]}, {'object':'instagram','entry':[{'id':'other-account','messaging':[message]}]}, {'object':'instagram','entry':[{'id':'account1','messaging':[dict(message,recipient={'id':'other'})]}]}):
            self.assertIn(post(invalid).status_code, (400,403))
        unvalidated = self.client(meta_config=dict(config, validated=False))
        self.assertEqual(post(payload, unvalidated).status_code, 503)
        self.assertEqual(self.store.status()['usage']['ai_calls'], 0)

    def test_payload_size_limit_malformed_payload_and_storage_failure_fail_closed(self):
        config = {'app_secret': 'synthetic-secret', 'validated': True, 'account_ids': ['account1']}
        client = self.client(meta_config=config)
        huge = b'x' * (1024*1024 + 1)
        signed = 'sha256=' + hmac.new(b'synthetic-secret', huge, hashlib.sha256).hexdigest()
        self.assertEqual(client.post('/webhook', content=huge, headers={'X-Hub-Signature-256':signed}).status_code, 413)
        raw = b'not json'
        signed = 'sha256=' + hmac.new(b'synthetic-secret', raw, hashlib.sha256).hexdigest()
        self.assertEqual(client.post('/webhook', content=raw, headers={'X-Hub-Signature-256':signed}).status_code, 400)
        auth = self.auth(client)
        from unittest.mock import patch
        with patch.object(self.store, 'status', side_effect=RuntimeError('sensitive backend diagnostic')):
            response = client.get('/state', headers=auth)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertNotIn('sensitive', response.text)

    def test_default_meta_loading_requires_private_validation_proof(self):
        from unittest.mock import patch
        import api
        private = Path(self.tmp.name) / 'meta-private'
        private.mkdir()
        (private / 'meta.env').write_text('META_APP_SECRET=synthetic-secret\nMETA_VERIFY_TOKEN=synthetic-verify\nINSTAGRAM_ACCOUNT_ID=not-validated\n')
        with patch.object(api, 'PRIVATE_DIR', private):
            self.assertFalse(api._load_meta_config()['validated'])
            proof = dict(validated=True,intended_account_verified=True,app_secret_verified=True,account_ids=['mapped-entry-account'])
            (private / 'meta-verified.json').write_text(json.dumps(proof))
            loaded = api._load_meta_config()
            self.assertTrue(loaded['validated'])
            self.assertEqual(loaded['account_ids'], ['mapped-entry-account'])
            self.assertEqual(loaded['verify_token'], 'synthetic-verify')
            (private / 'meta-verified.json').write_text('invalid')
            self.assertFalse(api._load_meta_config()['validated'])

    def test_webhook_resolves_existing_threads_and_holds_unknown_participants(self):
        config = {'app_secret':'synthetic-secret','validated':True,'account_ids':['account1']}
        self.store.record_history('real-thread','person1',None,[])
        client = self.client(meta_config=config)
        def post(participant, mid):
            raw = json.dumps({'object':'instagram','entry':[{'id':'account1','messaging':[{'sender':{'id':participant},'recipient':{'id':'account1'},'timestamp':time.time()*1000,'message':{'mid':mid,'text':'question'}}]}]}).encode()
            return client.post('/webhook',content=raw,headers={'X-Hub-Signature-256':'sha256='+hmac.new(b'synthetic-secret',raw,hashlib.sha256).hexdigest()})
        self.assertEqual(post('person1','known').status_code, 200)
        self.assertEqual(post('unknown','unknown-mid').status_code, 200)
        self.assertEqual(self.store.claim()['conversation_id'], 'real-thread')
        self.assertIsNone(self.store.claim())
        pending = [c for c in self.store.status()['conversations'] if c['participant_id']=='unknown'][0]
        self.assertEqual(pending['messages'][0]['status'], 'awaiting_resolution')
        uppercase = self.client(meta_config={'META_APP_SECRET':'synthetic-secret','META_VERIFY_TOKEN':'synthetic-verify','INSTAGRAM_ACCOUNT_ID':'unverified'})
        params = {'hub.mode':'subscribe','hub.verify_token':'synthetic-verify','hub.challenge':'ok'}
        self.assertEqual(uppercase.get('/webhook',params=params).text,'ok')


if __name__ == '__main__':
    unittest.main()
