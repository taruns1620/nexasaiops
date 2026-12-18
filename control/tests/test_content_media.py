"""Local real-image validation; no provider, Telegram or Instagram network."""
import io
import sys
import unittest
from pathlib import Path
from PIL import Image
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def image_bytes(fmt='PNG', size=(640,640), mode='RGB'):
    out = io.BytesIO()
    Image.new(mode, size, 'white').save(out, fmt)
    return out.getvalue()


class MediaTests(unittest.TestCase):
    def test_png_is_actually_encoded_as_srgb_jpeg(self):
        from content_media import normalize_for_instagram, validate_jpeg
        source = image_bytes()
        result = normalize_for_instagram(source)
        self.assertNotEqual(source, result)
        with Image.open(io.BytesIO(result)) as image:
            self.assertEqual(image.format, 'JPEG')
            self.assertEqual(image.mode, 'RGB')
            self.assertEqual(image.size, (640,640))
            self.assertIn('icc_profile', image.info)
            image.verify()
        self.assertEqual(validate_jpeg(result)['mime'], 'image/jpeg')
        self.assertEqual(normalize_for_instagram(result), result)

    def test_reject_nonjpeg_corrupt_oversize_and_bad_aspect(self):
        from content_media import validate_jpeg, normalize_for_instagram
        for raw in (b'not jpeg', image_bytes(), image_bytes('JPEG',(640,100)),
                    image_bytes('JPEG',(320,500)), image_bytes('JPEG',(100,100)),
                    image_bytes('JPEG',(1500,1500)), image_bytes('JPEG')+b'0'*8_000_001):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                validate_jpeg(raw)
        with self.assertRaises(ValueError):
            normalize_for_instagram(image_bytes(size=(1000,100)))

    def test_png_revision_supersedes_code_preserves_original_and_exact_caption(self):
        from test_content_drafts import DraftTests
        from content_drafts import Drafts,digest
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            from test_support import Store
            store=Store(Path(tmp)/'private/control.sqlite3')
            drafts=Drafts(store)
            original=image_bytes()
            old=drafts.create(original,'unchanged exact caption')
            code=drafts.begin_preview(old['item_id'],1)
            drafts.finish_preview(old['item_id'],1,dict(chat_id=123456789,image_message_id=1,approval_message_id=2,image_digest=old['image_digest'],verified=True))
            new=drafts.create_normalized(old['image'],old['caption'],item_id=old['item_id'])
            self.assertEqual(new['version'],2)
            self.assertEqual(new['caption'],old['caption'])
            self.assertNotEqual(new['image_digest'],old['image_digest'])
            self.assertEqual(drafts.get(old['item_id'],1)['image'],original)
            self.assertEqual(drafts.get(old['item_id'],1)['status'],'superseded')
            self.assertIsNone(drafts.get(old['item_id'],1)['nonce_digest'])
            with store._db() as db:
                self.assertEqual(db.execute('SELECT image FROM content_source_artifacts WHERE digest=?',(digest(original),)).fetchone()['image'],original)
            with self.assertRaises(ValueError):
                DraftTests.decide(self,drafts,old,code)

    def test_normalization_resizes_without_cropping_and_composites_alpha(self):
        from content_media import normalize_for_instagram, validate_jpeg
        result = normalize_for_instagram(image_bytes(size=(2000,2000), mode='RGBA'))
        self.assertEqual(validate_jpeg(result)['width'], 1440)
        self.assertEqual(validate_jpeg(result)['height'], 1440)
        self.assertEqual(validate_jpeg(normalize_for_instagram(image_bytes(size=(100,100))))['width'],320)


if __name__ == '__main__':
    unittest.main()
