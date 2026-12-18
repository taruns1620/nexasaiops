"""Exact approved-image publisher. No cron, generation, legacy manifest or automatic retry."""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import base64
import json
import os
import sys
import time
from pathlib import Path
from content_drafts import ACCOUNT, Drafts, digest, binding
from content_media import validate_jpeg


class InstagramPublisher:
    def __init__(self, transport=None, uploader=None, mapping_path=None):
        if transport is None:
            from direct_runtime import MetaTransport
            transport = MetaTransport(str(DATA_DIR))
        self.transport = transport
        self.uploader = uploader
        self.publish_account=ACCOUNT
        self.mapping_path=Path(mapping_path or str(DATA_DIR / "publishing-account-map.json"))

    def _request(self, method, node, **kwargs):
        if method=='POST' and node.endswith('/media_publish'):
            kwargs.setdefault('timeout',90)
        status, data = self.transport.request(method, node, **kwargs)
        if status != 200 or not isinstance(data, dict) or data.get('error'):
            raise ValueError('Instagram request not confirmed; reconcile, never retry automatically')
        return data

    def prepare(self, row):
        if (row.get('approved_binding') != row['binding'] or row['account_id'] != ACCOUNT
                or digest(row['image']) != row['image_digest']
                or binding(row['image_digest'],row['caption'],row['account_id']) != row['binding']):
            raise ValueError('Exact owner approval missing')
        validate_jpeg(row['image'])
        profile = self._request('GET', ACCOUNT, params={'fields':'id,username'})
        if profile.get('username') != USERNAME:
            raise ValueError('publishing_account_username_mismatch')
        if profile.get('id') != ACCOUNT:
            import hashlib
            try:mapping=json.loads(self.mapping_path.read_text())
            except (OSError,ValueError):raise ValueError('publishing_account_namespace_mapping_required') from None
            if (mapping.get('request_account_id')!=ACCOUNT or mapping.get('graph_account_id')!=profile.get('id')
                    or mapping.get('username')!=profile.get('username')
                    or mapping.get('token_sha256')!=hashlib.sha256(self.transport.credentials().encode()).hexdigest()):
                raise ValueError('publishing_account_namespace_mapping_changed')
            self.publish_account=profile['id']
        if self.uploader is not None:
            url = self.uploader(row['image'], row['image_digest'])
        else:
            from core import Store
            from content_staging import stage
            url = stage(Store(),row)
            import httpx
            with httpx.Client(timeout=30,follow_redirects=False) as client:
                response=client.get(url)
                if response.status_code!=200 or digest(response.content)!=row['image_digest']:
                    raise ValueError('approved_media_readback_failed')
        container = self._request('POST', self.publish_account + '/media', data={'image_url':url,'caption':row['caption']})['id']
        for _ in range(30):
            state = self._request('GET', container, params={'fields':'status_code'})
            if state.get('status_code') == 'FINISHED':
                return str(container)
            if state.get('status_code') != 'IN_PROGRESS':
                raise ValueError('Container not ready')
            time.sleep(2)
        raise ValueError('Container readiness timeout')

    def publish(self, container):
        return str(self._request('POST', self.publish_account + '/media_publish', data={'creation_id':container})['id'])

    def readback(self, media_id):
        return self._request('GET', media_id, params={'fields':'id,caption,username,permalink,timestamp,media_type'})

    def lookup(self,row):
        """Recover a lost publish response using GETs only; never repeat media_publish."""
        if not row.get('container_id') or row.get('approved_binding')!=row['binding']:
            return None
        # A lost publish response is kept uncertain; no speculative resend or CDN fetch.
        return None

    def close(self):
        self.transport.close()


if __name__ == '__main__':
    import argparse
    from core import Store
    parser = argparse.ArgumentParser()
    parser.add_argument('item')
    parser.add_argument('version', type=int)
    parser.add_argument('--reconcile', action='store_true')
    args = parser.parse_args()
    adapter = None
    try:
        drafts = Drafts(Store())
        adapter = InstagramPublisher()
        result = (drafts.reconcile if args.reconcile else drafts.publish)(args.item, args.version, adapter)
        print(json.dumps(result))
    except Exception:
        print(json.dumps({'status':'blocked','detail':'Owner preview/approval, account access or exact version unavailable; inspect private draft status.'}))
        raise SystemExit(1)
    finally:
        if adapter is not None:
            adapter.close()
