import test from 'node:test';
import assert from 'node:assert/strict';
import {createApi,API_BASE,SESSION_KEY} from '../src/lib/api.ts';
const draft={item_id:'f6d7a1a3966c',version:2,latest:true,status:'previewed',caption:'Exact caption',account_id:'YOUR_ACCOUNT_ID',image_digest:'a'.repeat(64),binding:'b'.repeat(64),image_path:'/drafts/f6d7a1a3966c/2/image',expires_at:2000000000,approved_at:null,approval:'not_approved',can_act:true,posting_paused:true,error:null,published_url:null};
function storage(){const m=new Map([[SESSION_KEY,'synthetic-owner-session']]);return {getItem:k=>m.get(k)||null,setItem:(k,v)=>m.set(k,v),removeItem:k=>m.delete(k)};}

test('draft listing, private blob and exact action share bearer session without query credentials',async()=>{
 const calls=[];const api=createApi({storage:storage(),fetch:async(url,options)=>{calls.push([url,options]); if(url.endsWith('/image'))return new Response(new Uint8Array([255,216,255]),{headers:{'Content-Type':'image/jpeg'}}); if(url.endsWith('/action'))return Response.json({status:'queued',text:'Queued'}); return Response.json({drafts:[draft],posting_paused:true,blocker:'Paused'});}});
 assert.equal((await api.drafts()).drafts[0].version,2);
 assert.equal((await api.draftImage(draft.item_id,2)).type,'image/jpeg');
 await api.draftAction(draft.item_id,2,'B',draft.binding);
 for(const [url,options] of calls){assert.ok(url.startsWith(API_BASE));assert.equal(options.headers.Authorization,'Bearer synthetic-owner-session');assert.equal(options.cache,'no-store');assert.ok(!url.includes('?'));}
 assert.deepEqual(JSON.parse(calls[2][1].body),{action:'B',binding:draft.binding});
});

test('image failure is visible and unauthorized image fetch revokes session',async()=>{
 const s=storage();const api=createApi({storage:s,fetch:async()=>new Response('',{status:401})});
 await assert.rejects(api.draftImage(draft.item_id,2),/401/);assert.equal(s.getItem(SESSION_KEY),null);
});

test('invalid action fails before HTTP; malformed lists do not manufacture drafts',async()=>{
 const api=createApi({storage:storage(),fetch:async()=>Response.json({drafts:'wrong'})});
 await assert.rejects(api.draftAction(draft.item_id,2,'resume_all',draft.binding));
 await assert.rejects(api.drafts(),/contract/);
});
