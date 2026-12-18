"""Short-lived exact-approved JPEG staging for Meta; never serves private drafts."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import hashlib,hmac,os,secrets,time
from pathlib import Path
from content_drafts import Drafts,digest
BASE=PUBLIC_URL + "/api"
def key(directory):
 p=Path(directory)/'approved-media-signing.key'
 try:return p.read_bytes()
 except FileNotFoundError:
  value=secrets.token_bytes(32)
  try:
   fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
  except FileExistsError:return p.read_bytes()
  with os.fdopen(fd,'wb') as f:f.write(value)
  return value
def signature(directory,item,version,expiry,sha):
 return hmac.new(key(directory),f'{item}:{version}:{expiry}:{sha}'.encode(),hashlib.sha256).hexdigest()
def stage(store,row):
 drafts=Drafts(store);live=drafts.get(row['item_id'],row['version'])
 with store._db() as db:
  drafts._latest(db,live)
  if (live['status']!='preparing' or live['approved_binding']!=live['binding'] or live['expires_at']<=store.clock()
      or db.execute('SELECT posts_paused FROM controls WHERE id=1').fetchone()[0]):raise ValueError('Exact active approval required for staging')
 expiry=min(int(store.clock()+900),int(live['expires_at']))
 sig=signature(Path(store.db_path).parent,row['item_id'],row['version'],expiry,row['image_digest'])
 return f"{BASE}/approved-media/{row['item_id']}/{row['version']}/{expiry}/{sig}.jpg"
def read(store,item,version,expiry,sig):
 if expiry<=store.clock() or expiry>store.clock()+901:raise ValueError('Expired media')
 drafts=Drafts(store);row=drafts.get(item,version)
 with store._db() as db:
  drafts._latest(db,row)
 if (row['status'] not in ('preparing','sending','published') or row['approved_binding']!=row['binding']
     or row['expires_at']<=store.clock() or digest(row['image'])!=row['image_digest']):raise ValueError('Unapproved media')
 expected=signature(Path(store.db_path).parent,item,version,expiry,row['image_digest'])
 if not hmac.compare_digest(expected,sig):raise ValueError('Invalid media signature')
 return row['image']
