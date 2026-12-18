import tempfile,unittest
from pathlib import Path
from core import Store

class PublicDefaults(unittest.TestCase):
    def test_fresh_database_starts_paused_and_contains_no_account_data(self):
        with tempfile.TemporaryDirectory() as directory:
            store=Store(Path(directory)/'state.sqlite3')
            state=store.status()
            self.assertEqual(state['controls'],{'dm_paused':True,'posts_paused':True})
            self.assertEqual(state['conversations'],[])
            self.assertEqual(state['queue'],[])
            self.assertEqual(state['usage']['ai_calls'],0)
