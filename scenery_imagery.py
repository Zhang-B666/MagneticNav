"""Build north-up visual imagery and an optional off-site elevation mesh.

All writes go to the caller's visual cache. Coordinates use the same metre
frame as the asset. The context uses signed little-endian decimetres from
origin[2], row zero north, inclusive vertices. No survey layers are changed.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import base64
import hashlib
import io
import json
import logging
import math
import re
import threading
import time
import uuid

import numpy as np
from PIL import Image
import requests
from pyproj import CRS
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds
from rasterio.warp import reproject, transform_bounds, Resampling

from map_sources import HEADERS, WARP_LOCK as _warp_lock

PHOTO = 'SWISSIMAGE ©swisstopo'
SCENE = PHOTO+' · swissALTI3D ©swisstopo'
WMS = 'https://wms.geo.admin.ch/'
STAC = 'https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swissalti3d/items'
TILES = 'https://data.geo.admin.ch/ch.swisstopo.swissalti3d/'
NAIP = 'https://imagery.geoplatform.gov/iipp/rest/services/NAIP/NAIP_plus/ImageServer/exportImage'
_fallback_slots = threading.BoundedSemaphore(2)
# Keep concurrent HTTP reads, but avoid overlapping Rasterio in-memory dataset
# initialization and its process-wide geotransform warning state.
_log = logging.getLogger(__name__)


def _write(path, raw):
    tmp = path.with_name(uuid.uuid4().hex+'.part')
    try:
        tmp.write_bytes(raw)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _remaining(end):
    left = end-time.monotonic()
    if left <= 0:
        raise TimeoutError('影像数据读取超时')
    return left


def _get(cache, url, limit, end, digest=None):
    """Cache by complete, validated URL across overlapping surveys."""
    path = cache/(hashlib.sha256(url.encode()).hexdigest()+'.dat')
    if path.is_file() and path.stat().st_size <= limit+32:
        saved = path.read_bytes()
        raw = saved[32:]
        if hashlib.sha256(raw).digest()==saved[:32] and (digest is None or digest==saved[:32].hex()):
            _remaining(end)
            return raw
    for attempt in range(2):
        left = _remaining(end)
        try:
            with requests.get(url, headers=HEADERS, timeout=(min(5,left),min(18,left)),
                              stream=True, allow_redirects=False) as r:
                if r.status_code!=200:
                    if r.status_code in (502,503,504) and not attempt:
                        continue
                    raise ValueError('影像源暂不可用')
                if int(r.headers.get('Content-Length',0))>limit:
                    raise ValueError('影像数据分块过大')
                buf=io.BytesIO()
                for piece in r.iter_content(131072):
                    _remaining(end)
                    if buf.tell()+len(piece)>limit:
                        raise ValueError('影像数据分块过大')
                    buf.write(piece)
            raw=buf.getvalue()
            sha=hashlib.sha256(raw)
            if digest is not None and sha.hexdigest()!=digest:
                raise ValueError('高程文件校验失败')
            if url.startswith(WMS) and not (raw.startswith(b'\xff\xd8') and raw.endswith(b'\xff\xd9')):
                raise ValueError('未取得完整的正射影像')
            if url.startswith(NAIP) and not raw.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError('美国农业航片服务暂不可用')
            if url.startswith(STAC) and not json.loads(raw).get('features'):
                raise ValueError('没有可用的周边高程')
            _write(path,sha.digest()+raw)
            return raw
        except requests.RequestException:
            if attempt:raise


def _valid(rgb):
    if rgb.ndim!=3 or rgb.shape[2]!=3 or min(rgb.shape[:2])<2:
        raise ValueError('影像尺寸无效')
    sample=rgb[::max(1,len(rgb)//512),::max(1,rgb.shape[1]//512)]
    if sample.std()<1 or np.mean(sample.min(axis=2)>252)>.06 or np.mean(sample.max(axis=2)<3)>.04:
        raise ValueError('影像覆盖不完整')
    for edge in (rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]):
        if len(edge)>10 and (np.mean(edge.max(axis=1)<3)>.04 or np.mean(edge.min(axis=1)>252)>.1):
            raise ValueError('影像边缘存在缺测')


def _photo(cache, crs, box, max_edge, end):
    """One bounded map request in LV95, then warp back to exact site axes."""
    west,south,east,north=transform_bounds(crs,2056,*box)
    width,height=box[2]-box[0],box[3]-box[1]
    pitch=max(.10,max(width,height)/max_edge)
    nx,ny=[max(2,round(d/pitch)) for d in (width,height)]
    pad=6*pitch
    extent=(west-pad,south-pad,east+pad,north+pad)
    dx,dy=extent[2]-extent[0],extent[3]-extent[1]
    pitch=max(.1,max(dx,dy)/max_edge)
    cols,rows=[max(2,round(d/pitch)) for d in (dx,dy)]
    args=dict(SERVICE='WMS',VERSION='1.3.0',REQUEST='GetMap',LAYERS='ch.swisstopo.swissimage',
              STYLES='',CRS='EPSG:2056',BBOX=','.join(f'{v:.4f}' for v in extent),
              WIDTH=cols,HEIGHT=rows,FORMAT='image/jpeg')
    url=requests.Request('GET',WMS,params=args).prepare().url
    raw=_get(cache,url,16_000_000,end)
    with Image.open(io.BytesIO(raw)) as im:
        if im.format!='JPEG' or im.size!=(cols,rows):
            raise ValueError('影像尺寸与请求不一致')
        source=np.asarray(im.convert('RGB'))
    return _project(source,2056,extent,crs,box,nx,ny,PHOTO)


def _project(source,source_crs,extent,crs,box,nx,ny,credit):
    rows,cols=source.shape[:2]
    out=np.zeros((4,ny,nx),dtype='u1')
    with _warp_lock:
        reproject(source.transpose(2,0,1),out,src_crs=source_crs,
                  src_transform=from_bounds(*extent,cols,rows),dst_crs=crs,
                  dst_transform=from_bounds(*box,nx,ny),src_alpha=4 if source.shape[2]==4 else 0,
                  dst_alpha=4,resampling=Resampling.lanczos,num_threads=2)
    if not np.all(out[3]==255):
        raise ValueError('航片未覆盖整个测区')
    rgb=out[:3].transpose(1,2,0)
    _valid(rgb)
    buf=io.BytesIO()
    Image.fromarray(rgb).save(buf,'JPEG',quality=94,subsampling=0)
    return buf.getvalue(),dict(width=nx,height=ny,credit=credit)


def _naip(cache,crs,box,end):
    """USDA's multi-year NAIP mosaic. A CONUS bbox alone never proves coverage."""
    west,south,east,north=transform_bounds(crs,3857,*box)
    width,height=box[2]-box[0],box[3]-box[1]
    pitch=max(.60,max(width,height)/2304)
    nx,ny=[max(2,round(d/pitch)) for d in (width,height)]
    # Account for both projection scale and the rotation of the site axes.
    scale=math.sqrt(((east-west)**2+(north-south)**2)/(width**2+height**2))
    pad=6*pitch*scale
    extent=(west-pad,south-pad,east+pad,north+pad)
    dx,dy=extent[2]-extent[0],extent[3]-extent[1]
    step=max(pitch*scale,max(dx,dy)/2400)
    cols,rows=[max(2,round(d/step)) for d in (dx,dy)]
    params=dict(bbox=','.join(f'{v:.4f}' for v in extent),bboxSR=3857,imageSR=3857,
                size=f'{cols},{rows}',format='png32',bandIds='0,1,2',adjustAspectRatio='false',
                interpolation='RSP_BilinearInterpolation',f='image')
    url=requests.Request('GET',NAIP,params=params).prepare().url
    raw=_get(cache,url,21_000_000,end)
    with Image.open(io.BytesIO(raw)) as im:
        if im.format!='PNG' or im.size!=(cols,rows) or 'A' not in im.getbands():
            raise ValueError('美国航片缺少有效覆盖标记')
        src=np.asarray(im.convert('RGBA'))
    return _project(src,3857,extent,crs,box,nx,ny,'USDA / USFS · NAIP Plus（多年度航片）')


