"use client";

import { useEffect, useState } from "react";
import type { Dashboard } from "../lib/dashboard";
import type { IntegrationSetup, SetupInput } from "../lib/api";

const EMPTY_SECRETS = { app_secret: "", access_token: "", verify_token: "" };
const identifiers = [
  ["parent_app_id", "Parent Meta App ID", "YOUR_META_APP_ID"],
  ["instagram_app_id", "Instagram Login App ID — your Instagram app", "YOUR_INSTAGRAM_APP_ID"],
  ["account_id", "Instagram account ID (not Composio profile ID)", "YOUR_ACCOUNT_ID"],
  ["login_flow", "Login flow", "instagram"],
] as const;
const secrets = [
  ["app_secret", "Instagram Login app secret (not parent Meta app secret)"],
  ["access_token", "Instagram access token"],
  ["verify_token", "Webhook verify token"],
] as const;

export function IntegrationSetupForm({ dashboard, disabled }: { dashboard: Dashboard; disabled: boolean }) {
  const [setup, setSetup] = useState<IntegrationSetup | null>(null);
  const [fields, setFields] = useState<SetupInput | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let active = true;
    dashboard.integrationSetup().then(value => {
      if (active) { setSetup(value); setFields({ parent_app_id: value.parent_app_id, instagram_app_id: value.instagram_app_id, account_id: value.account_id, login_flow: value.login_flow, ...EMPTY_SECRETS }); }
    }).catch(() => { if (active) setError("Setup unavailable. Reopen Integrations after checking your owner session and backend."); });
    return () => { active = false; };
  }, [dashboard]);

  async function save() {
    if (!fields || busy || disabled) return;
    setBusy(true); setError(""); setNotice("");
    const input = fields;
    // Clear even if the write/readback is interrupted; never persist credentials in browser storage.
    setFields({ ...fields, ...EMPTY_SECRETS });
    try {
      const value = await dashboard.saveIntegrationSetup(input);
      setSetup(value);
      setNotice("Configuration saved and read back. Local setup only; authorization, webhook verification and delivery are not proven. Consumers remain paused.");
    } catch {
      setError("Save could not be confirmed. Secret inputs cleared; reopen Integrations to check stored presence before retrying.");
    } finally { setBusy(false); }
  }
  async function copyToken() {
    if (busy || disabled) return;
    setBusy(true); setError(""); setNotice("");
    try {
      if (!window.isSecureContext || !navigator.clipboard?.writeText) throw new Error("Clipboard unavailable");
      await dashboard.copyVerifyToken(text => navigator.clipboard.writeText(text));
      setNotice("Private terminal command copied. Run it in your VPS container terminal and paste the resulting token only into Meta. No verification token was returned to this browser.");
    } catch { setError("Command could not be copied. Run webhook_operator.py --show-verification-token in a private VPS terminal instead."); }
    finally { setBusy(false); }
  }
  return <section className="card integration-setup" aria-labelledby="setup-title">
    <div className="section-heading"><div><h3 id="setup-title">Owner integration setup</h3><p>Credentials go only to your authenticated VPS backend. Saving is explicit and never runs a Meta probe or activates automation.</p></div><span className="badge">Owner only</span></div>
    <p className="fine">Configure your app identifiers and account in the installation environment. Use the matching Instagram Login app secret. Saving alone does not verify secret association.</p>
    {error && <div className="error" role="alert">{error}</div>}
    {notice && <p className="setup-notice" role="status">{notice}</p>}
    {!fields || !setup ? <p className="empty">{error ? "No setup metadata loaded." : "Loading setup metadata…"}</p> : <>
      <form autoComplete="off" onSubmit={event => { event.preventDefault(); void save(); }}>
        <fieldset disabled={disabled || busy}>
          <legend className="sr-only">Integration configuration</legend>
          <div className="setup-grid">{identifiers.map(([key, label, example]) => <div key={key}><label htmlFor={`setup-${key}`}>{label}</label>{key === 'login_flow' ? <select id="setup-login_flow" value={fields.login_flow} onChange={event => setFields({...fields,login_flow:event.target.value})}><option value="instagram">Instagram Login — configured for this workstream</option><option value="facebook" disabled>Facebook Login — not configured</option><option value="unified" disabled>Unified Login — not configured</option></select> : <input id={`setup-${key}`} value={fields[key]} readOnly required autoComplete="off" spellCheck={false} placeholder={example}/>}</div>)}</div>
          <div className="datum"><p className="eyebrow">Webhook callback URL — read only</p><pre>{setup.callback_url}</pre></div>
          <p className="fine">Blank secret fields preserve stored values. Existing secret values are never loaded into this form. Enter replacements only; inputs clear on save and when leaving this tab. Do not save credentials in your password manager.</p>
          <div className="setup-grid">{secrets.map(([key, label]) => <div key={key}><label htmlFor={`setup-${key}`}>{label}</label><input id={`setup-${key}`} type="password" autoComplete="new-password" spellCheck={false} autoCapitalize="none" value={fields[key]} onChange={event => setFields({ ...fields, [key]: event.target.value })} aria-describedby={`presence-${key}`}/><p className="fine" id={`presence-${key}`}>{setup.secret_presence[key] ? "Stored on backend — leave blank to preserve" : "Not stored on backend"}</p></div>)}</div>
          <button className="primary" type="submit">{busy ? "Working…" : "Save configuration"}</button>
        </fieldset>
      </form>
      <div className="control-row"><div><h4>Retrieve webhook verify token privately</h4><p className="fine">The token is never sent in an API response. Copy this command, run it in your private VPS container terminal, then paste the token only into Meta.</p></div><button type="button" disabled={disabled || busy || !setup.secret_presence.verify_token} onClick={() => { void copyToken(); }}>Copy private terminal command</button></div>
      <div className="control-row"><div><h4>Connect Instagram</h4><p className="fine">{setup.connect_blocker}</p><a href={setup.credentials_url} target="_blank" rel="noreferrer">Open Meta app credentials</a></div><button type="button" disabled>Connect Instagram — unavailable</button></div>
      <h4 className="readiness-heading">Independent readiness</h4>
      <div className="setup-grid">{setup.checks.map(check => <div className="datum" key={check.key}><h4>{check.label}</h4><span className={`badge ${check.status === 'verified' ? 'verified' : 'warning'}`}>{check.status.replaceAll('_',' ')}</span><p>{check.detail}</p><p className="fine">Last checked: {check.last_checked_at ? new Date(check.last_checked_at).toLocaleString() : 'Never checked'}</p></div>)}</div>
      <p className="fine">Credential presence is not authorization. A local callback configuration is not a verified webhook subscription. Neither proves real event delivery. No readiness checks are triggered here.</p>
    </>}
  </section>;
}
