"""Offline adapter verification; synthetic Instagram responses are not publishing evidence."""
import unittest
from unittest.mock import Mock
from test_content_drafts import DraftTests
from test_content_media import image_bytes


class PublisherTests(unittest.TestCase):
    setUp = DraftTests.setUp
    drafts = DraftTests.drafts
    previewed = DraftTests.previewed
    decide = DraftTests.decide

    def test_bad_format_rejected_before_network_or_staging_even_if_approved(self):
        from content_publish import InstagramPublisher
        from content_drafts import digest
        for raw in (image_bytes('PNG'), b'fake jpeg', image_bytes('JPEG',(640,100)), image_bytes('JPEG')+b'0'*8_000_001):
            with self.subTest(size=len(raw)):
                drafts = self.drafts()
                row = drafts.create(raw, 'caption')
                self.decide(drafts,row,self.previewed(drafts,row))
                transport, upload = Mock(), Mock()
                transport.request.return_value = (200, {'id':'wrong'})
                with self.assertRaises(ValueError):
                    InstagramPublisher(transport,upload).prepare(drafts.get(row['item_id'],1))
                transport.request.assert_not_called()
                upload.assert_not_called()

    def test_adapter_stages_exact_bytes_after_approval_and_checks_account(self):
        from content_publish import InstagramPublisher
        drafts = self.drafts()
        row = drafts.create(image_bytes('JPEG'), 'exact caption')
        transport = Mock()
        upload = Mock(return_value='https://signed-staging.example/exact.png')
        publisher = InstagramPublisher(transport=transport, uploader=upload)
        with self.assertRaises(ValueError):
            publisher.prepare(row)
        upload.assert_not_called()
        self.decide(drafts, row, self.previewed(drafts, row))
        row = drafts.get(row['item_id'], 1)
        transport.request.side_effect = [(200,{'id':row['account_id'],'username':'example_business'}),
                                         (200,{'id':'container'}), (200,{'status_code':'FINISHED'})]
        self.assertEqual(publisher.prepare(row), 'container')
        upload.assert_called_once_with(row['image'], row['image_digest'])
        request = transport.request.call_args_list[1]
        self.assertEqual(request.args, ('POST', row['account_id'] + '/media'))
        self.assertEqual(request.kwargs['data']['caption'], 'exact caption')
        transport.request.side_effect = [(200,{'id':'published-id'})]
        self.assertEqual(publisher.publish('container'), 'published-id')
        self.assertEqual(transport.request.call_args.args[1], row['account_id'] + '/media_publish')

    def test_verified_canonical_namespace_used_without_changing_approved_binding(self):
        import json,hashlib
        from pathlib import Path
        from content_publish import InstagramPublisher
        drafts=self.drafts();row=drafts.create(image_bytes('JPEG'),'caption')
        self.decide(drafts,row,self.previewed(drafts,row));row=drafts.get(row['item_id'],1)
        transport=Mock();transport.credentials.return_value='synthetic-token'
        mapping=Path(self.tmp.name)/'map.json'
        mapping.write_text(json.dumps(dict(request_account_id=row['account_id'],graph_account_id='40110755935178335',username='example_business',token_sha256=hashlib.sha256(b'synthetic-token').hexdigest())))
        transport.request.side_effect=[(200,dict(id='40110755935178335',username='example_business')),(200,dict(id='container')),(200,dict(status_code='FINISHED'))]
        publisher=InstagramPublisher(transport,Mock(return_value='https://staged.example/image.jpg'),mapping_path=mapping)
        self.assertEqual(publisher.prepare(row),'container')
        self.assertEqual(transport.request.call_args_list[1].args[1],'40110755935178335/media')
        self.assertEqual(drafts.get(row['item_id'],1)['binding'],row['binding'])

    def test_wrong_account_never_uploads_or_publishes(self):
        from content_publish import InstagramPublisher
        drafts = self.drafts()
        row = drafts.create(image_bytes('JPEG'), 'caption')
        self.decide(drafts, row, self.previewed(drafts, row))
        transport, upload = Mock(), Mock()
        transport.request.return_value = (200, {'id':'wrong', 'username':'example_business'})
        publisher = InstagramPublisher(transport=transport, uploader=upload)
        with self.assertRaises(ValueError):
            publisher.prepare(drafts.get(row['item_id'], 1))
        upload.assert_not_called()
        self.assertEqual(transport.request.call_count, 1)


if __name__ == '__main__':
    unittest.main()
