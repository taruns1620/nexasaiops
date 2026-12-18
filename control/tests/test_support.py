"""Isolated regression fixtures; active legacy fixtures opt in explicitly."""
import os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
for k,v in {'INSTAGRAM_ACCOUNT_ID':'11111111111111111','INSTAGRAM_APP_ID':'2222222222222222','META_PARENT_APP_ID':'3333333333333333','TELEGRAM_OWNER_ID':'123456789','TELEGRAM_BOT_USERNAME':'ExampleNexasBot','INSTAGRAM_USERNAME':'example_business'}.items():os.environ[k]=v
from core import Store as BaseStore
class Store(BaseStore):
    def __init__(self,*args,**kwargs):
        existed=Path(args[0] if args else kwargs.get('db_path','./data/control.sqlite3')).exists()
        super().__init__(*args,**kwargs)
        # Exported regressions model an explicitly activated workspace.
        if not existed:
            with self._db() as db:db.execute('UPDATE controls SET dm_paused=0,posts_paused=0 WHERE id=1')
