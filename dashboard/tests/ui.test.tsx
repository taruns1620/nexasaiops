import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
import { DashboardView } from '../src/app/dashboard';
import { createDashboard } from '../src/lib/dashboard';
import { createApi } from '../src/lib/api';

const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'https://dashboard.test', pretendToBeVisual: true });
Object.assign(globalThis, { window: dom.window, document: dom.window.document, HTMLElement: dom.window.HTMLElement, IS_REACT_ACT_ENVIRONMENT: true });
const { render, fireEvent, waitFor, cleanup } = await import('@testing-library/react');

function runtime(fetcher: typeof fetch) {
  window.sessionStorage.clear();
  const api = createApi({ storage: window.sessionStorage, fetch: fetcher });
  return createDashboard(api, { visibility: document, setInterval: () => 1, clearInterval: () => {}, now: () => '2026-01-01T00:00:00Z' });
}

test('owner login shows Telegram instructions, submits code, renders actual empty backend state', async () => {
  const calls: string[] = [];
  const state = { controls: { dm_paused: true, posts_paused: true }, conversations: [], leads: [], queue: [], alerts: [], usage: { ai_calls: 0, input_tokens: 0, output_tokens: 0, cost: null }, last_dm: null, last_reply: null, last_error: null, integrations: [] };
  const d = runtime(async (url) => {
    calls.push(String(url));
    return Response.json(String(url).endsWith('/session') ? { token: 'ui-test-session', expires_in: 300 } : state);
  });
  const view = render(<DashboardView dashboard={d}/>);
  assert.match(view.container.textContent ?? '', /your configured Telegram bot/);
  assert.match(view.container.textContent ?? '', /\/login/);
  assert.equal(view.container.querySelector('a[href^="https://t.me/"]'), null);
  assert.equal(view.queryByRole('button', { name: /simulate|send message|add lead/i }), null);
  fireEvent.change(view.getByLabelText('One-time owner code'), { target: { value: 'ui-test-code' } });
  fireEvent.click(view.getByRole('button', { name: 'Unlock workspace' }));
  await waitFor(() => assert.ok(view.getByText('Shared operations, one source of truth.')));
  assert.match(view.container.textContent ?? '', /No conversations recorded/);
  assert.match(view.container.textContent ?? '', /No DM recorded/);
  assert.match(view.container.textContent ?? '', /Paused/);
  assert.equal(calls.length, 2);
  fireEvent.click(view.getByRole('button', { name: /Usage/ }));
  assert.match(view.container.textContent ?? '', /Not measured/);
  assert.doesNotMatch(view.container.textContent ?? '', /\$[\d]/);
  cleanup();
});

test('posting queue shows the confirmed URL from its approved draft record', async () => {
  window.sessionStorage.setItem('nexas-owner-session', 'ui-test-session');
  const url = 'https://www.instagram.com/p/contract-test-only/';
  const state = { controls: { dm_paused: true, posts_paused: true }, conversations: [], leads: [], queue: [], alerts: [], usage: { ai_calls: 0, input_tokens: 0, output_tokens: 0, cost: null }, last_dm: null, last_reply: null, last_error: null, integrations: [{ name: 'composio', healthy: true, updated_at: 0, last_post_url: url }] };
  const published={item_id:'published-test',version:1,latest:true,status:'published',caption:'Approved test caption',account_id:'YOUR_ACCOUNT_ID',image_digest:'a'.repeat(64),binding:'b'.repeat(64),image_path:null,expires_at:null,approved_at:1,approval:'approval_saved',can_act:false,posting_paused:true,error:null,published_url:url};
  const api = createApi({ storage: window.sessionStorage, fetch: async target => Response.json(String(target).endsWith('/drafts')?{drafts:[published],posting_paused:true,blocker:''}:state) });
  const d = createDashboard(api, { visibility: document, setInterval: () => 1, clearInterval: () => {}, now: () => '2026-01-01T00:00:00Z' });
  const view = render(<DashboardView dashboard={d}/>);
  await waitFor(() => assert.ok(view.getByText('Shared operations, one source of truth.')));
  fireEvent.click(view.getByRole('button', { name: /Posting queue/ }));
  await waitFor(()=>assert.equal(view.getByRole('link',{name:'View verified published post'}).getAttribute('href'),url));
  assert.doesNotMatch(view.container.textContent ?? '', /No post reported/);
  cleanup();
});

