"use client";
/* eslint-disable @next/next/no-img-element -- Authenticated private JPEG blob URLs, never public unapproved media. */
import React,{useCallback,useEffect,useState} from 'react';
import type {Dashboard} from '../lib/dashboard';
import type {Draft,DraftList} from '../lib/api';
function PrivatePreview({draft,dashboard}:{draft:Draft;dashboard:Dashboard}){
 const [image,setImage]=useState<string|null>(null);const [error,setError]=useState<string|null>(null);
 useEffect(()=>{let active=true;let url:string|null=null;
 if(draft.image_path)dashboard.draftImage(draft.item_id,draft.version).then(blob=>{url=URL.createObjectURL(blob);if(active)setImage(url);else URL.revokeObjectURL(url);}).catch(e=>{if(active)setError(e instanceof Error?e.message:'Private image failed');});
 return()=>{active=false;if(url)URL.revokeObjectURL(url);};},[dashboard,draft.item_id,draft.version,draft.image_path]);
 if(!draft.image_path)return <p>No publishable JPEG for this version.</p>;
 if(error)return <p role="alert" className="error">{error}</p>;
 return image?<img className="draft-image" src={image} alt={`Private JPEG draft ${draft.item_id} version ${draft.version}`}/>:<p>Loading authenticated private image…</p>;
}
export function PostingDrafts({dashboard}:{dashboard:Dashboard;disabled:boolean}){
 const [data,setData]=useState<DraftList|null>(null);const [error,setError]=useState<string|null>(null);
 const [search,setSearch]=useState('');const [history,setHistory]=useState(false);
 const load=useCallback(async()=>{try{setData(await dashboard.drafts());setError(null);}catch(e){setError(e instanceof Error?e.message:'Draft backend unavailable');}},[dashboard]);
 useEffect(()=>{const first=setTimeout(()=>{void load();},0);const timer=setInterval(()=>{if(document.visibilityState==='visible')void load();},15000);return()=>{clearTimeout(first);clearInterval(timer);};},[load]);
 const items=data?.drafts.filter(d=>(history||d.latest)&&`${d.item_id} ${d.version} ${d.caption} ${d.status}`.toLowerCase().includes(search.toLowerCase()))??[];
 return <section className="card posting-drafts"><div className="section-heading"><div><h3>Private image drafts — read only</h3><p>Telegram alone: Approve / Deny each exact post. Overview alone: master Pause / Resume. Saved valid approvals dispatch automatically when resumed.</p></div><button onClick={()=>void load()}>Refresh drafts</button></div>
 {error&&<div className="error" role="alert">{error} Refresh to recover current server state.</div>}
 {data&&<><strong>{data.posting_paused?'Posting paused':'Master active — exact approved drafts dispatch automatically'}</strong><p className="fine">{data.blocker}</p>
 <label htmlFor="draft-search">Search drafts</label><input id="draft-search" type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search ID, caption or state…"/>
 <label className="draft-history"><input type="checkbox" checked={history} onChange={e=>setHistory(e.target.checked)}/> Show superseded versions</label>
 {items.length===0?<p className="empty">No drafts match this search or no owner drafts exist.</p>:items.map(draft=><article className="draft-card" key={`${draft.item_id}:${draft.version}`}>
 <div className="draft-visual"><PrivatePreview draft={draft} dashboard={dashboard}/></div><div className="draft-detail"><h4>{draft.item_id} · Version {draft.version}</h4><span className="badge">State: {draft.status} · {draft.approval}</span>
 <p className="fine">Account ID: {draft.account_id}</p><p className="eyebrow">Exact caption</p><pre className="draft-caption">{draft.caption}</pre>
 <p className="fine">Approval expires: {draft.expires_at?new Date(draft.expires_at*1000).toLocaleString():'Not issued'}</p>
 <details><summary>Exact image SHA-256 / binding</summary><pre className="draft-digest">{draft.image_digest}{'\n'}{draft.binding}</pre></details>
 {draft.error&&<p className="error">{draft.error}</p>}{draft.dispatch_status&&<p className="fine">Publish dispatch: {draft.dispatch_status}</p>}
 {draft.published_url&&<a href={draft.published_url} target="_blank" rel="noreferrer">View verified published post</a>}</div></article>)}</>}
 {!data&&!error&&<p>Loading private drafts…</p>}</section>;
}
