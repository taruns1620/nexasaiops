"""Dedicated Telegram poller; only the configured private owner may act."""
import asyncio, json, os
from settings import OWNER_ID, BOT_USERNAME, PROFILE
from content_buttons import act
from content_drafts import Drafts

class Bot:
    def __init__(self,store):
        self.store=store; self.token=os.environ.get('TELEGRAM_BOT_TOKEN',''); self.task=None; self.offset=0
    async def call(self,method,body):
        response=await self.client.post('https://api.telegram.org/bot'+self.token+'/'+method,json=body)
        result=response.json()
        if not result.get('ok'):raise ValueError('Telegram request failed')
        return result['result']
    async def start(self):
        if not self.token:return
        if not OWNER_ID.isdecimal() or not BOT_USERNAME:raise ValueError('Telegram owner ID and bot username are required')
        import httpx
        self.client=httpx.AsyncClient(timeout=35,follow_redirects=False)
        me=await self.call('getMe',{})
        if me.get('username','').lower()!=BOT_USERNAME.lower():raise ValueError('Wrong Telegram bot')
        webhook=await self.call('getWebhookInfo',{})
        if webhook.get('url'):raise ValueError('Use a fresh bot without an existing webhook')
        pending=await self.call('getUpdates',{'offset':-1,'timeout':0})
        if pending:self.offset=pending[-1]['update_id']+1
        self.task=asyncio.create_task(self.run())
    async def run(self):
        while True:
            try:
                updates=await self.call('getUpdates',{'offset':self.offset,'timeout':25,'allowed_updates':['message','callback_query']})
                for update in updates:
                    self.offset=update['update_id']+1
                    query=update.get('callback_query'); msg=(query or {}).get('message') or update.get('message') or {}
                    sender=(query or msg).get('from') or {}; chat=msg.get('chat') or {}
                    if str(sender.get('id'))!=OWNER_ID or str(chat.get('id'))!=OWNER_ID or sender.get('is_bot') is not False or chat.get('type')!='private':continue
                    identity=dict(owner_id=OWNER_ID,chat_id=OWNER_ID,chat_type='private',profile=PROFILE,bot_username=BOT_USERNAME,is_bot=False)
                    text=msg.get('text',''); answer=None
                    try:
                        if query:
                            _,choice,item,version,code=query.get('data','').split(':')
                            result=await asyncio.to_thread(act,Drafts(self.store),item,int(version),code,choice,identity,photo_message_id=msg.get('message_id'))
                            answer=result['text']
                            await self.call('answerCallbackQuery',{'callback_query_id':query['id'],'text':'Saved'})
                        elif text=='/login':answer='Owner login code (valid 5 minutes):\n'+self.store.issue_code(OWNER_ID)
                        elif text=='/status':answer=json.dumps(self.store.status()['controls'])
                        elif text.startswith('/nexas '):
                            _,choice,item,version,code=text.split()
                            answer=(await asyncio.to_thread(act,Drafts(self.store),item,int(version),code,choice,identity))['text']
                        else:answer='Commands: /login, /status. Approve or deny a post using its private preview. Pause or resume in the dashboard.'
                    except (ValueError,KeyError,TypeError):answer='Action rejected: expired, superseded, invalid, or already used. Inspect the dashboard before retrying.'
                    if answer:await self.call('sendMessage',{'chat_id':OWNER_ID,'text':answer,'protect_content':True})
            except asyncio.CancelledError:raise
            except Exception:
                self.store.add_alert('telegram_unavailable','Telegram connection failed; no automatic action replay.')
                await asyncio.sleep(10)
    async def stop(self):
        if self.task:
            self.task.cancel()
            try:await self.task
            except asyncio.CancelledError:pass
        if hasattr(self,'client'):await self.client.aclose()
