import type { Api, DashboardState } from "./api";
export type Snapshot = { ready: boolean; authenticated: boolean; state: DashboardState | null; error: string | null; busy: boolean; lastUpdated: string | null };
export const INITIAL: Snapshot = { ready: false, authenticated: false, state: null, error: null, busy: false, lastUpdated: null };
type Environment = {
  visibility: Pick<Document, "visibilityState" | "addEventListener" | "removeEventListener">;
  setInterval: (callback: () => void, delay: number) => unknown;
  clearInterval: (id: unknown) => void;
  now: () => string;
};
export function createDashboard(api: Api, env: Environment) {
  let snapshot: Snapshot = INITIAL;
  const listeners = new Set<() => void>();
  function update(patch: Partial<Snapshot>) { snapshot = { ...snapshot, ...patch }; listeners.forEach(fn => fn()); }
  async function refresh() {
    if (!snapshot.authenticated || snapshot.busy || env.visibility.visibilityState !== "visible") return;
    update({ busy: true });
    try { update({ state: await api.state(), error: null, lastUpdated: env.now() }); }
    catch (error) { update({ error: error instanceof Error ? error.message : "Backend request failed.", authenticated: api.hasSession(), ...(!api.hasSession() ? { state: null, lastUpdated: null } : {}) }); }
    finally { update({ busy: false }); }
  }
  return {
    getSnapshot: () => snapshot,
    subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener); }; },
    start() {
      update({ ready: true, authenticated: api.hasSession() });
      const autoRefresh = () => { if (snapshot.error === null) void refresh(); };
      autoRefresh();
      const timer = env.setInterval(autoRefresh, 15000);
      const visible = autoRefresh;
      env.visibility.addEventListener("visibilitychange", visible);
      return () => { env.clearInterval(timer); env.visibility.removeEventListener("visibilitychange", visible); };
    },
    drafts: api.drafts,
    draftImage: api.draftImage,
    async draftAction(...args:Parameters<Api['draftAction']>) {
      const result=await api.draftAction(...args);await refresh();return result;
    },
    integrationSetup: api.integrationSetup,
    async saveIntegrationSetup(input: Parameters<Api["saveIntegrationSetup"]>[0]) {
      try { return await api.saveIntegrationSetup(input); }
      finally { await refresh(); }
    },
    copyVerifyToken: api.copyVerifyToken,
    refresh,
    async login(code: string) {
      if (snapshot.busy) return;
      update({ busy: true, error: null });
      try { await api.login(code); update({ authenticated: true }); }
      catch (error) { update({ error: error instanceof Error ? error.message : "Sign-in failed." }); }
      finally { update({ busy: false }); }
      await refresh();
    },
    async control(action: string, conversationId?: string) {
      if (!snapshot.authenticated || snapshot.busy) return;
      update({ busy: true });
      try { update({ state: await api.control(action, conversationId), error: null, lastUpdated: env.now() }); }
      catch (error) { update({ error: error instanceof Error ? error.message : "Control failed.", authenticated: api.hasSession(), ...(!api.hasSession() ? { state: null, lastUpdated: null } : {}) }); }
      finally { update({ busy: false }); }
    },
    async logout() {
      if (snapshot.busy) return;
      update({ busy: true });
      try { await api.logout(); update({ error: null }); }
      catch (error) { update({ error: `Signed out locally; server revocation could not be confirmed. ${error instanceof Error ? error.message : "Backend request failed."}` }); }
      finally { update({ authenticated: false, state: null, lastUpdated: null, busy: false }); }
    },
  };
}
export type Dashboard = ReturnType<typeof createDashboard>;