def _terrain(cache, crs, box, origin, side, end):
    # Vertices are at the outer bounds. Shift the raster footprint half a
    # sample at each edge so heights coincide with the vertices, not pixels.
    pad=(box[2]-box[0])/(side-1)*.5
    extent=(box[0]-pad,box[1]-pad,box[2]+pad,box[3]+pad)
    query=transform_bounds(crs,4326,*extent)
    west,south,east,north=transform_bounds(crs,2056,*extent)
    uri=requests.Request('GET',STAC,params=dict(bbox=','.join(f'{v:.8f}' for v in query),limit=100)).prepare().url
    tiles={}
    for item in json.loads(_get(cache,uri,2_000_000,end))['features']:
        key=item['id']
        match=re.fullmatch(r'swissalti3d_(\d{4})_(\d{4})-(\d{4})',key)
        if not match:continue
        year,x,y=map(int,match.groups())
        if x*1000>=east or y*1000>=north or (x+1)*1000<=west or (y+1)*1000<=south:continue
        file=key+'_2_2056_5728.tif'
        if file not in item['assets'] or year<=tiles.get((x,y),(0,))[0]:continue
        sha=item['assets'][file].get('checksum:multihash','').lower()
        tiles[x,y]=year,TILES+key+'/'+file,sha[4:] if re.fullmatch('1220[a-f0-9]{64}',sha) else None
    if not 1<=len(tiles)<=20:raise ValueError('外围高程覆盖范围不合适')
    grid=np.full((side,side),np.nan,dtype='f4')
    tr=from_bounds(*extent,side,side)
    def load(entry):
        _,link,digest=entry
        buf=_get(cache,link,2_000_000,end,digest)
        with _warp_lock,MemoryFile(buf) as mem,mem.open() as src:
            if (src.width>1024 or src.height>1024 or src.crs.to_epsg()!=2056
                    or not np.allclose(src.res,(2,2),rtol=0,atol=.001)):
                raise ValueError('外围高程分块规格不符')
            raw=src.read(1,masked=True).astype('f4').filled(np.nan)
            tile=np.full_like(grid,np.nan)
            reproject(raw,tile,src_transform=src.transform,src_crs=src.crs,src_nodata=np.nan,
                      dst_transform=tr,dst_crs=crs,dst_nodata=np.nan,resampling=Resampling.bilinear)
            return tile
    with ThreadPoolExecutor(max_workers=4) as pool:
        for tile in pool.map(load,tiles.values()):np.fmax(grid,tile,out=grid)
    dm=np.rint((grid-origin)*10)
    if not np.isfinite(dm).all() or dm.min()<-32768 or dm.max()>32767:
        raise ValueError('缺少完整的周边地形或高程基准不适用')
    return dm.astype('<i2').tobytes()


