"""Synthetic local signatures only: these tests are NOT Meta delivery evidence."""
import hashlib
import hmac
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api import create_app
from test_support import Store

ACCOUNT = '11111111111111111'
APP = '2222222222222222'


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'control.sqlite3')
        self.config = {'enabled': True, 'receipt_only': True, 'owner_attested_app_id': APP,
                       'account_ids': [ACCOUNT]}
        (self.root / 'webhook-staging.json').write_text(json.dumps(self.config))
        self.meta = {'app_secret': 'synthetic-secret', 'validated': False}

    def client(self):
        return TestClient(create_app(self.store, self.meta, allowed_origins=[]))

    def payload(self, mid='synthetic-local-mid', echo=False):
        item = {'sender': {'id': ACCOUNT if echo else 'synthetic-person'},
                'recipient': {'id': 'synthetic-person' if echo else ACCOUNT},
                'message': {'mid': mid, 'text': 'private synthetic test', 'is_echo': echo}}
        return {'object': 'instagram', 'entry': [{'id': ACCOUNT, 'messaging': [item]}]}

    def post(self, body, client=None, signed=True):
        raw = json.dumps(body).encode()
        headers = {'X-Hub-Signature-256': 'sha256=' + hmac.new(b'synthetic-secret', raw, hashlib.sha256).hexdigest()} if signed else {}
        return (client or self.client()).post('/webhook', content=raw, headers=headers)

    def rows(self, table):
        with closing(sqlite3.connect(self.store.db_path)) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute('SELECT * FROM ' + table)]

    def test_empty_quarantine_metadata_has_contract_timestamp(self):
        client = self.client()
        token = self.store.exchange_code(self.store.issue_code(123456789))
        state = client.get('/state', headers={'Authorization': 'Bearer ' + token}).json()
        row = next(r for r in state['integrations'] if r['name'] == 'webhook_quarantine')
        self.assertIsInstance(row['updated_at'], (int, float))
        self.assertIsNone(row['last_receipt_at'])
        self.assertEqual(row['receipt_count'], 0)

    def test_receipt_durable_deduplicated_without_ingest_or_ai(self):
        with patch.object(self.store, 'ingest', side_effect=AssertionError('must not ingest')), patch.object(self.store, 'claim', side_effect=AssertionError('must not claim')):
            self.assertEqual(self.post(self.payload()).status_code, 200)
            self.assertEqual(self.post(self.payload(), self.client()).status_code, 200)
        receipts = self.rows('webhook_quarantine_receipts')
        messages = self.rows('webhook_quarantine_messages')
        self.assertEqual(len(receipts), 1)
        self.assertEqual(len(messages), 1)
        self.assertEqual(json.loads(receipts[0]['payload']), self.payload())
        self.assertEqual(receipts[0]['provenance'], 'signed_unverified_quarantine')
        self.assertEqual(messages[0]['message_id'], 'synthetic-local-mid')
        restarted = Store(self.store.db_path)
        self.assertIsNone(restarted.claim())
        self.assertEqual(restarted.status()['usage']['ai_calls'], 0)
        self.assertEqual(restarted.status()['conversations'], [])
        self.assertEqual(self.rows('events'), [])
        self.assertEqual(self.rows('messages'), [])

    def test_echo_metadata_safe_counts_and_no_incoming_work(self):
        client = self.client()
        self.assertEqual(self.post(self.payload(mid='echo-mid', echo=True), client).status_code, 200)
        self.assertEqual(self.post(self.payload(mid='echo-mid', echo=True), client).status_code, 200)
        self.assertEqual(self.post(self.payload(), client).status_code, 200)
        token = self.store.exchange_code(self.store.issue_code(123456789))
        self.assertEqual(client.get('/state').status_code, 401)
        status = client.get('/state', headers={'Authorization': 'Bearer ' + token}).json()
        integration = next((row for row in status['integrations'] if row['name'] == 'webhook_quarantine'), None)
        self.assertIsNotNone(integration)
        self.assertEqual(integration['receipt_count'], 2)
        self.assertEqual(integration['message_count'], 2)
        self.assertEqual(integration['incoming_count'], 1)
        self.assertEqual(integration['echo_count'], 1)
        self.assertTrue(integration['receipt_ready'])
        self.assertTrue(integration['receipt_only'])
        self.assertFalse(integration['healthy'])
        self.assertEqual(integration['code'], 'signed_unverified_quarantine')
        self.assertNotIn('private synthetic test', json.dumps(status))
        self.assertNotIn('synthetic-local-mid', json.dumps(status))
        self.assertNotIn(ACCOUNT, json.dumps(integration))
        self.assertIsNone(self.store.claim())
        self.assertEqual(status['usage']['ai_calls'], 0)
        self.assertEqual(self.rows('events'), [])

    def test_default_disabled_malformed_and_non_receipt_config_keep_503(self):
        path = self.root / 'webhook-staging.json'
        variants = ['not-json', '[]', json.dumps(dict(self.config, enabled=False)),
                    json.dumps(dict(self.config, receipt_only=False)),
                    json.dumps(dict(self.config, account_ids=['wrong'])),
                    json.dumps(dict(self.config, owner_attested_app_id='wrong'))]
        for value in variants:
            path.write_text(value)
            self.assertEqual(self.post(self.payload()).status_code, 503)
        path.unlink()
        self.assertEqual(self.post(self.payload()).status_code, 503)

    def test_validated_path_ignores_staging(self):
        self.meta.update(validated=True, account_ids=[ACCOUNT], conversation_ids={'synthetic-person': 'canonical'})
        body = self.payload()
        body['entry'][0]['messaging'][0]['timestamp'] = self.store.clock() * 1000
        self.assertEqual(self.post(body).status_code, 200)
        self.assertEqual(self.store.claim()['id'], 'synthetic-local-mid')
        with self.assertRaises(sqlite3.OperationalError):
            self.rows('webhook_quarantine_receipts')

    def test_storage_failure_returns_503_not_ack(self):
        client = self.client()
        with patch('webhook_quarantine.Quarantine.persist', side_effect=sqlite3.OperationalError('private detail')):
            response = self.post(self.payload(), client)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn('private detail', response.text)
        self.assertEqual(self.rows('webhook_quarantine_receipts'), [])

    def test_reject_cross_account_envelopes_atomically(self):
        for field in ('entry', 'recipient', 'echo_sender', 'notification_recipient'):
            with self.subTest(field=field):
                body = self.payload(echo=field == 'echo_sender')
                entry = body['entry'][0]
                item = entry['messaging'][0]
                if field == 'entry':
                    entry['id'] = 'wrong'
                elif field == 'echo_sender':
                    item['sender']['id'] = 'wrong'
                else:
                    item['recipient']['id'] = 'wrong'
                    if field == 'notification_recipient':
                        del item['message']
                # Include a valid event first: rejected batches must persist nothing.
                body['entry'].insert(0, self.payload()['entry'][0])
                self.assertEqual(self.post(body).status_code, 403)
        self.assertEqual(self.rows('webhook_quarantine_receipts'), [])

    def test_unsigned_bad_signature_and_wrong_object_never_persist(self):
        client = self.client()
        self.assertEqual(self.post(self.payload(), client, signed=False).status_code, 403)
        self.assertEqual(client.post('/webhook', content=b'{}', headers={'X-Hub-Signature-256': 'sha256=bad'}).status_code, 403)
        self.assertEqual(self.post({'object': 'page', 'entry': []}, client).status_code, 400)
        self.assertEqual(self.rows('webhook_quarantine_receipts'), [])

    def test_malformed_messages_rejected_before_persistence(self):
        for message in ({'text': 'no mid'}, {'mid': ''}, [], {'mid': 'x', 'is_echo': 'true'}):
            with self.subTest(message=message):
                body = self.payload()
                body['entry'][0]['messaging'][0]['message'] = message
                self.assertEqual(self.post(body).status_code, 400)
        self.assertEqual(self.rows('webhook_quarantine_receipts'), [])


if __name__ == '__main__':
    unittest.main()
