import test from 'node:test';
import assert from 'node:assert/strict';
import { createDashboard } from '../src/lib/dashboard.ts';

test('automatic refresh stops after failure until explicit successful refresh', async () => {
  const visibility = new EventTarget();
  visibility.visibilityState = 'visible';
  let tick, reads = 0, fail = true;
  const api = { hasSession: () => true, state: async () => {
    reads++;
    if (fail) throw new Error('Backend unreachable');
    return { controls: {} };
  }};
  const d = createDashboard(api, { visibility, setInterval: fn => { tick = fn; return 1; }, clearInterval: () => {}, now: () => 'test-time' });
  const stop = d.start();
  await Promise.resolve(); await Promise.resolve();
  assert.equal(d.getSnapshot().error, 'Backend unreachable');
  tick(); visibility.dispatchEvent(new Event('visibilitychange'));
  await Promise.resolve(); await Promise.resolve();
  assert.equal(reads, 1);
  fail = false;
  await d.refresh();
  assert.equal(reads, 2);
  assert.equal(d.getSnapshot().error, null);
  tick(); await Promise.resolve(); await Promise.resolve();
  assert.equal(reads, 3);
  stop();
});

function harness() {
  let authenticated = false;
  let callback;
  let delay;
  const visibility = new EventTarget();
  visibility.visibilityState = 'visible';
  let reads = 0;
  let resolve;
  const api = {
    hasSession: () => authenticated,
    login: async () => { authenticated = true; },
    state: () => { reads++; return new Promise(done => { resolve = done; }); },
    control: async () => { throw new Error('control blocked'); },
    logout: async () => { authenticated = false; },
  };
  const dashboard = createDashboard(api, { visibility, setInterval: (fn, ms) => { callback = fn; delay = ms; return 1; }, clearInterval: () => { callback = undefined; }, now: () => 'test-time' });
  return { dashboard, visibility, tick: () => callback?.(), reads: () => reads, resolve: data => resolve(data), delay: () => delay };
}

test('polls only authenticated visible state every 15s, never overlaps, stops cleanly', async () => {
  const h = harness();
  const stop = h.dashboard.start();
  assert.equal(h.delay(), 15000);
  await h.tick();
  assert.equal(h.reads(), 0);
  const login = h.dashboard.login('test-code');
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(h.reads(), 1);
  await h.tick();
  await h.dashboard.refresh();
  assert.equal(h.reads(), 1);
  h.resolve({ controls: {} });
  await login;
  assert.equal(h.dashboard.getSnapshot().lastUpdated, 'test-time');
  h.visibility.visibilityState = 'hidden';
  await h.tick();
  assert.equal(h.reads(), 1);
  h.visibility.visibilityState = 'visible';
  h.visibility.dispatchEvent(new Event('visibilitychange'));
  assert.equal(h.reads(), 2);
  h.resolve({ controls: {} });
  await Promise.resolve();
  await h.dashboard.logout();
  assert.equal(h.dashboard.getSnapshot().state, null);
  await h.tick();
  assert.equal(h.reads(), 2);
  stop();
  h.visibility.dispatchEvent(new Event('visibilitychange'));
  assert.equal(h.reads(), 2);
});

test('control displays read-back state only; failures are visible and block concurrent refresh', async () => {
  const visibility = new EventTarget();
  visibility.visibilityState = 'visible';
  let fail = false;
  let calls = 0;
  const initial = { controls: { dm_paused: false } };
  const updated = { controls: { dm_paused: true } };
  const api = { hasSession: () => true, state: async () => initial, control: async (action, id) => {
    calls++;
    assert.equal(action, 'takeover');
    assert.equal(id, 'test-conversation');
    if (fail) throw new Error('Backend HTTP 500');
    return updated;
  }};
  const d = createDashboard(api, { visibility, setInterval: () => 1, clearInterval: () => {}, now: () => 'test-time' });
  const stop = d.start();
  await Promise.resolve();
  await d.control('takeover', 'test-conversation');
  assert.deepEqual(d.getSnapshot().state, updated);
  assert.equal(d.getSnapshot().error, null);
  fail = true;
  await d.control('takeover', 'test-conversation');
  assert.equal(d.getSnapshot().error, 'Backend HTTP 500');
  assert.deepEqual(d.getSnapshot().state, updated);
  assert.equal(calls, 2);
  stop();
});
