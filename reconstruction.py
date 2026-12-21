"""Metric terrain ingestion. Original experiment assets remain immutable."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
import re
import threading
import time
import uuid

import numpy as np
import requests
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds, reproject, Resampling
from pyproj import CRS
from map_sources import HEADERS, publish, WARP_LOCK

BUILD = threading.Lock()
_LIMIT = 40_000_000
_RETRY = (408, 429, 500, 502, 503, 504)
_LOCKS = [threading.Lock() for _ in range(32)]


def _save(path, data):
    # Optional, shared between nearby selections. Never publish partial tiles.
    if path is None:
        return
    tmp = path.with_suffix('.'+uuid.uuid4().hex+'.part')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        tmp.replace(path)
    except OSError:
        logging.warning('Swiss terrain cache write failed: %s', path.name)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _catalog(endpoint, area, cache):
    params = {'bbox':','.join(map(str,area)), 'limit':100}
    key = hashlib.sha256((endpoint+'?'+params['bbox']).encode()).hexdigest()
    path = cache/(key+'.json') if cache else None
    for attempt in range(3):
        try:
            with requests.get(endpoint, params=params, headers=HEADERS, timeout=(6,14)) as result:
                result.raise_for_status()
                data = result.json()
            if not isinstance(data,dict) or not isinstance(data.get('features'),list):
                raise ValueError('高程目录响应无效')
            if data['features']:
                _save(path,json.dumps(data).encode())
            return data['features']
        except (requests.RequestException,ValueError) as error:
            response = getattr(error,'response',None)
            if response is not None and response.status_code not in _RETRY:
                raise
            if attempt==2:
                # Never substitute another box or a stale record for a
                # successful empty response. Re-check every source digest.
                if path and path.is_file():
                    data = json.loads(path.read_bytes())
                    if isinstance(data,dict) and isinstance(data.get('features'),list):
                        logging.warning('Swiss terrain catalog unavailable, using cached selection %s',key[:12])
                        return data['features']
                raise
            time.sleep(.35*(attempt+1))


def tiles(product, area, box, cache=None, digests=None):
    endpoint = 'https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.'+product+'/items'
    entries = {}
    for item in _catalog(endpoint, area, cache):
        match = re.fullmatch(re.escape(product)+r'_(\d{4})_(\d{4})-(\d{4})',item['id'])
        if not match:
            continue
        year,x,y = map(int,match.groups())
        if x*1000>=box[2] or y*1000>=box[3] or (x+1)*1000<=box[0] or (y+1)*1000<=box[1]:
            continue
        name = item['id']+'_0.5_2056_5728.tif'
        if name in item['assets'] and year>entries.get((x,y),(0,))[0]:
            url = 'https://data.geo.admin.ch/ch.swisstopo.'+product+'/'+item['id']+'/'+name
            entries[x,y] = year, url
            checksum = str(item['assets'][name].get('checksum:multihash','')).lower()
            if digests is not None and re.fullmatch('1220[0-9a-f]{64}',checksum):
                digests[url] = checksum[4:]
    if not entries or len(entries)>6:
        raise ValueError('当前范围缺少实测数据，或瓦片超过 6 块，请缩小范围')
    return sorted(v[1] for v in entries.values())


def _download(url,digest,progress):
    data=bytearray()
    deadline=time.monotonic()+150
    for attempt in range(4):
        headers={**HEADERS,'Accept-Encoding':'identity'}
        # Resume only when the provider supplied an end-to-end checksum.
        if data and digest:
            headers['Range']=f'bytes={len(data)}-'
        else:
            data.clear()
        try:
            with requests.get(url,headers=headers,timeout=(8,18),stream=True) as r:
                r.raise_for_status()
                if r.status_code==206:
                    part=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',r.headers.get('Content-Range',''))
                    if not part or int(part[1])!=len(data) or int(part[2])+1!=int(part[3]):
                        data.clear()
                        raise requests.ConnectionError('高程续传位置不匹配')
                    total=int(part[3])
                elif r.status_code==200:
                    data.clear()  # Origin ignored Range: use a fresh complete body.
                    total=int(r.headers.get('Content-Length',0))
                else:
                    raise ValueError('实测高程数据源响应无效')
                if total>_LIMIT:
                    raise ValueError('实测数据分块过大')
                for chunk in r.iter_content(131072):
                    if len(data)+len(chunk)>_LIMIT:
                        raise ValueError('实测数据分块过大')
                    if time.monotonic()>deadline:
                        raise TimeoutError('实测高程分块下载超时')
                    data.extend(chunk)
                if total and len(data)!=total:
                    raise requests.ConnectionError('高程数据未完整收到')
            if digest and hashlib.sha256(data).hexdigest()!=digest:
                data.clear()
                raise requests.ConnectionError('高程分块校验失败')
            return bytes(data)
        except requests.RequestException as error:
            response=getattr(error,'response',None)
            if response is not None and response.status_code==416 and data:
                data.clear()
            elif response is not None and response.status_code not in _RETRY:
                raise
            if attempt==3 or time.monotonic()>deadline:
                raise
            progress(f'实测高程网络波动，正在重试 · 第 {attempt+1} 次')
            time.sleep(.45*(attempt+1))


def _source(url,cache,digest,progress):
    if not cache or not digest:
        return _download(url,digest,progress)
    path=cache/(digest+'.tif')
    with _LOCKS[int(digest[:4],16)%len(_LOCKS)]:
        try:
            if path.stat().st_size<=_LIMIT:
                raw=path.read_bytes()
                if hashlib.sha256(raw).hexdigest()==digest:
                    return raw
        except OSError:
            pass
        raw=_download(url,digest,progress)
        _save(path,raw)
        return raw


def read_tile(url, target, transform, crs, cache=None, digest=None, progress=lambda _:None):
    raw=_source(url,cache,digest,progress)
    with WARP_LOCK,MemoryFile(raw) as mem, mem.open() as src:
        raw=src.read(1,masked=True).astype('float32').filled(np.nan)
        projected=np.full(target.shape,np.nan,dtype='float32')
        reproject(raw,projected,src_transform=src.transform,src_crs=src.crs,src_nodata=np.nan,
                  dst_transform=transform,dst_crs=crs,dst_nodata=np.nan,resampling=Resampling.bilinear)
    return projected


def swiss(server, lat, lon, width, height, progress=lambda msg:None, parent=None):
    if not (5.95<=lon<=10.5 and 45.8<=lat<=47.82 and 10<=min(width,height)<=max(width,height)<=1000):
        raise ValueError('瑞士实测重建支持边长 10 至 1000 米的测区')
    crs=CRS.from_proj4(f'+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m')
    # Preserve the native 0.5 m sample interval over the whole supported area.
    cols,rows=[round(d/.5)+1 for d in (width,height)]
    east,north=[np.linspace(-d/2,d/2,n) for d,n in ((width,cols),(height,rows))]
    w,h=width*cols/(cols-1),height*rows/(rows-1)
    bounds=(-w/2,-h/2,w/2,h/2)
    area=transform_bounds(crs,4326,*bounds)
    box=transform_bounds(crs,2056,*bounds)
    transform=from_bounds(*bounds,cols,rows)
    grids=[]
    links=[]
    cache=server.DATA/'terrain_cache'/'swiss'
    digests={}
    with ThreadPoolExecutor(3) as pool:
        for name,desc in [('swissalti3d','裸地'),('swisssurface3d-raster','激光雷达地表')]:
            progress('下载并配准'+desc+'高程')
            urls=tiles(name,area,box,cache,digests)
            grid=np.full((rows,cols),np.nan,dtype='float32')
            futures=[pool.submit(read_tile,url,grid,transform,crs,cache,digests.get(url),progress) for url in urls]
            for future in futures:
                np.fmax(grid,future.result(),out=grid)
            if not np.isfinite(grid).all():
                raise ValueError(desc+'覆盖不完整，请调整选区')
            grids.append(grid[::-1])
            links.extend(urls)
    progress('分离地面与地物，生成三维几何')
    ground,surface=grids
    origin=float(np.median(ground))
    z=ground-origin
    roof=np.maximum(surface-origin,z)
    sources=dict(crs=crs.to_string(),origin=[0,0,origin],vertical='LN02',center=[lon,lat],source_urls=links,
                 data_kind='DSM',source_step_m=.5,credit='swissALTI3D + swissSURFACE3D © swisstopo',
                 geometry='lidar',parent_asset=parent,render_shape=[rows,cols],auto_photo=True,
                 ground_assumption='裸地高程与激光雷达地表分层',max_cover_m=float((roof-z).max()))
    # Keep the full-resolution geometry outside bootstrap. The solver uses
    # the regular terrain grid and conservative obstacle envelope in survey.ingest.
    raw=np.stack((z,roof)).astype('<f4').tobytes()
    from cloud_scene import store_block
    sources['relief']=store_block(server,raw)
    progress('写入地面和障碍网格')
    return publish(server,f'三维实景 · {lat:.5f}, {lon:.5f}',
                   dict(x_m=east,y_m=north,elevation_m=z,surface_m=roof),sources)


def upgrade(server, identifier):
    source=server.asset(identifier)
    meta=source.get('manifest',{})
    if meta.get('data_kind')!='DSM' or meta.get('geometry') or not meta.get('center'):
        raise ValueError('请选择世界地图生成的普通高程测区')
    lon,lat=meta['center']
    x,y=(source['preview'][k] for k in ('x','y'))
    if not BUILD.acquire(False):
        raise ValueError('已有测区在重建中')
    try:
        return swiss(server,lat,lon,x[-1]-x[0],y[-1]-y[0],parent=identifier)
    finally:
        BUILD.release()
