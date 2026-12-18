"""Synthetic Telegram/private-preview tests; no live network calls."""
import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from PIL import Image
from test_content_drafts import DraftTests
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class DeliveryTests(unittest.TestCase):
    setUp = DraftTests.setUp
    drafts = DraftTests.drafts
    def test_delivery_checks_bot_and_downloads_exact_original_before_approval(self):
        from content_preview import deliver
        from test_content_media import image_bytes
        import json
        drafts = self.drafts()
        row = drafts.create_normalized(image_bytes(), 'Exact caption')
        client = Mock()
        responses = [
            {'ok':True,'result':{'username':'ExampleNexasBot','id':123}},
            {'ok':True,'result':{'chat':{'id':123456789},'message_id':10,'document':{'file_id':'original'}}},
            {'ok':True,'result':{'file_path':'documents/original.jpg'}},
            {'ok':True,'result':{'chat':{'id':123456789},'message_id':11,'photo':[{'file_id':'display','width':640,'height':640}]}},
            {'ok':True,'result':{'file_path':'photos/display.jpg'}},
            {'ok':True,'result':{'chat':{'id':123456789},'message_id':12}},
        ]
        def post(url, **kwargs):
            state = drafts.get(row['item_id'],1)
            if url.endswith('/sendDocument'):
                self.assertEqual(state['status'],'preview_sending')
                self.assertTrue(json.loads(state['preview_receipt'])['document_attempting'])
            if url.endswith('/sendPhoto'):
                self.assertTrue(json.loads(state['preview_receipt'])['photo_attempting'])
                self.assertEqual(kwargs['files']['photo'][2],'image/jpeg')
                self.assertTrue(kwargs['files']['photo'][0].endswith('.jpg'))
                buttons=json.loads(kwargs['data']['reply_markup'])['inline_keyboard']
                self.assertEqual([b['text'] for b in buttons[0]],['Allow & post','Deny'])
            reply=responses.pop(0)
            return SimpleNamespace(json=lambda:reply)
        client.post.side_effect=post
        client.get.return_value=SimpleNamespace(content=row['image'],raise_for_status=lambda:None)
        receipt=deliver(drafts,row['item_id'],1,'synthetic-token',client)
        self.assertTrue(receipt['verified'])
        self.assertTrue(receipt['photo_readback_verified'])
        self.assertEqual(receipt['photo_message_id'],11)
        self.assertEqual(receipt['approval_message_id'],12)
        self.assertEqual(drafts.get(row['item_id'],1)['status'],'previewed')
        document_call=client.post.call_args_list[1]
        self.assertEqual(document_call.kwargs['files']['document'][1],row['image'])
        self.assertEqual(document_call.kwargs['files']['document'][2],'image/jpeg')
        notice=client.post.call_args.kwargs['json']['text']
        self.assertNotIn('parse_mode',client.post.call_args.kwargs['json'])
        self.assertIn('Exact caption',notice)
        self.assertIn(row['image_digest'],notice)
        self.assertIn('/nexas A '+row['item_id']+' 1 ',notice)
        self.assertNotIn('tg://',notice)
        self.assertNotIn('synthetic-token',notice)
        with self.assertRaises(ValueError):
            deliver(drafts,row['item_id'],1,'synthetic-token',client)
        self.assertEqual(client.post.call_count,6)

    def test_explicit_recovery_reuses_image_revokes_old_code_and_never_resends_image(self):
        from content_preview import recover
        drafts = self.drafts()
        image = io.BytesIO()
        Image.new('RGB', (8, 8), 'blue').save(image, 'PNG')
        row = drafts.create(image.getvalue(), 'caption')
        old = drafts.begin_preview(row['item_id'], 1)
        import json
        with self.store._db() as db:
            db.execute('UPDATE content_actions SET preview_receipt=? WHERE item_id=?', (json.dumps({'chat_id':123456789,'image_message_id':10,'file_id':'existing-file','image_digest':row['image_digest'],'verified':False}), row['item_id']))
        client = Mock()
        replies = [ {'ok':True,'result':{'username':'ExampleNexasBot','id':123}},
                    {'ok':True,'result':{'file_path':'documents/file.png'}},
                    {'ok':True,'result':{'chat':{'id':123456789},'message_id':12}}]
        client.post.side_effect = [SimpleNamespace(json=lambda r=r:r) for r in replies]
        client.get.return_value = SimpleNamespace(content=image.getvalue(), raise_for_status=lambda: None)
        recover(drafts, row['item_id'], 1, 'synthetic-token', client, request_id='tg-owner-100')
        methods = [call.args[0].rsplit('/',1)[1] for call in client.post.call_args_list]
        self.assertEqual(methods, ['getMe','getFile','sendMessage'])
        self.assertEqual(drafts.get(row['item_id'], 1)['status'], 'previewed')
        with self.assertRaises(ValueError):
            DraftTests.decide(self, drafts, row, old)
        with self.assertRaises(ValueError):
            recover(drafts, row['item_id'], 1, 'synthetic-token', client, request_id='tg-owner-100')

    def test_wrong_bot_and_corrupted_image_never_enable_approval(self):
        from content_preview import deliver
        drafts = self.drafts()
        from test_content_media import image_bytes
        row = drafts.create(image_bytes('JPEG'), 'caption')
        client = Mock()
        client.post.return_value.json.return_value = {'ok': True, 'result': {'username': 'WrongBot'}}
        with self.assertRaises(ValueError):
            deliver(drafts, row['item_id'], 1, 'synthetic-token', client)
        self.assertEqual(drafts.get(row['item_id'], 1)['status'], 'draft')
        client.post.side_effect = [SimpleNamespace(json=lambda: {'ok': True, 'result': {'username': 'ExampleNexasBot', 'id': 123}}),
                                  SimpleNamespace(json=lambda: {'ok': True, 'result': {'chat': {'id': 123456789}, 'message_id': 10, 'document': {'file_id': 'f'}}}),
                                  SimpleNamespace(json=lambda: {'ok': True, 'result': {'file_path': 'image'}})]
        client.get.return_value = SimpleNamespace(content=b'corrupted', raise_for_status=lambda: None)
        with self.assertRaises(ValueError):
            deliver(drafts, row['item_id'], 1, 'synthetic-token', client)
        self.assertEqual(drafts.get(row['item_id'], 1)['status'], 'preview_sending')
        self.assertIn('image_message_id', drafts.get(row['item_id'], 1)['preview_receipt'])


if __name__ == '__main__':
    unittest.main()
