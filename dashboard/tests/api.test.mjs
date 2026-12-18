import test from 'node:test';
import assert from 'node:assert/strict';
import { createApi, API_BASE, SESSION_KEY } from '../src/lib/api.ts';

function memoryStorage() {
  const values = new Map();
  return { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) };
}

test('owner code exchanges only at fixed backend; only session bearer is persisted', async () => {
  const storage = memoryStorage();
  const calls = [];
  const api = createApi({ storage, fetch: async (...args) => {
    calls.push(args);
    return Response.json({ token: 'test-session-only', expires_in: 300 });
  }});
  await api.login('one-time-test-code');
  assert.equal(API_BASE, '/api');
  assert.equal(calls[0][0], `${API_BASE}/session`);
  assert.equal(calls[0][1].method, 'POST');
  assert.deepEqual(JSON.parse(calls[0][1].body), { code: 'one-time-test-code' });
  assert.equal(calls[0][1].credentials, 'omit');
  assert.equal(calls[0][1].cache, 'no-store');
  assert.equal(storage.getItem(SESSION_KEY), 'test-session-only');
});

const emptyState = () => ({ controls: { dm_paused: true, posts_paused: true }, conversations: [], leads: [], queue: [], alerts: [], usage: { ai_calls: 0, input_tokens: 0, output_tokens: 0, cost: null }, last_dm: null, last_reply: null, last_error: null, integrations: [] });

test('status contract accepts named integration arrays including a blocked Meta connection', async () => {
  const storage = memoryStorage();
  storage.setItem(SESSION_KEY, 'test-session-only');
  const state = { ...emptyState(), integrations: [{ name: 'meta', healthy: false, code: 'auth_required', updated_at: 0 }] };
  const api = createApi({ storage, fetch: async () => Response.json(state) });
  assert.deepEqual(await api.state(), state);
});

test('authenticated state preserves server records without manufacturing missing data', async () => {
  const storage = memoryStorage();
  storage.setItem(SESSION_KEY, 'test-session-only');
  const state = emptyState();
  const api = createApi({ storage, fetch: async (url, options) => {
    assert.equal(url, `${API_BASE}/state`);
    assert.equal(options.headers.Authorization, 'Bearer test-session-only');
    assert.equal(options.method, 'GET');
    assert.equal(options.cache, 'no-store');
    return Response.json(state);
  }});
  assert.deepEqual(await api.state(), state);
});

for (const status of [401, 403, 429, 500]) {
  test(`HTTP ${status} is visible, no fallback; 401 clears bearer`, async () => {
    const storage = memoryStorage();
    storage.setItem(SESSION_KEY, 'test-session-only');
    let expired = false;
    const api = createApi({ storage, onUnauthorized: () => { expired = true; }, fetch: async () => Response.json({ error: 'server failure' }, { status }) });
    await assert.rejects(api.state(), new RegExp(`HTTP ${status}`));
    assert.equal(storage.getItem(SESSION_KEY), status === 401 ? null : 'test-session-only');
    assert.equal(expired, status === 401);
  });
}

test('network, invalid JSON, malformed state and malformed login responses fail closed', async () => {
  for (const response of [() => { throw new Error('offline'); }, () => new Response('<html>'), () => Response.json({})]) {
    const storage = memoryStorage();
    storage.setItem(SESSION_KEY, 'test-session-only');
    const api = createApi({ storage, fetch: async () => response() });
    await assert.rejects(api.state());
  }
  const storage = memoryStorage();
  const api = createApi({ storage, fetch: async () => Response.json({ token: '', expires_in: 0 }) });
  await assert.rejects(api.login('code'));
  assert.equal(storage.getItem(SESSION_KEY), null);
});

test('unauthenticated state fails before network request', async () => {
  const api = createApi({ storage: memoryStorage(), fetch: async () => { assert.fail('must not fetch'); } });
  await assert.rejects(api.state(), /Sign in/);
});

