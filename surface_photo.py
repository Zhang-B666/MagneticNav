"""North-up, bounds-matched imagery. Never modify elevation or physics inputs."""
import base64
import hashlib
import io
import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import numpy as np
import requests
from PIL import Image
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds, reproject, Resampling

from map_sources import HEADERS, satellite, WARP_LOCK

_LOCKS = [threading.Lock() for _ in range(8)]


def swiss(crs, bounds):
    half = math.pi * 6378137
    west, south, east, north = transform_bounds(crs, 'EPSG:3857', *bounds)
    for z in range(18, 8, -1):
        step = 2 * half / (1 << z)
        x0, x1 = [math.floor((half + x) / step) for x in (west, east)]
        y0, y1 = [math.floor((half - y) / step) for y in (north, south)]
        cols, rows = x1-x0+1, y1-y0+1
        if cols * rows <= 36:
            break
    else:
        raise ValueError('选区过大')
    sheet = np.empty((rows * 256, cols * 256, 3), np.uint8)
    deadline = time.monotonic() + 35

    def fetch(tile):
        x, y = tile
        if time.monotonic() > deadline:
            raise TimeoutError()
        url = f'https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.swissimage/default/current/3857/{z}/{x}/{y}.jpeg'
        response = requests.get(url, headers=HEADERS, timeout=(4, 9))
        response.raise_for_status()
        with Image.open(io.BytesIO(response.content)) as image:
            if image.size != (256, 256) or image.format != 'JPEG':
                raise ValueError('影像瓦片不完整')
            i, j = (y-y0)*256, (x-x0)*256
            sheet[i:i+256,j:j+256] = np.asarray(image.convert('RGB'))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(fetch, [(x,y) for y in range(y0,y1+1) for x in range(x0,x1+1)]))
    width, height = [max(2, round(256 * d / step)) for d in (east-west, north-south)]
    src = from_bounds(x0*step-half, half-(y1+1)*step, (x1+1)*step-half, half-y0*step, cols*256, rows*256)
    out = np.zeros((3, height, width), np.uint8)
    with WARP_LOCK:
        reproject(sheet.transpose(2,0,1), out, src_transform=src, src_crs='EPSG:3857',
              dst_transform=from_bounds(*bounds, width, height), dst_crs=crs, resampling=Resampling.bilinear)
    if out.std() < 2 or np.mean(np.all(out == 255, axis=0)) > .04:
        raise ValueError('影像缺测')
    return out.transpose(1,2,0), 'SWISSIMAGE © swisstopo'


def lookup(server, identifier):
    asset = server.asset(identifier)
    meta = asset.get('manifest', {})
    if asset.get('kind') != 'terrain' or not meta.get('crs') or meta['crs']=='LOCAL_ENU':
        raise ValueError('此地形没有在线测区坐标')
    crs = meta['crs']
    x, y = (asset['preview'][k] for k in ('x','y'))
    ox, oy = meta['origin'][:2]
    bounds = (x[0]+ox,y[0]+oy,x[-1]+ox,y[-1]+oy)
    left,bottom,right,top = transform_bounds(crs,'EPSG:4326',*bounds)
    lon,lat = (left+right)/2,(bottom+top)/2
    if not (-84 <= lat <= 84 and 0 < right-left < 1):
        raise ValueError('测区坐标超出影像范围')
    if not all(0 < d <= 5001 for d in (x[-1]-x[0],y[-1]-y[0])):
        raise ValueError('在线影像支持每边 5 千米内的测区')
    key = hashlib.sha256(repr((crs,bounds,'v1')).encode()).hexdigest()
    folder = server.DATA / 'imagery'
    folder.mkdir(exist_ok=True)
    cache = folder / (key+'.json')
    with _LOCKS[int(key[:2],16) % len(_LOCKS)]:
        if cache.exists():
            return json.loads(cache.read_bytes())
        pixels = None
        if 5.95 <= lon <= 10.5 and 45.8 <= lat <= 47.82:
            try:
                pixels, credit = swiss(crs, bounds)
            except (OSError, ValueError):
                pass
        if pixels is None:
            area = transform_bounds(crs, 'EPSG:4326', *bounds)
            for offset in (1,91,181):
                try:
                    pixels, info = satellite(crs,bounds,area,dict(date=str(date.today()-timedelta(days=offset)),cloud=35))
                    credit = 'Sentinel-2 · '+info['date'][:10]+' · '+info['credit']
                    break
                except ValueError:
                    continue
                except (OSError, KeyError):
                    break
        if pixels is None:
            raise ValueError('未取得完整影像，检查网络或导入配套正射影像')
        raw = io.BytesIO()
        Image.fromarray(pixels).save(raw, 'JPEG', quality=94)
        data = dict(ortho='data:image/jpeg;base64,'+base64.b64encode(raw.getvalue()).decode(),
                    credit=credit, width=pixels.shape[1], height=pixels.shape[0])
        temp = cache.with_suffix('.tmp')
        temp.write_text(json.dumps(data),encoding='utf-8')
        temp.replace(cache)
        return data