def _fallback(server,site,cache,deadline):
    """Read a prior surface_photo result, or have that module use cache only."""
    import surface_photo
    wait_for=_remaining(deadline)
    if not _fallback_slots.acquire(blocking=False):
        raise ValueError('影像服务繁忙，请稍后重试')
    ready=threading.Event()
    result=[]
    def lookup():
        try:
            p=site['preview']
            m=site['manifest']
            ox,oy=m['origin'][:2]
            bounds=(p['x'][0]+ox,p['y'][0]+oy,p['x'][-1]+ox,p['y'][-1]+oy)
            key=hashlib.sha256(repr((m['crs'],bounds,'v1')).encode()).hexdigest()
            saved=Path(getattr(server,'DATA',cache))/'imagery'/(key+'.json')
            if saved.is_file() and saved.stat().st_size<25_000_000:
                result.append(json.loads(saved.read_bytes()))
            else:
                proxy=SimpleNamespace(DATA=cache,asset=lambda _:site)
                result.append(surface_photo.lookup(proxy,site['id']))
        except Exception:
            _log.debug('Fallback orthophoto was unavailable',exc_info=True)
        finally:
            _fallback_slots.release()
            ready.set()
    threading.Thread(target=lookup,daemon=True).start()
    if not ready.wait(wait_for) or not result:
        raise ValueError('没有取得完整的同范围影像，请检查网络或导入配套航片')
    data=result[0]
    try:
        raw=base64.b64decode(data['ortho'].split(',',1)[1],validate=True)
        with Image.open(io.BytesIO(raw)) as im:
            if im.format!='JPEG' or max(im.size)>5001:raise ValueError('缓存航片格式无效')
            _valid(np.asarray(im.convert('RGB')))
            return raw,dict(credit=data['credit'],width=im.width,height=im.height)
    except (OSError,KeyError,IndexError,ValueError) as exc:
        raise ValueError('缓存影像损坏或覆盖不完整，请重新取得影像') from exc