for (const action of ['pause_dms', 'resume_dms', 'pause_posts', 'resume_posts', 'takeover', 'release']) {
  test(`control ${action} posts real action then reads back exact backend state`, async () => {
    const storage = memoryStorage();
    storage.setItem(SESSION_KEY, 'test-session-only');
    const calls = [];
    const state = emptyState();
    const api = createApi({ storage, fetch: async (url, options) => {
      calls.push([url, options]);
      return Response.json(url.endsWith('/state') ? state : { ok: true });
    }});
    const conversationId = ['takeover', 'release'].includes(action) ? 'test-conversation' : undefined;
    assert.deepEqual(await api.control(action, conversationId), state);
    assert.equal(calls[0][0], `${API_BASE}/control`);
    assert.equal(calls[0][1].method, 'POST');
    assert.equal(calls[0][1].headers.Authorization, 'Bearer test-session-only');
    assert.deepEqual(JSON.parse(calls[0][1].body), { action, ...(conversationId ? { conversation_id: conversationId } : {}) });
    assert.equal(calls[1][0], `${API_BASE}/state`);
  });
}

test('unsupported send and missing takeover ID are rejected without HTTP', async () => {
  const storage = memoryStorage();
  storage.setItem(SESSION_KEY, 'test-session-only');
  const api = createApi({ storage, fetch: async () => assert.fail('must not fetch') });
  await assert.rejects(api.control('send_message'), /Unsupported/);
  await assert.rejects(api.control('takeover'), /conversation/);
});

test('setup parses separate checks and drops unexpected secret responses', async () => {
  const storage = memoryStorage(); storage.setItem(SESSION_KEY, 'test-session-only');
  const checks = [{ key: 'authorization', label: 'Account authorization', status: 'blocked', detail: 'Owner action required', last_checked_at: null }];
  const api = createApi({ storage, fetch: async () => Response.json({ parent_app_id:'YOUR_META_APP_ID', instagram_app_id:'YOUR_INSTAGRAM_APP_ID', login_flow:'instagram', account_id:'YOUR_ACCOUNT_ID', callback_url: API_BASE+'/webhook', secret_presence:{app_secret:true,access_token:true,verify_token:true},readiness:{authorization:'blocked',webhook:'local',delivery:'pending'},checks,credentials_url:'https://developers.facebook.com/apps/YOUR_META_APP_ID/',connect_supported:false,connect_blocker:'Manual setup only',app_secret:'must-not-retain' }) });
  const value = await api.integrationSetup();
  assert.deepEqual(value.checks, checks);
  assert.equal(value.app_secret, undefined);
});

test('copy helper retrieves only a local terminal command, never secret values', async () => {
  const storage = memoryStorage(); storage.setItem(SESSION_KEY, 'test-session-only');
  const command = 'docker compose exec app python control/webhook_operator.py --show-verification-token';
  const api = createApi({ storage, fetch: async () => Response.json({ retrieval_command: command, verify_token: 'must-not-copy' }) });
  let copied = '';
  await api.copyVerifyToken(async text => { copied = text; });
  assert.equal(copied, command);
  assert.equal(storage.getItem(SESSION_KEY), 'test-session-only');
});

test('logout revokes backend token, clears local bearer even on failure', async () => {
  for (const status of [204, 500]) {
    const storage = memoryStorage();
    storage.setItem(SESSION_KEY, 'test-session-only');
    const api = createApi({ storage, fetch: async (url, options) => {
      assert.equal(url, `${API_BASE}/logout`);
      assert.equal(options.method, 'POST');
      assert.equal(options.headers.Authorization, 'Bearer test-session-only');
      return new Response(null, { status });
    }});
    if (status === 500) await assert.rejects(api.logout(), /HTTP 500/);
    else await api.logout();
    assert.equal(storage.getItem(SESSION_KEY), null);
  }
});
