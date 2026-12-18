import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'private' / 'control.sqlite3'
        self.addCleanup(self.tmp.cleanup)

    def store(self, **kwargs):
        from test_support import Store
        return Store(db_path=self.db, **kwargs)

    def event(self, id='m1', conversation='c1', **kwargs):
        return dict(id=id, conversation_id=conversation, participant_id='p1',
                    username='prospect', text='Hello', created_at=time.time(),
                    is_echo=False, source='test', **kwargs)

    def test_private_durable_status_and_manual_controls(self):
        store = self.store()
        initial = store.status()
        self.assertEqual(initial['controls'], {'dm_paused': False, 'posts_paused': False})
        self.assertEqual(initial['usage'], dict(ai_calls=0, input_tokens=0, output_tokens=0, cost=None))
        for key in ('conversations', 'leads', 'queue', 'alerts', 'integrations'):
            self.assertEqual(initial[key], [])
        for key in ('last_dm', 'last_reply', 'last_error'):
            self.assertIsNone(initial[key])
        store.control('pause_dms', actor='owner')
        store.control('pause_posts', actor='owner')
        self.assertEqual(self.store().status()['controls'], {'dm_paused': True, 'posts_paused': True})
        store.control('resume_dms')
        self.assertFalse(store.status()['controls']['dm_paused'])
        store.control('resume_posts')
        self.assertFalse(store.status()['controls']['posts_paused'])
        with self.assertRaises(ValueError):
            store.control('arbitrary')
        with self.assertRaises(ValueError):
            store.control('takeover')
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
            self.assertEqual(conn.execute('SELECT count(*) FROM audit').fetchone()[0], 4)
        if os.name == 'posix':
            self.assertEqual(os.stat(self.db).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(self.db.parent).st_mode & 0o777, 0o700)
        json.dumps(store.status())

    def test_owner_one_time_login_expiry_rate_limit_and_hashed_storage(self):
        from core import AuthError, RateLimitError
        now = [1000.0]
        store = self.store(clock=lambda: now[0])
        with self.assertRaises(AuthError):
            store.issue_code('someone_else')
        code = store.issue_code(123456789)
        token = self.store(clock=lambda: now[0]).exchange_code(code)
        self.assertTrue(store.verify_token(token))
        with self.assertRaises(AuthError):
            store.exchange_code(code)
        self.assertNotIn(code.encode(), self.db.read_bytes())
        self.assertNotIn(token.encode(), self.db.read_bytes())
        store.revoke_token(token)
        self.assertFalse(store.verify_token(token))
        code2 = store.issue_code('123456789')
        now[0] += 301
        with self.assertRaises(AuthError):
            store.exchange_code(code2)
        token2 = store.exchange_code(store.issue_code(123456789))
        now[0] += 3601
        self.assertFalse(store.verify_token(token2))
        for _ in range(5):
            with self.assertRaises(AuthError):
                store.exchange_code('incorrect-code')
        with self.assertRaises(RateLimitError):
            store.exchange_code(store.issue_code(123456789))
        now[0] += 301
        self.assertTrue(store.verify_token(store.exchange_code(store.issue_code(123456789))))

    def test_durable_ingest_dedup_echo_and_history(self):
        store = self.store()
        event = self.event()
        self.assertTrue(store.ingest(event))
        self.assertFalse(self.store().ingest(event))
        echo = self.event('echo')
        echo['is_echo'] = True
        self.assertFalse(store.ingest(echo))
        self.assertFalse(store.ingest(echo))
        history = self.store().history('c1')
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0], dict(id='m1', direction='inbound', text='Hello', created_at=event['created_at'], status='pending'))
        state = store.status()
        conv = state['conversations'][0]
        self.assertEqual((conv['id'], conv['participant_id'], conv['username'], conv['takeover']), ('c1', 'p1', 'prospect', False))
        self.assertEqual(conv['messages'], history)
        self.assertEqual(state['last_dm']['id'], 'm1')
        with self.assertRaises(ValueError):
            store.ingest(dict(event, id='bad', source=None))
        with self.assertRaises(ValueError):
            store.ingest(dict(event, id='future', created_at=time.time()+1000))

    def test_claim_controls_serialization_complete_history_and_usage(self):
        store = self.store()
        store.ingest(self.event())
        store.ingest(self.event('m2'))
        store.control('pause_dms')
        self.assertIsNone(store.claim())
        store.control('resume_dms')
        store.control('takeover', 'c1', actor='telegram')
        self.assertTrue(store.status()['conversations'][0]['takeover'])
        self.assertIsNone(store.claim())
        store.control('release', 'c1')
        claimed = store.claim()
        self.assertEqual(claimed['id'], 'm1')
        self.assertEqual(claimed['attempts'], 1)
        self.assertIsNone(self.store().claim())
        store.complete('m1', reply_id='r1', text='Welcome', usage={'ai_calls': 1, 'input_tokens': 30, 'output_tokens': 12})
        store.complete('m1', reply_id='r1', text='Welcome', usage={'ai_calls': 1, 'input_tokens': 30, 'output_tokens': 12})
        self.assertEqual(store.claim()['id'], 'm2')
        self.assertEqual([m['direction'] for m in store.history('c1')], ['inbound', 'inbound', 'outbound'])
        self.assertEqual(self.store().status()['usage'], dict(ai_calls=1, input_tokens=30, output_tokens=12, cost=None))
        self.assertEqual(store.status()['last_reply']['id'], 'r1')
        with self.assertRaises(ValueError):
            store.complete('does-not-exist')
        with self.assertRaises(ValueError):
            store.control('takeover', 'does-not-exist')

    def test_retry_is_bounded_backed_off_and_failure_alert_is_deduplicated(self):
        now = [time.time()]
        store = self.store(clock=lambda: now[0])
        store.ingest(self.event())
        for attempt in range(1, 4):
            self.assertEqual(store.claim()['attempts'], attempt)
            store.fail('m1', 'temporary_transport')
            self.assertIsNone(store.claim())
            now[0] += 61
        self.assertIsNone(self.store(clock=lambda: now[0]).claim())
        self.assertEqual(store.history('c1')[0]['status'], 'failed')
        self.assertEqual(store.status()['last_error']['code'], 'temporary_transport')
        store.add_alert('temporary_transport', 'blocked', 'c1')
        store.add_alert('temporary_transport', 'blocked again', 'c1')
        alerts = store.status()['alerts']
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]['detail'], 'blocked again')

    def test_uncertain_and_abandoned_claims_never_retry_and_stale_events_expire(self):
        now = [time.time()]
        store = self.store(clock=lambda: now[0])
        store.ingest(self.event())
        store.claim()
        store.fail('m1', 'ambiguous_send', uncertain=True)
        store.ingest(self.event('followup'))
        self.assertIsNone(self.store(clock=lambda: now[0]).claim())
        self.assertEqual(store.uncertain_events()[0]['id'], 'm1')
        store.ingest(self.event('crash', conversation='c2'))
        self.assertEqual(store.claim()['id'], 'crash')
        now[0] += 601
        self.assertIsNone(self.store(clock=lambda: now[0]).claim())
        self.assertEqual({e['id'] for e in store.uncertain_events()}, {'m1', 'crash'})
        stale = self.event('stale', conversation='c3')
        stale['created_at'] = now[0] - 86401
        store.ingest(stale)
        self.assertIsNone(store.claim())
        self.assertEqual(store.history('c3')[0]['status'], 'expired')

    def test_send_claim_rechecks_controls_and_survives_crash_without_resend(self):
        now = [time.time()]
        store = self.store(clock=lambda: now[0])
        store.ingest(self.event())
        store.claim()
        store.control('pause_dms')
        self.assertFalse(store.prepare_send('m1', 'hello'))
        store.control('resume_dms')
        store.control('takeover', 'c1')
        self.assertFalse(store.prepare_send('m1', 'hello'))
        store.control('release', 'c1')
        self.assertTrue(store.prepare_send('m1', 'hello'))
        self.assertFalse(self.store(clock=lambda: now[0]).prepare_send('m1', 'hello'))
        now[0] += 601
        self.assertIsNone(store.claim())
        event = store.uncertain_events()[0]
        self.assertEqual(event['reply_text'], 'hello')
        self.assertIsNotNone(event['send_claimed_at'])
        store.complete('m1', reply_id='verified-reply', text='hello', status='sent')
        self.assertEqual(store.history('c1')[0]['status'], 'sent')
        self.assertEqual(store.uncertain_events(), [])
        store.ingest(self.event('m2'))
        store.claim()
        store.prepare_send('m2', 'next')
        store.fail('m2', 'timeout', uncertain=False)
        now[0] += 1000
        self.assertIsNone(store.claim())
        self.assertEqual(store.uncertain_events()[0]['id'], 'm2')

    def test_pre_dispatch_usage_and_escalation_are_durable_without_send(self):
        store = self.store()
        store.record_usage(ai_calls=1)
        store.record_usage(input_tokens=13, output_tokens=4)
        with self.assertRaises(ValueError):
            store.record_usage(ai_calls=-1)
        store.ingest(self.event())
        store.claim()
        store.escalate('m1', 'Owner judgement required')
        state = self.store().status()
        self.assertEqual(state['usage'], dict(ai_calls=1,input_tokens=13,output_tokens=4,cost=None))
        self.assertTrue(state['conversations'][0]['takeover'])
        self.assertEqual(state['conversations'][0]['messages'][0]['status'], 'escalated')
        self.assertEqual(state['alerts'][0]['code'], 'human_escalation')
        self.assertIsNone(state['last_reply'])
        self.assertIsNone(store.claim())
        self.assertFalse(store.prepare_send('m1', 'unapproved'))
        store.control('release', 'c1')
        store.ingest(self.event('m2'))
        store.claim()
        store.complete('m2')
        self.assertIsNone(store.status()['last_reply'])

    def test_queue_and_integration_health_remain_separate_from_manual_pause(self):
        store = self.store()
        store.set_queue([{'id': 'post1', 'status': 'approved'}])
        store.update_integration('meta', {'healthy': False, 'code': 'auth_required'})
        store.control('pause_dms')
        store.control('resume_dms')
        state = self.store().status()
        self.assertEqual(state['queue'], [{'id': 'post1', 'status': 'approved'}])
        self.assertEqual(state['integrations'][0]['name'], 'meta')
        self.assertFalse(state['integrations'][0]['healthy'])
        self.assertFalse(state['controls']['dm_paused'])
        with self.assertRaises(ValueError):
            store.update_integration('meta', {'access_token': 'do-not-store'})
        store.set_queue([])
        self.assertEqual(store.status()['queue'], [])

    def test_authentic_history_hydration_deduplicates_without_enqueue(self):
        store = self.store()
        inbound = dict(id='old-in', direction='inbound', text='Previous question', created_at=time.time()-20, status='received')
        outbound = dict(id='old-out', direction='outbound', text='Real response', created_at=time.time()-10, status='sent')
        store.record_history('c1', 'p1', 'prospect', [inbound, outbound])
        store.record_history('c1', 'p1', 'prospect', [inbound, outbound])
        self.assertEqual(store.history('c1'), [inbound, outbound])
        self.assertIsNone(store.claim())
        store.ingest(self.event('new'))
        store.record_history('c1', 'p1', 'prospect', [dict(inbound, id='new', text='Hello')])
        self.assertEqual(store.claim()['id'], 'new')
        self.assertEqual(len(store.history('c1')), 3)
        with self.assertRaises(ValueError):
            store.record_history('c1', 'different-person', None, [inbound])
        with self.assertRaises(ValueError):
            store.ingest(dict(self.event('bad-identity'), participant_id='different-person'))

    def test_hydrate_then_ingest_latest_message_remains_claimable(self):
        store = self.store()
        event = self.event()
        store.record_history('c1','p1','prospect',[dict(id='m1',direction='inbound',text='Hello',created_at=event['created_at'],status='received')])
        self.assertTrue(store.ingest(event))
        self.assertEqual(store.claim()['id'], 'm1')
        self.assertEqual(len(store.history('c1')), 1)
        store.control('takeover', 'c1')
        self.assertIn('human_takeover', [a['code'] for a in store.status()['alerts']])

    def test_parallel_connections_deduplicate_and_claim_once(self):
        from concurrent.futures import ThreadPoolExecutor
        store = self.store()
        event = self.event()
        with ThreadPoolExecutor(max_workers=8) as pool:
            ingested = list(pool.map(lambda _: store.ingest(event), range(16)))
            claims = list(pool.map(lambda _: store.claim(), range(16)))
        self.assertEqual(sum(ingested), 1)
        self.assertEqual(len([c for c in claims if c]), 1)
        with ThreadPoolExecutor(max_workers=8) as pool:
            sends = list(pool.map(lambda _: store.prepare_send('m1', 'Only once'), range(16)))
        self.assertEqual(sum(sends), 1)
        with store._db() as db:
            self.assertEqual(db.execute('PRAGMA synchronous').fetchone()[0], 2)
            for suffix in ('', '-wal', '-shm'):
                path = Path(str(self.db) + suffix)
                if path.exists():
                    if os.name == 'posix':
                        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_unresolved_webhook_rebinds_same_id_only_to_matching_canonical_participant(self):
        store = self.store()
        unknown = dict(self.event(), conversation_id='unresolved:instagram:a:p1', source='meta_webhook', awaiting_resolution=True)
        self.assertTrue(store.ingest(unknown))
        self.assertIsNone(store.claim())
        self.assertEqual(store.history(unknown['conversation_id'])[0]['status'], 'awaiting_resolution')
        with self.assertRaises(ValueError):
            store.ingest(dict(self.event(), participant_id='imposter'))
        self.assertTrue(store.ingest(self.event()))
        self.assertEqual(store.claim()['conversation_id'], 'c1')
        self.assertEqual(store.history(unknown['conversation_id']), [])
        self.assertEqual(store.resolve_conversation('p1'), 'c1')
        self.assertFalse(store.ingest(unknown))
        self.assertEqual(len(store.status()['conversations']), 1)

    def test_resolution_preserves_takeover_and_completion_accepts_real_hydrated_reply(self):
        store = self.store()
        event = self.event()
        unknown = dict(event,conversation_id='unresolved:instagram:a:p1',source='meta_webhook',awaiting_resolution=True)
        store.ingest(unknown)
        store.control('takeover',unknown['conversation_id'])
        store.ingest(event)
        self.assertIsNone(store.claim())
        self.assertTrue(store.status()['conversations'][0]['takeover'])
        store.control('release','c1')
        store.claim()
        store.prepare_send('m1','verified')
        store.record_history('c1','p1','prospect',[dict(id='real-reply',direction='outbound',text='verified',created_at=time.time(),status='sent')])
        store.complete('m1','real-reply','verified')
        self.assertEqual(len(store.history('c1')),2)


if __name__ == '__main__':
    unittest.main()
