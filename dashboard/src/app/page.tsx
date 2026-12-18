"use client";

import { useState, useSyncExternalStore } from "react";
import { createApi } from "../lib/api";
import { createDashboard } from "../lib/dashboard";
import { DashboardView } from "./dashboard";

const subscribeHydration = () => () => {};
function BrowserDashboard() {
  const [dashboard] = useState(() => createDashboard(createApi({ storage: window.sessionStorage, fetch: window.fetch.bind(window) }), {
    visibility: document,
    setInterval: (callback, delay) => window.setInterval(callback, delay),
    clearInterval: id => window.clearInterval(id as number),
    now: () => new Date().toISOString(),
  }));
  return <DashboardView dashboard={dashboard}/>;
}
export default function Home() {
  const hydrated = useSyncExternalStore(subscribeHydration, () => true, () => false);
  return hydrated ? <BrowserDashboard/> : <main className="login-shell"><div className="card"><h1>NexasAiOps</h1><p>Loading owner workspace…</p><noscript>JavaScript is required to authenticate with the shared backend.</noscript></div></main>;
}