test('inbox/history, takeover and pause controls use backend state; records and health stay explicit', async () => {
  window.sessionStorage.setItem('nexas-owner-session', 'ui-test-session');
  let takeover = false;
  let paused = false;
  const state = () => ({ controls: { dm_paused: paused, posts_paused: true }, conversations: [{ id: 'test-conversation', participant_id: 'test-participant', username: 'contract-test-user', takeover, updated_at: '2026-01-01T00:00:00Z', messages: [{ id: 'test-message', direction: 'inbound', text: '<script>untrusted text</script>', created_at: '2026-01-01T00:00:00Z', status: 'received' }] }], leads: [{ id: 'test-lead', requirement: 'Contract record only' }], queue: [{ id: 'test-post', status: 'blocked', blocker: 'Approval required' }], alerts: ['Provider unavailable'], usage: { ai_calls: 2, input_tokens: 4, output_tokens: 1, cost: null }, last_dm: null, last_reply: null, last_error: 'Provider unavailable', last_post: null, integrations: [{ name: 'meta', healthy: false, code: 'auth_required', updated_at: 0 }] });
  const calls: { url: string; body: unknown }[] = [];
  const api = createApi({ storage: window.sessionStorage, fetch: async (url, options) => {
    if (String(url).endsWith('/control')) {
      const body = JSON.parse(String(options?.body));
      calls.push({ url: String(url), body });
      if (body.action === 'takeover') takeover = true;
      if (body.action === 'pause_dms') paused = true;
      return Response.json({ ok: true });
    }
    return Response.json(state());
  }});
  const d = createDashboard(api, { visibility: document, setInterval: () => 1, clearInterval: () => {}, now: () => '2026-01-01T00:00:00Z' });
  const view = render(<DashboardView dashboard={d}/>);
  await waitFor(() => assert.ok(view.getByRole('button', { name: 'Pause DMs' })));
  fireEvent.click(view.getByRole('button', { name: 'Pause DMs' }));
  await waitFor(() => assert.ok(view.getByRole('button', { name: 'Resume DMs' })));
  fireEvent.click(view.getByRole('button', { name: /Instagram Inbox/ }));
  assert.equal(view.getAllByText('<script>untrusted text</script>').length, 2);
  assert.equal(view.container.querySelector('script'), null);
  fireEvent.click(view.getByRole('button', { name: 'Take over' }));
  await waitFor(() => assert.ok(view.getByRole('button', { name: 'Release to automation' })));
  assert.match(view.container.textContent ?? '', /Instagram native/);
  assert.equal(view.queryByRole('textbox', { name: /reply|message/i }), null);
  assert.deepEqual(calls.map(call => call.body), [{ action: 'pause_dms' }, { action: 'takeover', conversation_id: 'test-conversation' }]);
  fireEvent.click(view.getByRole('button', { name: /Leads/ }));
  assert.match(view.container.textContent ?? '', /Contract record only/);
  fireEvent.click(view.getByRole('button', { name: /Posting queue/ }));
  assert.match(view.container.textContent ?? '', /Approval required/);
  assert.match(view.container.textContent ?? '', /Held legacy queue/);
  fireEvent.click(view.getByRole('button', { name: /Integrations/ }));
  assert.match(view.container.textContent ?? '', /Meta connection blocked/);
  assert.match(view.container.textContent ?? '', /auth_required/);
  assert.ok(view.getByRole('heading', { name: 'meta' }));
  assert.match(view.container.textContent ?? '', /Provider unavailable/);
  cleanup();
});

test('sender display names and usernames render in list/header and both are searchable; unavailable names stay honest', async () => {
  window.sessionStorage.setItem('nexas-owner-session', 'ui-test-session');
  const conversation = (id: string, username: string | null, display_name: string | null, status: string) => ({ id, participant_id: id, username, display_name, profile: {status, checked_at: 1700000000}, takeover: false, updated_at: 1700000000, messages: [] });
  const state = { controls: {dm_paused:true,posts_paused:true}, conversations:[conversation('9001','ada.user','Ada Person','verified'),conversation('9002',null,null,'denied')],leads:[],queue:[],alerts:[],usage:{ai_calls:0,input_tokens:0,output_tokens:0,cost:null},last_dm:null,last_reply:null,last_error:null,integrations:[] };
  const api=createApi({storage:window.sessionStorage,fetch:async()=>Response.json(state)});
  const d=createDashboard(api,{visibility:document,setInterval:()=>1,clearInterval:()=>{},now:()=> '2026-01-01T00:00:00Z'});
  const view=render(<DashboardView dashboard={d}/>);
  await waitFor(()=>assert.ok(view.getByText('Shared operations, one source of truth.')));
  fireEvent.click(view.getByRole('button',{name:/Instagram Inbox/}));
  assert.equal(view.container.querySelector('.thread h3')?.textContent,'Ada Person');
  assert.equal(view.getAllByText('@ada.user').length,2);
  const search=view.getByLabelText('Search conversations');
  for (const query of ['ADA PERSON','ada.user']) {
    fireEvent.change(search,{target:{value:query}});
    assert.equal(view.container.querySelectorAll('.inbox-list .conversation').length,1);
    assert.equal(view.container.querySelector('.inbox-list .conversation strong')?.textContent,'Ada Person');
  }
  fireEvent.change(search,{target:{value:'9002'}});
  const fallback=view.container.querySelector('.inbox-list .conversation') as HTMLElement;
  assert.equal(fallback.querySelector('strong')?.textContent,'Instagram sender');
  fireEvent.click(fallback);
  assert.equal(view.container.querySelector('.thread h3')?.textContent,'Instagram sender');
  assert.match(view.container.querySelector('.thread')?.textContent ?? '',/Profile: denied/);
  assert.match(view.container.querySelector('.thread')?.textContent ?? '',/Participant 9002/);
  cleanup();
});