def build(server,site,folder):
    """Write photo.jpg and, only when complete, context.jpg and context.bin."""
    try:
        m,p=site['manifest'],site['preview']
        crs=CRS.from_user_input(m['crs'])
        ox,oy,oz=map(float,m['origin'][:3])
        box=(float(p['x'][0])+ox,float(p['y'][0])+oy,float(p['x'][-1])+ox,float(p['y'][-1])+oy)
        dx,dy=box[2]-box[0],box[3]-box[1]
        if (not crs.is_projected or any(abs(a.unit_conversion_factor-1.)>1e-6 for a in crs.axis_info[:2])
                or not np.isfinite((*box,oz)).all() or not 1<=min(dx,dy)<=max(dx,dy)<=5001):
            raise ValueError
        area=transform_bounds(crs,4326,*box)
        lon,lat=(area[0]+area[2])*.5,(area[1]+area[3])*.5
        if not (-84<=lat<=84 and 0<area[2]-area[0]<1):raise ValueError
    except Exception as exc:
        raise ValueError('测区缺少有效米制坐标或范围，无法配准航片') from exc
    folder=Path(folder)
    cache=Path(getattr(server,'SCENERY_TILE_CACHE',folder.parent/'_imagery_tiles'))
    cache.mkdir(parents=True,exist_ok=True)
    folder.mkdir(parents=True,exist_ok=True)
    end=time.monotonic()+46
    photo=None
    if 5.95<=lon<=10.5 and 45.8<=lat<=47.82:
        size=min(2800,max(800,4*max(dx,dy)))
        cx,cy=(box[0]+box[2])*.5,(box[1]+box[3])*.5
        outer=(cx-size/2,cy-size/2,cx+size/2,cy+size/2)
        side=481
        pool=ThreadPoolExecutor(max_workers=3)
        try:
            subject=pool.submit(_photo,cache,crs,box,4096,end)
            if size>=1.6*max(dx,dy):
                terrain=pool.submit(_terrain,cache,crs,outer,oz,side,end)
                background=pool.submit(_photo,cache,crs,outer,3000,end)
            photo,info=subject.result(timeout=_remaining(end))
            if size>=1.6*max(dx,dy):
                grid=terrain.result(timeout=_remaining(end))
                image,_=background.result(timeout=_remaining(end))
                _write(folder/'context.bin',grid)
                _write(folder/'context.jpg',image)
                info['context']=dict(size=size,side=side,credit=SCENE)
        except Exception:
            # Partial or unavailable surroundings must not hide a valid survey.
            _log.debug('Swiss imagery or context was unavailable',exc_info=True)
        finally:
            pool.shutdown(wait=False,cancel_futures=True)
    elif -125.1<=lon<=-66.8 and 24.3<=lat<=49.4:
        try:
            photo,info=_naip(cache,crs,box,min(end,time.monotonic()+13))
        except Exception:
            _log.debug('No complete NAIP mosaic. Trying the regular imagery provider.',exc_info=True)
    if photo is None:
        try:
            photo,info=_fallback(server,site,cache,end)
        except TimeoutError as exc:
            raise ValueError('影像数据读取超时，请稍后重试') from exc
    _write(folder/'photo.jpg',photo)
    return info
