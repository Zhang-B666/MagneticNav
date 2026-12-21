"""Swiss federal classified lidar tiles. Store verified archives for offline processing."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
import shutil
import threading
import time
import requests
from rasterio.warp import transform_bounds

BASE='https://data.geo.admin.ch'
LOCK=threading.Lock()

def catalog(crs,bounds):
    area=transform_bounds(crs,4326,*bounds)
    w,s,e,n=transform_bounds(crs,2056,*bounds)
    url=BASE+'/api/stac/v0.9/collections/ch.swisstopo.swisssurface3d/items'
    r=requests.get(url,params={'bbox':','.join(map(str,area)), 'limit':100},timeout=25)
    r.raise_for_status()
    entries={}
    for f in r.json()['features']:
        item=f['id']
        match=re.fullmatch(r'swisssurface3d_(\d{4})_(\d{4})-(\d{4})',item)
        if not match:continue
        year,x,y=map(int,match.groups())
        if x*1000>=e or (x+1)*1000<=w or y*1000>=n or (y+1)*1000<=s:continue
        for suffix in ('.las.zip','.copc.laz','.laz'):
            name=item+'_2056_5728'+suffix
            data=f['assets'].get(name,{})
            checksum=data.get('checksum:multihash','').lower()
            if not re.fullmatch('1220[a-f0-9]{64}',checksum):continue
            if year>entries.get((x,y),{}).get('year',0):
                entries[x,y]=dict(name=name,year=year,sha256=checksum[4:],url=BASE+'/ch.swisstopo.swisssurface3d/'+item+'/'+name)
    if len(entries)!=(int(e//1000)-int(w//1000)+1)*(int(n//1000)-int(s//1000)+1):
        raise ValueError('该测区没有完整的可校验原始点云覆盖')
    if len(entries)>4:raise ValueError('请缩小范围到 4 个点云分区以内')
    return sorted(entries.values(),key=lambda a:a['name'])


def fetch(folder,item):
    target=folder/item['name']
    def verified(p):
        with p.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()==item['sha256']
    if target.exists() and verified(target):return target
    partial=target.with_suffix(target.suffix+'.partial')
    for retry in range(4):
        start=partial.stat().st_size if partial.exists() else 0
        if start and verified(partial):
            partial.replace(target)
            return target
        try:
            with requests.get(item['url'],stream=True,timeout=(12,60),headers={'Range':f'bytes={start}-','Accept-Encoding':'identity'}) as response:
                response.raise_for_status()
                append=response.status_code==206 and start>0
                if response.status_code==206 and not response.headers.get('Content-Range','').startswith(f'bytes {start}-'):
                    raise ValueError('分块数据不匹配')
                with partial.open('ab' if append else 'wb') as out:
                    for chunk in response.iter_content(512*1024):
                        if out.tell()>900_000_000 or shutil.disk_usage(folder).free<1_000_000_000:
                            raise ValueError('分块过大或磁盘不足，至少保留 1 GB 空间')
                        out.write(chunk)
            if verified(partial):
                partial.replace(target)
                return target
            if response.status_code!=206 or response.headers['Content-Range'].endswith('/'+str(partial.stat().st_size)):
                partial.write_bytes(b'')
        except requests.RequestException:
            if retry==3:raise
            time.sleep(retry+1)
    raise ValueError('点云未通过官方 SHA-256 校验，请重试')


def download(folder,entries):
    folder.mkdir(exist_ok=True,parents=True)
    with LOCK,ThreadPoolExecutor(2) as pool:
        return list(pool.map(lambda entry:fetch(folder,entry),entries))
