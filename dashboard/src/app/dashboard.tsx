"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import type { Dashboard } from "../lib/dashboard";
import { INITIAL } from "../lib/dashboard";
import { IntegrationSetupForm } from './integration-setup';
import { PostingDrafts } from './posting-drafts';
import type { Conversation } from '../lib/api';
function senderLabel(c: Conversation) { return c.display_name || (c.username ? `@${c.username}` : 'Instagram sender'); }
function profileStatus(c: Conversation) { return `Profile: ${(c.profile?.status ?? 'not_checked').replaceAll('_', ' ')}`; }

const tabs = ["Overview", "Instagram Inbox", "Leads", "Posting queue", "Usage", "Integrations"];
const icons = ["◫", "▤", "♙", "◷", "↗", "⚙"];
export function display(value: unknown, empty = "Not reported"): string {
  if (value === null || value === undefined || value === "") return empty;
  if (typeof value === "object") return JSON.stringify(value, null, 2);
  return String(value);
}
function Datum({ label, value, empty }: { label: string; value: unknown; empty?: string }) {
  return <div className="datum"><p className="eyebrow">{label}</p><pre>{display(value, empty)}</pre></div>;
}
function Records({ records, empty }: { records: Record<string, unknown>[]; empty: string }) {
  return records.length === 0 ? <p className="empty">{empty}</p> : <div className="record-list">{records.map((record, index) => <article className="record" key={typeof record.id === "string" ? record.id : index}><dl>{Object.entries(record).map(([key, value]) => <div key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{display(value)}</dd></div>)}</dl></article>)}</div>;
}
export function DashboardView({ dashboard }: { dashboard: Dashboard }) {
  const snapshot = useSyncExternalStore(dashboard.subscribe, dashboard.getSnapshot, () => INITIAL);
  const [page, setPage] = useState("Overview");
  const [code, setCode] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  useEffect(() => dashboard.start(), [dashboard]);
  const { authenticated, state, error, busy, ready, lastUpdated } = snapshot;
  const selected = state?.conversations.find(c => c.id === selectedId) ?? state?.conversations[0];
  const filtered = state?.conversations.filter(c => `${c.display_name ?? ""} ${c.username ?? ""} ${c.participant_id} ${c.messages.at(-1)?.text ?? ""}`.toLowerCase().includes(search.toLowerCase())) ?? [];
  const dmWorker = state?.integrations.find(i => i.name === "direct_dm_replies");
  const controlsDisabled = busy || Boolean(error);
  if (!authenticated) return <main className="login-shell">
    <section className="login-card card">
      <div className="brand"><span className="brand-mark">N</span><div><h1>NexasAiOps</h1><p>AI Operations Platform</p></div></div>
      <span className="badge">Owner access only</span><h2>Your operations.<br/><span className="accent">One shared workspace.</span></h2>
      <p>State stays on the VPS. This dashboard is a secure window into the same operations used by your Telegram bot.</p>
      <div className="login-instructions">Open your configured Telegram bot in a private chat and send <code>/login</code>. You can also create a code using the server command in the setup guide. Enter that one-time owner code below. Codes expire after 5 minutes.</div>
      {error && <div className="error" role="alert">{error}</div>}
      <form onSubmit={event => { event.preventDefault(); const entered = code; setCode(""); void dashboard.login(entered); }}>
        <label htmlFor="owner-code">One-time owner code</label>
        <input id="owner-code" type="password" autoComplete="off" spellCheck={false} value={code} onChange={e => setCode(e.target.value)} placeholder="Paste your one-time code" required disabled={!ready || busy}/>
        <button className="primary" disabled={!ready || busy || !code} type="submit">{busy ? "Authenticating…" : "Unlock workspace"}</button>
      </form>
      <p className="fine">Your session is stored in this tab only. No API keys or Instagram credentials belong here.</p>
    </section>
  </main>;
  return <main className="app-shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark">N</span><div><h1>NexasAiOps</h1><p>AI Operations Platform</p></div></div>
      <p className="eyebrow workspace-label">Workspace</p>
      <nav aria-label="Workspace">{tabs.map((tab, i) => <button key={tab} aria-current={page === tab ? "page" : undefined} className={page === tab ? "active" : ""} onClick={() => setPage(tab)}><span className="nav-icon" aria-hidden="true">{icons[i]}</span>{tab}{tab === "Instagram Inbox" && state && <span className="nav-count">{state.conversations.length}</span>}</button>)}</nav>
      <div className="workspace-note"><span className="badge">Shared backend</span><p>Controls and history come from the VPS, not this browser.</p></div>
    </aside>
    <section className="workspace">
      <header className="topbar"><div><p className="eyebrow">Workspace / {page}</p><h2>{page}</h2></div><div className="header-actions"><span className="badge">Owner session</span><button disabled={busy} onClick={() => { void dashboard.logout(); }}>Log out</button></div></header>
      <div className="syncbar"><span>{busy ? "Contacting backend…" : lastUpdated ? `Last synced ${new Date(lastUpdated).toLocaleTimeString()}` : "Waiting for backend state"}</span><button disabled={busy} onClick={() => { void dashboard.refresh(); }}>Refresh</button></div>
      <div className="content">
        {error && <div className="error" role="alert">{error}{state && <p>Showing the last successfully received state. Controls are disabled until a successful refresh.</p>}</div>}
        {!state ? <section className="card empty"><h3>Backend state unavailable</h3><p>{busy ? "Loading shared state…" : "Refresh to retry. No substitute data is shown."}</p></section> : <>
          {page === "Overview" && <>
            <div className="section-heading"><div><h3>Shared operations, one source of truth.</h3><p>Only records received from your authenticated backend appear here.</p></div><button className="primary" onClick={() => setPage("Instagram Inbox")}>Open inbox →</button></div>
            <div className="stats">{[{ label: "Conversations", value: state.conversations.length }, { label: "Leads", value: state.leads.length }, { label: "Human takeovers", value: state.conversations.filter(c => c.takeover).length }, { label: "Queue records", value: state.queue.length }].map(stat => <section className="card stat" key={stat.label}><p>{stat.label}</p><strong>{stat.value}</strong><span>From backend state</span></section>)}</div>
            <div className="two-columns"><section className="card"><h3>Automation controls</h3><div className="control-row"><div><h4>Instagram DMs</h4><span className={`badge ${state.controls.dm_paused ? "warning" : ""}`}>{state.controls.dm_paused ? "Paused" : dmWorker?.ready === true ? "Automatic replies active" : "Worker blocked"}</span></div><button disabled={controlsDisabled} onClick={() => { void dashboard.control(state.controls.dm_paused ? "resume_dms" : "pause_dms"); }}>{state.controls.dm_paused ? "Resume DMs" : "Pause DMs"}</button></div><div className="control-row"><div><h4>Posting</h4><span className={`badge ${state.controls.posts_paused ? "warning" : ""}`}>{state.controls.posts_paused ? "Paused" : "Unpaused — per-item approval required"}</span></div><button disabled={controlsDisabled} onClick={() => { void dashboard.control(state.controls.posts_paused ? "resume_posts" : "pause_posts"); }}>{state.controls.posts_paused ? "Resume posts" : "Pause posts"}</button></div><p className="fine" role="status">Direct reply worker: {dmWorker?.ready === true ? "active, event-driven" : String(dmWorker?.blocked_reason ?? "not verified").replaceAll("_", " ")}{dmWorker?.model ? ` · Model: ${String(dmWorker.model)}` : ""}. Pause prevents new reply/send claims; in-flight sends cannot be recalled. Posting readiness and approval are separate.</p></section><section className="card"><h3>Recent activity</h3><Datum label="Last DM" value={state.last_dm} empty="No DM recorded"/><Datum label="Last reply" value={state.last_reply} empty="No reply recorded"/><Datum label="Last error" value={state.last_error} empty="No error reported"/></section></div>
            <section className="card"><h3>Recent conversations</h3>{state.conversations.length === 0 ? <p className="empty">No conversations recorded. Incoming Instagram history will appear after it is received by the backend.</p> : <p>{state.conversations.length} conversations received. Open the inbox to read history.</p>}</section>
          </>}
          {page === "Instagram Inbox" && <div className="inbox-grid"><section className="card inbox-list"><div className="inbox-search"><h3>Conversations</h3><label className="sr-only" htmlFor="search">Search conversations</label><input id="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search conversations…"/></div>{filtered.length === 0 ? <p className="empty">No conversations recorded or matching your search.</p> : filtered.map(chat => <button className={`conversation ${selected?.id === chat.id ? "selected" : ""}`} key={chat.id} onClick={() => setSelectedId(chat.id)}><span className="avatar">{(chat.display_name ?? chat.username ?? "?").slice(0, 2).toUpperCase()}</span><span className="conversation-copy"><strong>{senderLabel(chat)}</strong>{chat.display_name && chat.username && <span className="profile-username">@{chat.username}</span>}<small>{profileStatus(chat)} · ID {chat.participant_id}</small><span>{chat.messages.at(-1)?.text ?? "No messages recorded"}</span><small>{chat.takeover ? "Human takeover" : "Automation control"} · {display(chat.updated_at)}</small></span></button>)}</section>{selected ? <section className="card thread"><div className="thread-heading"><div><h3>{senderLabel(selected)}</h3>{selected.display_name && selected.username && <p className="fine profile-username">@{selected.username}</p>}{!selected.display_name && <p className="fine">Display name unavailable</p>}<p className="fine">{profileStatus(selected)}{selected.profile?.checked_at ? ` · Checked ${new Date(selected.profile.checked_at * 1000).toISOString()}` : ""}</p><p className="fine">Participant {display(selected.participant_id)}</p></div><button disabled={controlsDisabled} onClick={() => { void dashboard.control(selected.takeover ? "release" : "takeover", selected.id); }}>{selected.takeover ? "Release to automation" : "Take over"}</button></div><div className="messages">{selected.messages.length === 0 && <p className="empty">No messages recorded.</p>}{selected.messages.map(message => <article key={message.id} className={`message ${["outbound", "outgoing"].includes(message.direction) ? "outbound" : ""}`}><p className="fine">{message.direction} · {display(message.created_at)} · {display(message.status)}</p><p>{message.text}</p></article>)}</div><div className="native-note"><span className={`badge ${selected.takeover ? "warning" : ""}`}>{selected.takeover ? "Human takeover active" : "Automation control"}</span><p>To send a human reply, take over this conversation, then use Instagram native messaging. This dashboard does not send manual DMs. Releasing returns control to backend automation, subject to global pause and integration health.</p></div></section> : <section className="card empty">No conversation selected. Received history will appear here.</section>}</div>}
          {page === "Leads" && <section className="card"><h3>Lead records</h3><p>Read-only records from the shared backend. Lead editing is not supported by the current API.</p><Records records={state.leads} empty="No leads recorded by the backend."/></section>}
          {page === "Posting queue" && <><PostingDrafts dashboard={dashboard} disabled={controlsDisabled}/><section className="card"><h3>Held legacy queue — never released by Resume posting</h3><p>Legacy schedules remain disabled. These records are not part of the new owner-approved draft workflow.</p><Records records={state.queue} empty="No legacy queue records reported."/></section></>}
          {page === "Integrations" && <><IntegrationSetupForm dashboard={dashboard} disabled={controlsDisabled}/><div className="section-heading"><div><h3>Integration health</h3><p>Verification comes only from the backend. Enabled automation is not a connection test.</p></div></div><section className="card">{state.integrations.length === 0 ? <p className="empty">No integration health reported.</p> : state.integrations.map(health => <div className="integration" key={health.name}><div className="section-heading"><h3>{health.name.replaceAll("_", " ")}</h3><span className={`badge ${health.healthy ? "verified" : "warning"}`}>{health.name === "meta" && !health.healthy ? "Meta connection blocked" : health.healthy ? "Healthy by backend" : "Connection blocked"}</span></div><pre>{display(health)}</pre></div>)}</section><section className="card"><h3>Errors & blockers</h3><Datum label="Last error" value={state.last_error} empty="No error reported"/>{state.alerts.length === 0 ? <p>No alerts reported by backend.</p> : state.alerts.map((alert, index) => <pre className="alert-item" key={index}>{display(alert)}</pre>)}</section></>}
          {page === "Usage" && <><div className="section-heading"><div><h3>Measured usage</h3><p>Backend counters only. Refreshing this dashboard does not call a language model.</p></div></div><div className="stats">{[{ label: "AI calls", value: state.usage.ai_calls }, { label: "Input tokens", value: state.usage.input_tokens }, { label: "Output tokens", value: state.usage.output_tokens }].map(stat => <section className="card stat" key={stat.label}><p>{stat.label}</p><strong>{stat.value}</strong><span>Measured by backend</span></section>)}</div><section className="card"><h3>Cost</h3><p>{state.usage.cost === null || state.usage.cost === undefined ? "Not measured" : display(state.usage.cost)}</p><p className="fine">No estimated or fabricated costs. Currency is not inferred.</p></section></>}
        </>}
        <footer>NexasAiOps · Owner workspace · State refreshes every 15 seconds while this tab is visible</footer>
      </div>
    </section>
  </main>;
}
