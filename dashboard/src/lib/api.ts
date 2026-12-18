export const API_BASE = (process.env.NEXT_PUBLIC_API_BASE || "/api").replace(/\/$/, "");
export const SESSION_KEY = "nexas-owner-session";
export type RecordData = Record<string, unknown>;
export type Message = { id: string; direction: string; text: string; created_at: number; status: string };
export type Conversation = { id: string; participant_id: string; username: string | null; display_name?: string | null; profile?: {status: string; provenance?: string | null; checked_at?: number | null}; takeover: boolean; updated_at: number; messages: Message[] };
export type Integration = RecordData & { name: string; healthy: boolean; code?: string; updated_at: number };
export type DashboardState = {
  controls: { dm_paused: boolean; posts_paused: boolean };
  conversations: Conversation[]; leads: RecordData[]; queue: RecordData[]; alerts: unknown[];
  usage: { ai_calls: number; input_tokens: number; output_tokens: number; cost: number | null };
  integrations: Integration[];
  last_dm: unknown; last_reply: unknown; last_error: unknown; last_post?: unknown;
};
type StorageLike = Pick<Storage, "getItem" | "setItem" | "removeItem">;
type Options = { storage: StorageLike; fetch: typeof fetch; onUnauthorized?: () => void };

function record(value: unknown): value is RecordData {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function parseState(value: unknown): DashboardState {
  if (!record(value) || !record(value.controls) ||
      typeof value.controls.dm_paused !== "boolean" || typeof value.controls.posts_paused !== "boolean" ||
      !Array.isArray(value.conversations) || !Array.isArray(value.leads) || !Array.isArray(value.queue) ||
      !Array.isArray(value.alerts) || !Array.isArray(value.integrations) ||
      !value.integrations.every(i => record(i) && typeof i.name === "string" && typeof i.healthy === "boolean" && typeof i.updated_at === "number") || !record(value.usage) ||
      ![value.usage.ai_calls, value.usage.input_tokens, value.usage.output_tokens].every(n => typeof n === "number" && Number.isFinite(n) && n >= 0) ||
      !value.conversations.every(c => record(c) && typeof c.id === "string" && typeof c.takeover === "boolean" && Array.isArray(c.messages) && c.messages.every(m => record(m) && typeof m.id === "string" && typeof m.text === "string" && typeof m.direction === "string")) ||
      !value.leads.every(record) || !value.queue.every(record)) {
    throw new Error("Backend state contract mismatch. No substitute data has been loaded.");
  }
  return value as DashboardState;
}

export type IntegrationSetup = {
  parent_app_id: string; instagram_app_id: string; login_flow: string; account_id: string; callback_url: string;
  secret_presence: { app_secret: boolean; access_token: boolean; verify_token: boolean };
  readiness: { authorization: string; webhook: string; delivery: string };
  checks: { key: string; label: string; status: string; detail: string; last_checked_at: string | null }[];
  credentials_url: string; connect_supported: boolean; connect_blocker: string;
};
export type SetupInput = Pick<IntegrationSetup, "parent_app_id" | "instagram_app_id" | "login_flow" | "account_id"> & { app_secret: string; access_token: string; verify_token: string };
function parseSetup(value: unknown): IntegrationSetup {
  if (!record(value) || !["parent_app_id", "instagram_app_id", "login_flow", "account_id", "callback_url"].every(key => typeof value[key] === "string") ||
      !record(value.secret_presence) || !["app_secret", "access_token", "verify_token"].every(key => typeof (value.secret_presence as RecordData)[key] === "boolean") ||
      !record(value.readiness) || !["authorization", "webhook", "delivery"].every(key => typeof (value.readiness as RecordData)[key] === "string") ||
      !Array.isArray(value.checks) || !value.checks.every(c => record(c) && ['key','label','status','detail'].every(k => typeof c[k] === 'string') && (c.last_checked_at === null || typeof c.last_checked_at === 'string')) ||
      typeof value.credentials_url !== 'string' || typeof value.connect_supported !== 'boolean' || typeof value.connect_blocker !== 'string') {
    throw new Error("Integration setup contract mismatch. No credentials have been loaded.");
  }
  // Project only nonsecret metadata; never retain unexpected response fields.
  return { parent_app_id: value.parent_app_id as string, instagram_app_id: value.instagram_app_id as string, login_flow: value.login_flow as string, account_id: value.account_id as string, callback_url: value.callback_url as string,
    secret_presence: { app_secret: value.secret_presence.app_secret as boolean, access_token: value.secret_presence.access_token as boolean, verify_token: value.secret_presence.verify_token as boolean },
    readiness: { authorization: value.readiness.authorization as string, webhook: value.readiness.webhook as string, delivery: value.readiness.delivery as string },
    checks: value.checks.map(c => ({key:c.key,label:c.label,status:c.status,detail:c.detail,last_checked_at:c.last_checked_at})) as IntegrationSetup['checks'],
    credentials_url: value.credentials_url as string, connect_supported: value.connect_supported as boolean, connect_blocker: value.connect_blocker as string };
}

export type Draft = {item_id:string;version:number;latest:boolean;status:string;caption:string;account_id:string;image_digest:string;binding:string;image_path:string|null;expires_at:number|null;approved_at:number|null;approval:string;can_act:boolean;posting_paused:boolean;error:string|null;published_url:string|null;photo_message_id?:number|null;dispatch_status?:string|null};
export type DraftList = {drafts:Draft[];posting_paused:boolean;blocker:string};
export function createApi(options: Options) {
  async function request(path: string, body?: unknown, authenticated = true) {
    const token = options.storage.getItem(SESSION_KEY);
    if (authenticated && !token) throw new Error("Sign in with a new owner code.");
    let response: Response;
    try {
      response = await options.fetch(`${API_BASE}${path}`, {
        method: body === undefined ? "GET" : "POST", credentials: "omit", cache: "no-store",
        signal: AbortSignal.timeout(12000),
        headers: { ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...(authenticated ? { Authorization: `Bearer ${token}` } : {}) },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
    } catch {
      throw new Error("Backend unreachable or timed out. Check network, backend availability and CORS permissions.");
    }
    if (response.status === 401) {
      options.storage.removeItem(SESSION_KEY);
      options.onUnauthorized?.();
    }
    if (!response.ok) throw new Error(`Backend HTTP ${response.status}. ${response.status === 401 ? "Session expired or code invalid; get a new owner code." : "Request failed; no changes confirmed."}`);
    if (response.status === 204) return null;
    try { return await response.json(); }
    catch { throw new Error("Backend returned invalid JSON. No substitute data has been loaded."); }
  }
  return {
    async drafts(): Promise<DraftList> {
      const value=await request('/drafts');
      if(!record(value)||!Array.isArray(value.drafts)||typeof value.posting_paused!=='boolean'||typeof value.blocker!=='string'||!value.drafts.every(d=>record(d)&&typeof d.item_id==='string'&&typeof d.version==='number'&&typeof d.caption==='string'&&typeof d.binding==='string'&&typeof d.can_act==='boolean')) throw new Error('Draft contract mismatch. No substitute drafts loaded.');
      return value as DraftList;
    },
    async draftImage(item:string,version:number):Promise<Blob> {
      const token=options.storage.getItem(SESSION_KEY);
      if(!token) throw new Error('Sign in with a new owner code.');
      let response:Response;
      try {response=await options.fetch(`${API_BASE}/drafts/${encodeURIComponent(item)}/${version}/image`,{headers:{Authorization:'Bearer '+token},credentials:'omit',cache:'no-store',signal:AbortSignal.timeout(12000)});}
      catch {throw new Error('Private image unreachable. Refresh to retry.');}
      if(response.status===401){options.storage.removeItem(SESSION_KEY);options.onUnauthorized?.();}
      if(!response.ok)throw new Error(`Private image HTTP ${response.status}. Sign in or refresh; no public fallback.`);
      const blob=await response.blob();if(!blob.type.startsWith('image/jpeg'))throw new Error('Private image is not a JPEG.');return blob;
    },
    async draftAction(item:string,version:number,action:string,binding:string):Promise<{status:string;text:string}> {
      if(!['A','B','R'].includes(action)||!(/^[a-f0-9]{64}$/).test(binding)) throw new Error('Invalid exact-version action.');
      return await request(`/drafts/${encodeURIComponent(item)}/${version}/action`,{action,binding}) as {status:string;text:string};
    },
    async integrationSetup(): Promise<IntegrationSetup> { return parseSetup(await request("/integrations/setup")); },
    async saveIntegrationSetup(input: SetupInput): Promise<IntegrationSetup> {
      await request("/integrations/setup", input);
      return parseSetup(await request("/integrations/setup"));
    },
    async copyVerifyToken(writeText: (text: string) => Promise<void>): Promise<void> {
      const result = await request("/integrations/verify-token", {});
      const command = 'docker compose exec app python control/webhook_operator.py --show-verification-token';
      if (!record(result) || result.retrieval_command !== command) throw new Error("Private retrieval command unavailable. Nothing copied.");
      await writeText(command);
    },
    hasSession: () => Boolean(options.storage.getItem(SESSION_KEY)),
    async state(): Promise<DashboardState> { return parseState(await request("/state")); },
    async control(action: string, conversationId?: string): Promise<DashboardState> {
      if (!["pause_dms", "resume_dms", "pause_posts", "resume_posts", "takeover", "release"].includes(action)) throw new Error("Unsupported control action.");
      if (["takeover", "release"].includes(action) && !conversationId) throw new Error("A conversation ID is required.");
      await request("/control", { action, ...(conversationId ? { conversation_id: conversationId } : {}) });
      return parseState(await request("/state"));
    },
    async logout() {
      try { await request("/logout", {}); }
      finally { options.storage.removeItem(SESSION_KEY); }
    },
    async login(code: string) {
      const result = await request("/session", { code }, false);
      if (!record(result) || typeof result.token !== "string" || !result.token || typeof result.expires_in !== "number" || result.expires_in <= 0) {
        throw new Error("Backend session contract mismatch. No session has been stored.");
      }
      options.storage.setItem(SESSION_KEY, result.token);
    },
  };
}
export type Api = ReturnType<typeof createApi>;
