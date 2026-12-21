"""Offline transport tests. Only touches a temporary cache directory."""
from contextlib import nullcontext
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'geo_vendor')]
import reconstruction as terrain


class Reply:
    def __init__(self, body, code=200, content_range=None):
        self.body = body
        self.status_code = code
        self.headers = {}
        if content_range:
            self.headers['Content-Range'] = content_range

    def raise_for_status(self):
        if self.status_code >= 400:
            raise terrain.requests.HTTPError(response=self)

    def json(self):
        return self.body

    def iter_content(self, size):
        for chunk in self.body:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


class DownloadTests(unittest.TestCase):
    url = 'https://example.invalid/official-tile.tif'
    payload = b'abcdefghij'
    sha = hashlib.sha256(payload).hexdigest()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name)
        self.log = []
        self.get = self.enterContext(patch.object(terrain.requests,'get'))
        self.enterContext(patch.object(terrain.time,'sleep'))

    def fetch(self,*results):
        self.get.side_effect = [nullcontext(r) for r in results]
        return terrain._source(self.url,self.cache,self.sha,self.log.append)

    def test_resume_and_cache_integrity(self):
        first = Reply([b'abc',terrain.requests.ConnectionError('closed')])
        second = Reply([b'defghij'],206,'bytes 3-9/10')
        self.assertEqual(self.fetch(first,second),self.payload)
        self.assertEqual(self.get.call_args.kwargs['headers']['Range'],'bytes=3-')
        self.assertEqual(self.fetch(),self.payload)
        self.assertEqual(self.get.call_count,2)
        (self.cache/(self.sha+'.tif')).write_bytes(b'corrupt')
        self.assertEqual(self.fetch(Reply([self.payload])),self.payload)
        self.assertEqual(self.get.call_count,3)
        self.assertEqual(len(self.log),1)
        self.assertFalse(list(self.cache.glob('*.part')))

    def test_ignored_range_and_busy_origin(self):
        first = Reply([b'abc',terrain.requests.Timeout('timeout')])
        self.assertEqual(self.fetch(Reply([],503),first,Reply([self.payload])),self.payload)
        self.assertEqual(len(self.log),2)

    def test_bad_ranges_and_hash_mismatch(self):
        bad = Reply([b'abc'],206,'bytes 2-4/5')
        with self.assertRaises(terrain.requests.ConnectionError):
            self.fetch(bad,*[Reply([b'wrong'])]*3)
        self.assertFalse(list(self.cache.iterdir()))

    def test_reject_permanent_error_and_oversize(self):
        with self.assertRaises(terrain.requests.HTTPError):
            self.fetch(Reply([],404))
        self.assertEqual(self.get.call_count,1)
        large = Reply([])
        large.headers['Content-Length'] = str(terrain._LIMIT+1)
        with self.assertRaises(ValueError):
            self.fetch(large)
        self.assertFalse(list(self.cache.iterdir()))

    def test_catalog_cached_only_for_same_box(self):
        product='swissalti3d'
        item=product+'_2023_2766-1163'
        name=item+'_0.5_2056_5728.tif'
        record={'id':item,'assets':{name:{'checksum:multihash':'1220'+self.sha.upper()}}}
        areas=[(9.615,46.60,9.617,46.61),(9.620,46.60,9.630,46.61)]
        box=(2766658,1163905,2766986,1164155)
        digest={}
        self.get.side_effect=[nullcontext(Reply({'features':[record]}))]
        urls=terrain.tiles(product,areas[0],box,self.cache,digest)
        self.assertEqual(digest[urls[0]],self.sha)
        self.get.side_effect=terrain.requests.Timeout('offline')
        self.assertEqual(terrain.tiles(product,areas[0],box,self.cache),urls)
        with self.assertRaises(terrain.requests.Timeout):
            terrain.tiles(product,areas[1],box,self.cache)
        self.get.side_effect=[nullcontext(Reply({'features':[]}))]
        with self.assertRaises(ValueError):
            terrain.tiles(product,areas[0],box,self.cache)


if __name__=='__main__':
    unittest.main()
